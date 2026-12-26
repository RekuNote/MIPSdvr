"""Software implementation of the virtual Nexus compressed-media device.

Input is the exact data submitted by the emulated Playpump, not a second
Jellyfin connection. Only decoded frames generate a valid PTS/frame status.
The firmware continues to own demux, playback commands, OSD and video windows.
"""
import argparse
from collections import deque
import io,json,mmap,queue,socket,socketserver,struct,sys,threading,time
from pathlib import Path
from video_timing import FrameCadence,PreparedPicture
from video_presenter import VideoPresenter
import live_handoff

ROOT=Path(__file__).resolve().parents[1]
from media_av import av

MESSAGE=struct.Struct('>4I')
STATUS=struct.Struct('>16I')
STATUS_V2=struct.Struct('>20I')
# Same 80-byte layout; Nexus destination x/y are signed, including while a
# window moves partly off-screen. Width/height and all counters stay unsigned.
PLANE=struct.Struct('>4s6I2i7I2Q')
PLANE_OFFSET=128
PLANE_SIZE=PLANE_OFFSET+3840*2160*4  # 4K Support (Experimental); see uhd.py
MAGIC=0x4f544e44 # OTND
OPEN,DATA,START,STOP,RATE,WINDOW,CLOSE,PUMP_START,PUMP_STOP,AUDIO,AUDIO_ADVANCE,FRAME_ADVANCE,CONTROL=range(1,14)
TRICK_STATE=14
DATA_ACK=16
QUEUE_STATUS=17
WINDOW_INPUTS=18
CHANNEL_CHANGE_MODE=19


NATIVE_DVR=Path('/var/lib/opente3/native-tuners').is_file()
def read_exact(stream,size):
    result=bytearray()
    while len(result)<size:
        part=stream.read(size-len(result))
        if not part:raise EOFError
        result.extend(part)
    return bytes(result)


class Input(io.RawIOBase):
    def __init__(self,capacity=4*1024*1024):
        self.parts=deque();self.headers=deque();self.size=0;self.capacity=capacity;self.native_offset=0
        self.condition=threading.Condition();self.ended=False
        self.last_starvation = None
        self.empty_wait_started=None
        self.empty_wait=dict(waits=0,data_waits=0,end_waits=0,seconds=0.,maximum_seconds=0.,maximum_data_seconds=0.,last_seconds=0.,last_ended_at=None,ended_after_wait=False)
    def readable(self):return True
    def seekable(self):return False
    def push(self,data,valid=None):
        with self.condition:
            while self.size+len(data)>self.capacity and not self.ended and (valid is None or valid()):self.condition.wait(.1)
            if self.ended or (valid is not None and not valid()):raise EOFError
            self.parts.append(data);self.size+=len(data);self.condition.notify_all()
    def read(self,size=-1):
        if size<0:size=32768
        with self.condition:
            while not self.parts and not (self.headers and self.native_offset==0) and not self.ended:
                if self.empty_wait_started is None:self.empty_wait_started=time.monotonic()
                self.condition.wait(.1)
            if self.empty_wait_started is not None:
                now=time.monotonic();elapsed=max(0,now-self.empty_wait_started);self.empty_wait_started=None
                ending=bool(self.ended and not self.parts and not (self.headers and self.native_offset==0))
                if not ending and elapsed >= .25:
                    self.last_starvation = now
                self.empty_wait.update(waits=self.empty_wait['waits']+1,data_waits=self.empty_wait['data_waits']+int(not ending),
                    end_waits=self.empty_wait['end_waits']+int(ending),seconds=self.empty_wait['seconds']+elapsed,
                    maximum_seconds=max(self.empty_wait['maximum_seconds'],elapsed),last_seconds=elapsed,
                    maximum_data_seconds=max(self.empty_wait['maximum_data_seconds'],elapsed if not ending else 0),
                    last_ended_at=now,ended_after_wait=ending)
            if self.headers and self.native_offset==0:
                part=self.headers.popleft();result=part[:size]
                if len(part)>size:self.headers.appendleft(part[size:])
                return result
            if not self.parts:return b''
            # FFmpeg reads arbitrary byte counts. A late PAT/PMT must wait
            # until the current 188-byte TS packet has finished; inserting it
            # halfway through a packet can make demux discard both tables.
            if self.headers:size=min(size,188-self.native_offset)
            part=self.parts.popleft()
            result=part[:size]
            if len(part)>size:self.parts.appendleft(part[size:])
            self.size-=len(result);self.native_offset=(self.native_offset+len(result))%188
            self.condition.notify_all();return result
    def wait_snapshot(self):
        # Observations only: an empty read can be normal broadcast cadence,
        # opening/probe demand, pause backpressure or an upstream stall.
        with self.condition:
            return dict(self.empty_wait,active_seconds=max(0,time.monotonic()-self.empty_wait_started) if self.empty_wait_started is not None else 0.)
    def read_preroll(self,size,deadline):
        # Only the optional startup probe has a deadline. Ordinary decoder
        # reads keep their existing blocking/EOF and FIFO accounting.
        with self.condition:
            while not self.parts and not (self.headers and self.native_offset==0) and not self.ended:
                remaining=deadline-time.monotonic()
                if remaining<=0:return None
                self.condition.wait(min(.1,remaining))
            return self.read(size)
    def program_header(self,data):
        # Decoder configuration is not compressed data consumed from Nexus.
        # Keep these bytes outside the native FIFO credit/played accounting.
        with self.condition:
            if self.ended:return False
            self.headers.append(data);self.condition.notify_all();return True
    def end(self,*,discard=False):
        with self.condition:
            self.ended=True
            if discard:self.parts.clear();self.headers.clear();self.size=0;self.native_offset=0
            self.condition.notify_all()


class TransportStats:
    """Bounded, payload-free TS diagnostics, including across socket chunks."""
    def __init__(self):self.tail=b'';self.pids={};self.unsynced_bytes=0
    def feed(self,data):
        data=self.tail+data;at=0;now=time.monotonic()
        while at+188<=len(data):
            if data[at]!=0x47:
                at+=1;self.unsynced_bytes+=1;continue
            pid=((data[at+1]&31)<<8)|data[at+2]
            row=self.pids.setdefault(pid,{'packets':0,'payload_packets':0,'last_seen':0})
            row['packets']+=1;row['last_seen']=now
            if (data[at+3]>>4)&1:row['payload_packets']+=1
            at+=188
        self.tail=data[at:]
    def snapshot(self):return {str(pid):dict(row) for pid,row in self.pids.copy().items()}


class Plane:
    def __init__(self,path,audio_port=11403,network=None):
        self.network=network;self.network_pixels=b''
        path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
        self.diagnostics=path.with_suffix('.status.json')
        self.file=path.open('r+b' if path.exists() else 'w+b')
        if self.file.seek(0,2)!=PLANE_SIZE:self.file.truncate(PLANE_SIZE)
        self.memory=mmap.mmap(self.file.fileno(),PLANE_SIZE,access=mmap.ACCESS_WRITE)
        self.lock=threading.RLock();self.sequence=0;self.owner=None
        self.owner_start=0;self.audio_sequence=0
        self.presentation_samples=deque(maxlen=600)
        self.closed_pumps=deque(maxlen=16)
        self.source_fps=None
        self.audio_port=audio_port
        self.rect=(0,0,1280,720);self.output_size=(1280,720);self.preview_rect=None;self.frame=None;self.frames=0
        self.width=self.height=0;self.fps=(0,1);self.sar=(1,1)
        self.pts=0;self.audio_pts=0;self.error=0;self.visible=False
        # None preserves legacy STOP behavior until the adapter explicitly
        # reports the original Nexus window attachment state.
        self.attached_mask=None
        self.window_events=deque(maxlen=16)
        self.channel_change_mode=None
        self.write_header()
    def write_header(self):
        self.memory[:PLANE.size]=PLANE.pack(b'OTVP',1,self.sequence,self.width,self.height,
            self.width*4,int(self.visible),*self.rect,*self.fps,*self.sar,self.frames,
            self.pts,time.monotonic_ns())
        struct.pack_into('>2i2I',self.memory,PLANE.size,*(self.preview_rect or (0,0,0,0)))
        struct.pack_into('>2I',self.memory,PLANE.size+16,*self.output_size)
        if self.network and not self.sequence&1:
            self.network.publish({'pixels':self.network_pixels if self.visible else b'',
                'size':(self.width,self.height),'pitch':self.width*4,'visible':self.visible,
                'rect':self.rect,'output_size':self.output_size,'preview_rect':self.preview_rect,'fps':self.fps,'sar':self.sar,'frames':self.frames,'pts90k':self.pts})
    def begin(self,pump):
        with self.lock:
            if self.owner is not pump:
                from native_video_preroll import vod_context
                incoming = pump.vod_generation
                owner = self.owner
                playing = owner.vod_generation if owner and owner.video_enabled and not owner.input.ended else None
                active = vod_context(self.diagnostics.parent,require_request=False) if incoming or playing else None
                if active and playing == active and incoming != active:
                    return False
                if pump.start_order < self.owner_start and not (active and incoming == active):
                    return False
                self.owner_start = max(self.owner_start,pump.start_order)
            self.owner=pump;self.frames=0;self.pts=0;self.audio_pts=0;self.error=0
            self.presentation_samples.clear()
            # begin() runs immediately before publishing a decoded frame.
            # Retain the previous picture during reformatting instead of
            # announcing a blank plane in the middle of a seek handoff.
            self.sequence+=2;self.write_header()
    def window(self,data):
        # Original bcm kernel 0xbb980, instructions 0xbc49c..0xbc4a4:
        # signed x/y followed by unsigned width/height, all 16-bit BE.
        if len(data)!=108:raise ValueError('Invalid Nexus window settings')
        x,y,w,h=struct.unpack_from('>hhHH',data)
        if w and h and w<=4096 and h<=2160:
            with self.lock:
                preview=self.preview_rect
                if x==0 and y==0:
                    self.output_size=(w,h)
                elif x>self.output_size[0]/2 and w<self.output_size[0]/2 and h<self.output_size[1]/2:
                    preview=(x,y,w,h)
                if self.rect==(x,y,w,h) and preview==self.preview_rect:return
                self.preview_rect=preview
                self.rect=(x,y,w,h)
                self.window_events.append({'event':'window','monotonic':time.monotonic(),
                    'rect':self.rect,'output_size':self.output_size,'preview_rect':self.preview_rect})
                self.sequence+=2;self.write_header()
            print(f'OPENTE3_VIDEO_WINDOW x={x} y={y} width={w} height={h}',flush=True)
    def window_inputs(self,data):
        if len(data)!=4:raise ValueError('Invalid Nexus window inputs')
        mask=struct.unpack('>I',data)[0]
        if mask&~3:raise ValueError('Invalid Nexus window input mask')
        with self.lock:
            self.attached_mask=mask
            self.window_events.append({'event':'inputs','monotonic':time.monotonic(),'mask':mask})
            # Reattachment alone must not resurrect an old detached picture.
            # A subsequent decoded publish supplies the next visible frame.
            if not mask:self.visible=False
            self.sequence+=2;self.write_header()
    def channel_change(self,data):
        if len(data)!=4:raise ValueError('Invalid Nexus channel-change mode')
        mode=struct.unpack('>I',data)[0]
        if mode>3:raise ValueError('Invalid Nexus channel-change mode')
        with self.lock:self.channel_change_mode=mode
    def prepare(self,frame):
        # Scale the hardware output if a source exceeds the virtual 1080p
        # surface limit, retaining its display aspect ratio in metadata.
        width,height=frame.width,frame.height
        from uhd import video_limit
        limit=video_limit()
        if width>limit[0] or height>limit[1]:
            scale=min(limit[0]/width,limit[1]/height);width=int(width*scale)//2*2;height=int(height*scale)//2*2
        rgba=frame.reformat(width=width,height=height,format='bgra')
        pixels=bytes(rgba.planes[0]);pitch=rgba.planes[0].line_size
        if pitch!=width*4:pixels=b''.join(pixels[y*pitch:y*pitch+width*4] for y in range(height))
        pts=int(frame.pts*frame.time_base*90000) if frame.pts is not None else None
        return PreparedPicture(width,height,pixels,pts)
    def publish(self,pump,frame,fps,sar):
        return self.publish_prepared(pump,self.prepare(frame),fps,sar)
    def publish_prepared(self,pump,picture,fps,sar):
        width,height,pixels=picture.width,picture.height,picture.pixels
        with self.lock:
            if self.owner is not pump:return False
            self.sequence+=1;self.write_header()
            self.width,self.height=width,height;self.fps=fps;self.sar=sar
            self.pts=picture.pts90k if picture.pts90k is not None else self.pts
            self.frames+=1;self.visible=self.attached_mask is None or bool(self.attached_mask)
            self.presentation_samples.append((time.monotonic(),self.pts))
            self.network_pixels=pixels
            self.memory[PLANE_OFFSET:PLANE_OFFSET+len(pixels)]=pixels
            self.sequence+=1;self.write_header()
            if self.frames==1:print(f'OPENTE3_VIDEO_FIRST_FRAME size={width}x{height} pts={self.pts}',flush=True)
            return True
    def stop(self,pump):
        with self.lock:
            if self.owner is pump:
                # The original IP player's trickplay emulator temporarily
                # stops decoder feeds. Retain the last decoded picture while
                # its own timeline moves, rather than expose a black plane.
                try:
                    from jellyfin_tracks import run_directory
                    hold=(run_directory()/'opente3-vod-trick').exists()
                except (OSError,ValueError,KeyError):hold=False
                # Hardware stops decode independently of the connected output
                # window. Preserve only the copied last picture; ownership and
                # audio/status stop normally, and explicit detach hides it.
                native_hold=self.attached_mask and self.channel_change_mode in (1,3)
                self.visible=bool(self.visible and self.frames and (hold or native_hold))
                self.owner=None;self.sequence+=2;self.write_header()
    def status(self):
        with self.lock:
            owner=self.owner;flags=(1 if owner else 0)|(2 if self.frames and owner else 0)|(4 if owner and owner.paused else 0)
            # Preroll's early transport PTS is separate from a picture that
            # has actually been decoded and published by this input.
            if owner and owner.presented_frames:flags|=8
            # Original Nexus aspect enum (HPK 0x52e64): 1 square pixels,
            # 2 4:3, 3 16:9. Zero made the original display controller report
            # an unknown source aspect and recompute its video window.
            aspect=1
            if self.height and self.sar[1]:
                ratio=self.width*self.sar[0]/(self.height*self.sar[1])
                if abs(ratio-16/9)<.015:aspect=3
                elif abs(ratio-4/3)<.015:aspect=2
            return STATUS.pack(0x4f545653,1,flags,self.width,self.height,*self.fps,
                self.pts>>32,self.pts&0xffffffff,self.frames,owner.input.size if owner else 0,
                self.audio_pts>>32,self.audio_pts&0xffffffff,owner.token if owner else 0,self.error,aspect)
    def status_v2(self,token,generation,fence):
        with self.lock:
            owner=self.owner
            words=list(STATUS.unpack(self.status()));words[1]=2
            current=bool(owner and owner.token==token and generation and
                         getattr(owner,'generation',0)==generation)
            # The last copied hardware picture may predate this Start. It is
            # not this input's first-picture/clock witness, even on one token.
            if not current:
                words[2]=0;words[7:14]=[0]*7
            elif not owner.presented_frames:
                words[2]&=~(2|8);words[7:10]=[0]*3
            return STATUS_V2.pack(*words,getattr(owner,'generation',0) if current else 0,
                                  token,generation,fence)
    def close(self):self.memory.close();self.file.close()


class Pump:
    def __init__(self,token,plane):
        self.token,self.plane=token,plane;self.input=Input()
        self.condition=threading.Condition();self.paused=False;self.speed=1.
        self.frame_steps=0;self.audio_discard_before=None
        self.trick_mode=0;self.trick_speed=None
        self.trick_rate=1000;self.frame_interval=1/25
        self.started=False;self.stopped=False;self.video_enabled=False;self.video_pid=None;self.audio_pid=None
        self.decode_epoch=0;self.transport_running=True;self.transport_stop_deferred=False
        self.video_codec=None;self.live_identity=None;self.lease=None;self.handoff_reused=False;self.explicit_started=False
        self.presented_frames=0
        self.reconnect_deadline = None
        self.live_cushion = 0.
        self.native_live = False
        self.live_audio_floor = None
        self.start_order = 0
        self.vod_generation = None
        self.resume_witness=None
        self.resume_predecessor=None
        self.origin_pts=None;self.origin_wall=None
        self.clock_serial=0
        self.next_audio_stamp=None;self.stamp_audio_pid=None
        self.received=0;self.presync=b'';self.synced=False
        self.native_tables_supplied=False;self.table_probe_tail=b''
        self.transport=TransportStats()
        self.metrics={'video_packets':0,'audio_packets':0,'video_frames':0,'audio_frames':0,'phase':'created'}
        self.video_presenter=self.new_presenter()
        self.udp=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        self.audio_queue=queue.Queue(maxsize=32)
        self.audio_thread=threading.Thread(target=self.audio_output,name='Nexus audio clock',daemon=True)
        self.audio_thread.start()
    def wait_for_reconnect(self):
        # A failed DATA_ACK can close the socket after the bytes were accepted.
        # Keep the demuxer, pending frames and pause state for this generation.
        if not self.generation or not self.started or self.stopped or self.input.ended:
            return False
        self.lease = None
        self.reconnect_deadline = time.monotonic() + 2
        return True

    def reconnect(self, generation, lease):
        if not generation or generation != self.generation or self.stopped or self.input.ended:
            return False
        if self.reconnect_deadline is not None and time.monotonic() >= self.reconnect_deadline:
            return False
        self.lease = lease
        self.reconnect_deadline = None
        self.metrics['data_reconnects'] = self.metrics.get('data_reconnects', 0) + 1
        return True

    def align(self,data):
        """Start the demuxer on a TS packet boundary.

        A Playpump can begin mid-packet (laptop, 2026-11-26: every start whose
        first chunk lacked 0x47 never produced a frame). The 32 KiB probe then
        misses the PAT/PMT and the picture stays black. Skip to the first
        offset with three consecutive sync bytes; later data passes through.
        """
        if self.synced:return data
        buffer=self.presync+data
        for at in range(max(0,len(buffer)-376)):
            if buffer[at]==0x47 and buffer[at+188]==0x47 and buffer[at+376]==0x47:
                self.synced=True;self.presync=b''
                if at:print(f'OPENTE3_PLAYPUMP_SYNC skipped={at}',flush=True)
                return buffer[at:]
        if len(buffer)>=1024*1024:
            # Not a recognisable TS: let the demuxer report it as before.
            self.synced=True;self.presync=b'';return buffer
        self.presync=buffer;return b''
    def new_presenter(self):
        epoch=self.decode_epoch
        return VideoPresenter(lambda frame,fps,sar,**kwargs:self.present_video(frame,fps,sar,decode_epoch=epoch,**kwargs))
    def transport_stop(self,*,defer=False):
        # A typed Live Guide handoff may deliberately reuse this exact input.
        # Every ordinary seek must discard both compressed and decoded queues.
        with self.condition:
            if defer:self.transport_stop_deferred=True;return
            self.transport_stop_deferred=False
            if not self.transport_running:return
            # Flush only this epoch's last accepted VOD picture. A replaced
            # HTTP owner invalidates the witness instead of stealing its claim.
            witness=getattr(self,'resume_witness',None)
            self.resume_predecessor=witness.handoff() if witness and hasattr(witness,'handoff') else None
            if witness:witness.close()
            self.resume_witness=None
            self.transport_running=False;self.decode_epoch+=1;self.started=False
            self.input.end(discard=True);self.video_presenter.reset()
            self.origin_pts=None;self.origin_wall=None;self.clock_serial+=1;self.live_cushion=0.
            self.presented_frames=0;self.next_audio_stamp=None;self.stamp_audio_pid=None
            self.live_audio_floor=None
            while True:
                try:self.audio_queue.get_nowait()
                except queue.Empty:break
            self.metrics['transport_flushes']=self.metrics.get('transport_flushes',0)+1
            self.condition.notify_all()
    def transport_start(self):
        if self.transport_stop_deferred:self.transport_stop()
        with self.condition:
            if self.transport_running:return
            previous=self.video_presenter
            self.input=Input();self.transport=TransportStats()
            self.received=0;self.presync=b'';self.synced=False
            self.native_tables_supplied=False;self.table_probe_tail=b''
            self.video_presenter=self.new_presenter();self.transport_running=True
            enabled,pid,codec=self.video_enabled,self.video_pid,self.video_codec
        previous.close()
        if enabled and pid is not None:self.start(pid,codec)
    def start(self,pid,codec):
        with self.condition:
            if not self.start_order:
                self.start_order=time.monotonic_ns()
            if not self.video_enabled or (pid,codec)!=(self.video_pid,self.video_codec):
                self.video_presenter.reset()
                self.origin_pts=None;self.origin_wall=None;self.clock_serial+=1
            self.video_enabled=True;self.video_pid=pid;self.video_codec=codec
            self.presented_frames=0;self.condition.notify_all()
        from vod_autoplay import DecoderWitness
        self.autoplay=DecoderWitness(self.plane.diagnostics.parent)
        with self.condition:
            if self.started or not self.transport_running:return
            from vod_resume import DecoderWitness as ResumeWitness
            self.resume_witness=ResumeWitness(self.plane.diagnostics.parent,predecessor=self.resume_predecessor)
            self.resume_predecessor=None
            self.started=True
            source,epoch,presenter=self.input,self.decode_epoch,self.video_presenter
            print(f'OPENTE3_VIDEO_CONFIGURED pid={pid} codec={codec}',flush=True)
            self.thread=threading.Thread(target=self.decode,args=(source,epoch,presenter),name='Nexus video decoder',daemon=True);self.thread.start()
    def supply_program_tables(self,data):
        if not NATIVE_DVR or self.native_tables_supplied or self.video_codec!=5 or self.audio_pid is None:return
        if 0 in self.transport.pids:return # Preserve the source's own PSI.
        from mpegts_psi import audio_stream_type,program_tables
        pending=self.table_probe_tail+data
        complete=len(pending)//188*188;self.table_probe_tail=pending[complete:]
        for at in range(0,complete,188):
            kind=audio_stream_type(pending[at:at+188],self.audio_pid)
            if kind is None:continue
            if self.input.program_header(program_tables(self.video_pid,self.audio_pid,kind)):
                self.native_tables_supplied=True
                self.metrics['native_program_tables']={'video_pid':self.video_pid,'audio_pid':self.audio_pid,'audio_type':kind}
            return
    def stop_video(self):
        # Nexus VideoDecoder_Stop leaves its Playpump and audio transport
        # alive. The firmware can restart this decoder without reopening TS.
        with self.condition:
            self.video_enabled=False;self.video_presenter.reset()
            witness=getattr(self,'resume_witness',None)
            if witness:witness.flush()
            self.condition.notify_all()
        self.plane.stop(self)
    def rate(self,speed):
        with self.condition:
            paused=speed==0;rate=max(.01,abs(speed))
            if (self.paused,self.speed)==(paused,rate):return
            self.paused=paused;self.speed=rate
            self.clock_serial+=1
            witness=getattr(self,'autoplay',None)
            if witness:witness.control(self.paused,self.speed,self.trick_mode)
            witness=getattr(self,'resume_witness',None)
            if witness:witness.control(self.paused,self.speed,self.trick_mode)
            self.live_cushion = 0.
            if not paused:self.frame_steps=0;self.audio_discard_before=None
            self.origin_pts=None;self.origin_wall=None;self.condition.notify_all()
    def advance_frame(self):
        with self.condition:
            self.frame_steps=min(self.frame_steps+1,32)
            self.metrics['frame_advance_requests']=self.metrics.get('frame_advance_requests',0)+1
            self.condition.notify_all()
    def trick(self,words):
        # HPK SetRateControlLocked uses mode1 only for its special smooth
        # 3X path; other fast modes submit selected pictures with rewritten
        # timestamps and a decoder repeat rate (e.g. mode2/rate300).
        with self.condition:
            if self.trick_mode!=words[2]:
                self.video_presenter.reset();self.clock_serial+=1
                self.origin_pts=None;self.origin_wall=None;self.condition.notify_all()
            self.trick_mode=words[2]
            signed_rate=words[1] if words[1]<0x80000000 else words[1]-0x100000000
            self.trick_rate=abs(signed_rate)
            self.trick_speed=signed_rate/1000*(3 if self.trick_mode==1 else 1)
            self.metrics['nexus_trick_words']=list(words)
            history=self.metrics.setdefault('trick_history',[])
            history.append({'monotonic':time.monotonic(),'words':list(words)})
            del history[:-12]
            self.rate(self.trick_speed)
            witness=getattr(self,'resume_witness',None)
            if witness:witness.control(self.paused,self.speed,self.trick_mode)
    def advance_audio(self,pts45k):
        with self.condition:
            self.audio_discard_before=pts45k/45000
            self.metrics['audio_advance_pts90k']=pts45k*2
            self.condition.notify_all()
        # A muted decoder advances its timestamp while discarding audio.
        # PCM is still emitted only by the actual decoded-sample path.
        if self.plane.owner is self:self.plane.audio_pts=pts45k*2
    def pace(self,seconds,*,audio=False,generation=None,decode_epoch=None):
        from slow_video import reserve
        live = getattr(self, 'live_identity', None)
        trick = getattr(self, 'trick_mode', 0)
        held = reserve(live, self.speed, trick)
        buffer_live = live or getattr(self, 'native_live', False)
        with self.condition:
            while True:
                if decode_epoch is not None and decode_epoch!=self.decode_epoch:return False
                if generation is not None and not self.video_presenter.valid(generation):return False
                if self.paused and not self.presented_frames and not audio and self.frame_steps:
                    self.frame_steps-=1
                    self.metrics['frame_advance_frames']=self.metrics.get('frame_advance_frames',0)+1
                while self.paused and (self.presented_frames or audio) and (self.video_enabled or audio) and not self.stopped:
                    if decode_epoch is not None and decode_epoch!=self.decode_epoch:return False
                    if generation is not None and not self.video_presenter.valid(generation):return False
                    if audio and self.audio_discard_before is not None and seconds<self.audio_discard_before:return False
                    if not audio and self.frame_steps:
                        self.frame_steps-=1
                        self.metrics['frame_advance_frames']=self.metrics.get('frame_advance_frames',0)+1
                        self.origin_pts=seconds;self.origin_wall=time.monotonic()
                        return True
                    self.condition.wait(.05)
                if self.stopped:raise EOFError
                serial=getattr(self,'clock_serial',0)
                if not audio and getattr(self,'trick_mode',0)==2:
                    # Selected I pictures repeat display periods, including
                    # reverse PTS; they remain on the synchronous trick path.
                    repeat=max(1,1000//max(1,self.trick_rate))
                    period=self.frame_interval*repeat
                    now=time.monotonic()
                    due=now if self.origin_wall is None else self.origin_wall+period
                    # Do not replay expired display deadlines in a burst
                    # after a demux/decode stall. Resume the original repeat
                    # cadence from this real picture without inventing frames
                    # or altering the native trick speed or selected PTS.
                    if now-due>=period:
                        due=now
                        self.metrics['trick_clock_resyncs']=self.metrics.get('trick_clock_resyncs',0)+1
                    self.origin_wall=due;self.origin_pts=seconds
                else:
                    # The first live picture owns the clock. Audio and video
                    # share one demuxer, so a full PCM queue must be able to
                    # roll forward until the decoder reaches that picture.
                    if audio and buffer_live and self.video_enabled and not self.presented_frames:
                        if self.audio_queue.full() or self.input.ended:
                            self.metrics['live_audio_preroll_drops'] = self.metrics.get('live_audio_preroll_drops', 0) + 1
                            return False
                        self.metrics['live_audio_start_waits'] = self.metrics.get('live_audio_start_waits', 0) + 1
                        self.condition.wait(.02)
                        continue
                    if self.origin_pts is None:
                        delay = held
                        if (not audio and not self.presented_frames and not self.paused
                                and self.speed == 1 and not trick and (live or self.metrics.get('native_preroll') == 'primed' and buffer_live)):
                            # Let a burst of interleaved live packets accumulate
                            # once, without adding latency on every resume.
                            delay = max(delay, .35)
                            self.metrics['live_start_reserve_s'] = delay
                        self.origin_pts=seconds;self.origin_wall=time.monotonic()+delay
                    due=self.origin_wall+(seconds-self.origin_pts)/self.speed
                    now=time.monotonic()
                    cushion = getattr(self, 'live_cushion', 0.)
                    if now-due>.25 or due-now>2+cushion:
                        if audio and self.video_enabled and self.presented_frames:
                            self.metrics['audio_clock_drops']=self.metrics.get('audio_clock_drops',0)+1
                            name='audio_clock_late_drops' if now>due else 'audio_clock_ahead_drops'
                            self.metrics[name]=self.metrics.get(name,0)+1
                            self.metrics['audio_max_lateness_ms']=max(self.metrics.get('audio_max_lateness_ms',0),(now-due)*1000)
                            self.metrics['audio_max_ahead_ms']=max(self.metrics.get('audio_max_ahead_ms',0),(due-now)*1000)
                            return False
                        # A late clock alone can mean a seek or slow decoding.
                        # Only rebuild live reserve after a measured input gap.
                        hold = held
                        gap = getattr(getattr(self, 'input', None), 'last_starvation', None)
                        if (buffer_live and self.speed == 1 and not trick and not self.paused
                                and now > due and gap is not None and 0 <= now - gap < 1
                                and gap != getattr(self, 'last_recovered_gap', None)):
                            self.last_recovered_gap = gap
                            hold = min(2., max(1., cushion, now - due))
                            self.live_cushion = hold
                            self.metrics['live_cushion_s'] = round(hold, 3)
                        self.origin_pts=seconds;self.origin_wall=due=now+hold
                        self.metrics['clock_resyncs']=self.metrics.get('clock_resyncs',0)+1
                while due>time.monotonic() and not self.stopped:
                    if decode_epoch is not None and decode_epoch!=self.decode_epoch:return False
                    if generation is not None and not self.video_presenter.valid(generation):return False
                    if getattr(self,'clock_serial',0)!=serial:break
                    self.condition.wait(min(.02,max(0,due-time.monotonic())))
                if self.stopped:raise EOFError
                if generation is not None and not self.video_presenter.valid(generation):return False
                if getattr(self,'clock_serial',0)!=serial:continue
                return True
    def sound(self,frame,resampler,pid,epoch):
        for output in resampler.resample(frame):
            if epoch!=self.decode_epoch:return
            samples=bytes(output.planes[0])[:output.samples*4]
            if pid!=self.stamp_audio_pid:
                self.next_audio_stamp=None;self.stamp_audio_pid=pid
            stamp=output.time
            if stamp is None:stamp=self.next_audio_stamp
            if stamp is None:stamp=self.metrics.get('video_frame_time')
            if stamp is not None:self.next_audio_stamp=stamp+output.samples/48000
            self.metrics['audio_resampled_samples']=self.metrics.get('audio_resampled_samples',0)+output.samples
            self.metrics['audio_samples_per_frame']=output.samples
            # Audio PES packets can lead decoded B-frames by 100 ms. Waiting
            # for their clock here made video arrive in bursts. A bounded
            # audio queue uses the same clock without stalling picture decode.
            while not self.stopped and epoch==self.decode_epoch:
                try:self.audio_queue.put((stamp,samples,pid,epoch),timeout=.05);break
                except queue.Full:continue
    def picture_cadence(self,seconds,fps,cadence):
        if self.trick_mode==2:
            # A selected-picture stream cannot estimate the source cadence.
            fps=self.plane.source_fps or fps
        else:
            fps=cadence.observe(seconds,fps)
            if len(cadence.deltas)>=12:self.plane.source_fps=fps
        self.frame_interval=fps[1]/fps[0] if fps[0] else 1/25
        self.metrics['picture_interval']=self.frame_interval
        self.metrics['source_fps']=list(self.plane.source_fps) if self.plane.source_fps else None
        return fps
    def present_video(self,frame,fps,sar,*,generation=None,decode_epoch=None):
        # Reformat/scale/pack before waiting for PTS. Otherwise conversion time
        # is added to every deadline and its varying cost becomes display jitter.
        # The single shared surface is written atomically only at publication.
        if decode_epoch is not None and decode_epoch!=self.decode_epoch:return False
        if generation is not None and not self.video_presenter.valid(generation):return False
        picture=self.plane.prepare(frame)
        if not self.video_enabled or self.stopped:return False
        if frame.time is not None or self.trick_mode==2:
            if not self.pace(frame.time,generation=generation,decode_epoch=decode_epoch):return False
        with self.condition:
            if decode_epoch is not None and decode_epoch!=self.decode_epoch:return False
            if generation is not None and not self.video_presenter.valid(generation):return False
            if not self.video_enabled or self.stopped:return False
            if not self.presented_frames and self.plane.begin(self) is False:return False
            if not self.plane.publish_prepared(self,picture,fps,sar):return False
            self.presented_frames+=1
            if self.presented_frames == 1:
                self.live_audio_floor = frame.time if (getattr(self,'live_identity',None) or getattr(self,'native_live',False)) else None
                self.condition.notify_all()
            if self.plane.visible:
                self.autoplay.presented(frame.time,paused=self.paused,trick_mode=self.trick_mode or self.speed!=1)
                witness=getattr(self,'resume_witness',None)
                # Mode 2 selected pictures can have synthetic/re-written PTS.
                # Never treat that display clock as a source-film bookmark;
                # retain the last verified position until normal playback or
                # an ordinary paused seek presents a real timeline picture.
                if witness and self.trick_mode!=2:
                    witness.presented(frame.time,paused=self.paused,trick_mode=self.trick_mode or self.speed!=1)
            counts=self.metrics.setdefault('presented_by_trick_mode',{})
            mode=str(self.trick_mode);counts[mode]=counts.get(mode,0)+1
        return True
    def audio_output(self):
        from slow_video import audio_lead
        while not self.stopped:
            try:stamp,samples,pid,epoch=self.audio_queue.get(timeout=.1)
            except queue.Empty:continue
            if epoch!=self.decode_epoch or pid!=self.audio_pid or self.trick_mode:continue
            try:
                if stamp is not None and self.audio_discard_before is not None and stamp<self.audio_discard_before:continue
                if stamp is not None and not self.pace(stamp-audio_lead(self.speed,self.trick_mode),audio=True,decode_epoch=epoch):
                    self.metrics['audio_clock_drop_samples']=self.metrics.get('audio_clock_drop_samples',0)+len(samples)//4
                    continue
            except EOFError:return
            if self.stopped or epoch!=self.decode_epoch or pid!=self.audio_pid or self.trick_mode:continue
            with self.plane.lock:
                if self.plane.owner is not self or not self.video_enabled or epoch!=self.decode_epoch:
                    continue
                if self.live_audio_floor is not None and stamp is not None:
                    # Do not send a backlog of pre-picture audio in a burst.
                    if stamp + len(samples) / (48000 * 4) <= self.live_audio_floor:
                        self.metrics['live_audio_preroll_drops'] = self.metrics.get('live_audio_preroll_drops', 0) + 1
                        continue
                    self.live_audio_floor = None
                for at in range(0,len(samples),1152):
                    if epoch!=self.decode_epoch:break
                    # Channel 3 follows the shared video output. Its sequence
                    # belongs to the output, including across a source switch.
                    seq=self.plane.audio_sequence
                    packet=struct.pack('>4s5I',b'OTAU',3,seq,48000,16,2|0x100|0x200)+samples[at:at+1152]
                    self.plane.audio_sequence=(seq+1)&0xffffffff
                    if self.plane.audio_port:
                        try:self.udp.sendto(packet,('127.0.0.1',self.plane.audio_port))
                        except OSError:
                            if self.stopped:return
                            raise
                if epoch!=self.decode_epoch:continue
                if stamp is not None:self.plane.audio_pts=int(stamp*90000)
                self.metrics['audio_output_samples']=self.metrics.get('audio_output_samples',0)+len(samples)//4
    def decode(self,source,epoch,presenter):
        from slow_video import half_rate
        self.metrics['phase']='opening'
        try:
            if NATIVE_DVR and self.video_codec==5:
                # High-rate video can exhaust probing before the first audio
                # PES arrives. Give the configured native input a bounded
                # chance to supply PSI before FFmpeg takes its first read.
                deadline=time.monotonic()+1
                with source.condition:
                    while (not self.native_tables_supplied and 0 not in self.transport.pids
                           and not self.trick_mode and not self.stopped and not source.ended and epoch==self.decode_epoch
                           and time.monotonic()<deadline):
                        source.condition.wait(.025)
            if epoch!=self.decode_epoch:return
            input_source=source;preroll_target=None
            if self.video_codec==5:
                from native_video_preroll import prime_source,before_target,NAME,VOD_NAME,vod_context,PrerollAudioClock
                data = self.plane.diagnostics.parent
                vod = vod_context(data,require_request=False)
                path = data / VOD_NAME if vod else data / NAME if NATIVE_DVR else None
                self.native_live = not vod and NATIVE_DVR
                if path is not None:
                    input_source,preroll_target,outcome=prime_source(source,self.video_pid,path,identify=bool(vod))
                    if preroll_target is not None:audio_clock=PrerollAudioClock()
                    self.metrics['native_preroll']=outcome
                    self.metrics['native_preroll_target_pts90k']=preroll_target
                    if vod and outcome in ('primed','matched') and vod_context(data)==vod:
                        self.vod_generation=vod
            probe_size = getattr(input_source, 'probe_size', 32768)
            self.metrics['probe_bytes'] = probe_size
            with av.open(input_source,format='mpegts',mode='r',buffer_size=32768,
                         options={'probesize':str(probe_size),'analyzeduration':'500000'}) as container:
                streams=[s for s in container.streams if s.type in ('video','audio')]
                video=next((s for s in streams if s.type=='video' and s.id==self.video_pid),None)
                if video is None:video=next((s for s in streams if s.type=='video'),None)
                if video is None:raise ValueError('No video PID')
                video.codec_context.thread_count=2
                fps=video.guessed_rate or video.average_rate
                fps=(fps.numerator,fps.denominator) if fps else (0,1)
                cadence=FrameCadence()
                sar=video.sample_aspect_ratio
                sar=(sar.numerator,sar.denominator) if sar else (1,1)
                self.metrics['probed_audio_pids'] = [s.id for s in streams if s.type=='audio']
                resampler=av.AudioResampler(format='s16',layout='stereo',rate=48000)
                self.metrics['phase']='demuxing'
                # A live PMT update can introduce a new AVStream with the
                # same hardware PID. Selecting startup Stream objects forever
                # hides that stream. Honor the firmware's PIDs for each packet.
                for packet in container.demux():
                    if epoch!=self.decode_epoch:break
                    if packet.stream.type=='video':
                        self.metrics['last_video_packet_pos']=packet.pos
                        self.metrics['last_video_packet_size']=packet.size
                    if self.stopped:break
                    name=packet.stream.type
                    if name=='video' and packet.stream.id!=self.video_pid:continue
                    if name=='audio' and packet.stream.id!=self.audio_pid:continue
                    if name not in ('video','audio'):continue
                    if name in ('video','audio'):
                        self.metrics[name+'_packets']+=1
                        self.metrics[name+'_packet_pid']=packet.stream.id
                        self.metrics[name+'_packet_pts']=packet.pts
                        self.metrics[name+'_stream_index']=packet.stream.index
                        self.metrics[name+'_packet_seen']=time.monotonic()
                    generation=presenter.generation()
                    try:decoded=packet.decode()
                    except av.error.InvalidDataError:
                        # A tune/seek can begin with a partial compressed frame.
                        # Keep the Playpump alive for its next complete frame.
                        self.metrics['invalid_packets']=self.metrics.get('invalid_packets',0)+1
                        continue
                    for frame in decoded:
                        if epoch!=self.decode_epoch:break
                        if preroll_target is not None:
                            if isinstance(frame,av.AudioFrame) and audio_clock.stamp(frame,packet.stream.index):
                                self.metrics['audio_sample_timestamps']=self.metrics.get('audio_sample_timestamps',0)+1
                            if before_target(frame.pts,frame.time_base,preroll_target):
                                name='native_preroll_video_frames' if isinstance(frame,av.VideoFrame) else 'native_preroll_audio_frames'
                                self.metrics[name]=self.metrics.get(name,0)+1
                                continue
                        if isinstance(frame,av.VideoFrame):
                            # A damaged transition frame must not claim the
                            # shared plane or replace the last good picture.
                            if getattr(frame,'is_corrupt',False):
                                self.metrics['corrupt_video_frames']=self.metrics.get('corrupt_video_frames',0)+1
                                continue
                            self.metrics['video_frames']+=1
                            self.metrics['video_frame_time']=frame.time
                            fps=self.picture_cadence(frame.time,fps,cadence)
                            if not self.video_enabled:continue
                            if half_rate(self.trick_mode,getattr(self,'frame_interval',0),self.metrics['video_frames']):continue
                            if not presenter.valid(generation):continue
                            # A shared output's idle classic decoder can be
                            # configured while IP media is feeding another
                            # Playpump. Claim the physical picture only when
                            # this input actually produces its first frame.
                            if self.trick_mode:
                                self.present_video(frame,fps,sar,generation=generation,decode_epoch=epoch)
                            elif not presenter.submit(frame,fps,sar,generation) and presenter.error:
                                raise RuntimeError('Video presentation failed')
                        elif isinstance(frame,av.AudioFrame) and not self.trick_mode and packet.stream.id==self.audio_pid:
                            self.metrics['audio_frames']+=1
                            self.metrics['audio_frame_time']=frame.time
                            self.sound(frame,resampler,packet.stream.id,epoch)
        except (EOFError, OSError):pass
        except Exception as error:
            if not self.stopped and epoch==self.decode_epoch:
                self.plane.error=1
                print(f'OPENTE3_DECODER_ERROR {type(error).__name__} phase={self.metrics.get("phase")} errno={getattr(error,"errno",None)}',flush=True)
        finally:
            with self.condition:
                current=epoch==self.decode_epoch
                if current:self.metrics['phase']='draining';presenter.finish()
            if current:
                while not self.stopped and epoch==self.decode_epoch and not presenter.wait(.1):pass
                with self.condition:
                    if epoch==self.decode_epoch:
                        if presenter.error and not self.stopped:self.plane.error=1
                        self.metrics['phase']='ended';source.end()
    def close(self):
        row={'token':self.token,'utc':time.time(),'received_ts_bytes':self.received,
             'queued_ts_bytes':self.input.size,'presented_frames':self.presented_frames,
             'paused':self.paused,'speed':self.speed,'trick_mode':self.trick_mode,'decoder':dict(self.metrics),'input_read_wait':self.input.wait_snapshot()}
        with self.plane.lock:
            self.plane.closed_pumps.append(row)
            closed=list(self.plane.closed_pumps)
        try:
            path=self.plane.diagnostics.with_name('decoder-closed.status.json')
            path.write_text(json.dumps(closed));path.chmod(0o600)
        except OSError:pass
        with self.condition:
            self.stopped=True
            witness=getattr(self,'resume_witness',None)
            if witness:witness.close()
            self.resume_witness=None
            self.condition.notify_all()
        self.video_presenter.close()
        self.input.end();self.plane.stop(self);self.udp.close()


def serve(plane,port=11409,status_port=11410,state_path=None):
    pumps={};held={};lock=threading.RLock();data_root=plane.diagnostics.parent
    trace_events=deque(maxlen=64)
    def trace(event,pump=None,reason='',**fields):
        identity=pump.live_identity if pump else None
        current=live_handoff.snapshot(data_root);proof=live_handoff.intent(data_root,identity)
        row={'event':event,'reason':reason,'monotonic':time.monotonic(),'utc':time.time(),
            'has_identity':bool(identity),'current_live':bool(current),'typed_proof':bool(proof),
            'same_source':live_handoff.same_source(identity,current),
            'fresh_request':bool(identity and current and identity.get('owner')!=current.get('owner')),
            'enabled':bool(pump and pump.video_enabled),'input_ended':bool(pump and pump.input.ended),
            'presented':bool(pump and pump.presented_frames),**fields}
        trace_events.append(row)
        # Bounded private diagnostics only: no source IDs, owners or URLs.
        path=data_root/'decoder-handoff-trace.json';temporary=path.with_suffix('.'+str(id(trace_events))+'.tmp')
        try:
            temporary.write_text(json.dumps(list(trace_events)));temporary.chmod(0o600);temporary.replace(path)
        except OSError:pass
    def retain(token,pump):
        proof=live_handoff.intent(data_root,pump.live_identity)
        if (proof and pump.started and pump.presented_frames and not pump.stopped and not pump.video_enabled
                and pump.metrics.get('phase')!='ended'):
            pump.audio_pid=None # Closed output must be silent until AUDIO starts it.
            held[token]=pump
            trace('retain',pump,'held')
            return True
        trace('retain',pump,'rejected')
        return False
    def reap():
        while True:
            with lock:
                for token,pump in list(held.items()):
                    if not live_handoff.intent(data_root,pump.live_identity) or pump.input.ended:
                        trace('expire',pump,'held')
                        held.pop(token,None);pump.close()
                for token,pump in list(pumps.items()):
                    if pump.reconnect_deadline is not None and time.monotonic() >= pump.reconnect_deadline:
                        trace('expire', pump, 'data-disconnect')
                        pumps.pop(token)
                        pump.close()
                        if started.get(token, {}).get('enabled'):
                            restored[token] = dict(started[token])
                        continue
                    if pump.handoff_reused and (not live_handoff.reusable(data_root,pump.live_identity) or pump.input.ended):
                        trace('expire',pump,'unstarted-reopen')
                        pumps.pop(token,None);pump.lease=None;pump.close();remember(token,remove=True)
            time.sleep(.1)
    threading.Thread(target=reap,name='Live decoder handoff expiry',daemon=True).start()
    # Started Playpumps survive a decoder restart: the firmware adapter
    # reconnects with OPEN and DATA only, so resume video for those tokens.
    started={}
    try:restored={int(k):v for k,v in json.loads(state_path.read_text()).items()} if state_path else {}
    except (OSError,ValueError):restored={}
    def remember(token,**fields):
        with lock:
            if fields.get('remove'):
                started.pop(token,None);restored.pop(token,None)
            else:
                started.setdefault(token,{}).update(fields)
                if fields.get('enabled') is False:restored.pop(token,None)
            if state_path:
                try:
                    temporary=state_path.with_suffix('.tmp');temporary.write_text(json.dumps({str(k):v for k,v in started.items()}))
                    temporary.replace(state_path)
                except OSError:pass
    def control(token,pump,operation,data):
        # Called under lock for either the DATA lease or an authenticated
        # per-open generation. A control connection never owns the pump.
        if operation==AUDIO:
            if len(data)!=4:raise ValueError('Invalid audio PID')
            pid=struct.unpack('>I',data)[0]
            pump.audio_pid=None if pid==0xffffffff else pid
            if token in started:remember(token,audio_pid=pump.audio_pid)
        elif operation==RATE:
            if len(data)!=4:raise ValueError('Invalid decoder rate')
            rate=struct.unpack('>i',data)[0]/1000
            speed=pump.trick_speed if rate and pump.trick_speed is not None else rate
            pump.rate(speed);remember(token,rate=speed)
        elif operation==TRICK_STATE:
            if len(data)!=24:raise ValueError('Invalid video trick state')
            pump.trick(struct.unpack('>6I',data))
            remember(token,trick_words=list(struct.unpack('>6I',data)),rate=0 if pump.paused else pump.speed)
        elif operation==AUDIO_ADVANCE:
            if len(data)!=4:raise ValueError('Invalid audio advance')
            pump.advance_audio(struct.unpack('>I',data)[0])
        elif operation==FRAME_ADVANCE:
            if data:raise ValueError('Invalid frame advance')
            pump.advance_frame()
        elif operation==PUMP_STOP:
            if data:raise ValueError('Invalid Playpump stop')
            proof=not pump.video_enabled and live_handoff.intent(data_root,pump.live_identity)
            pump.transport_stop(defer=bool(proof))
        elif operation==PUMP_START:
            if data:raise ValueError('Invalid Playpump start')
            pump.transport_start()
        elif operation==STOP:
            if data:raise ValueError('Invalid decoder stop')
            pump.stop_video()
            if token in started:remember(token,enabled=False)
        elif operation==CLOSE:
            if data:raise ValueError('Invalid Playpump close')
            trace('close',pump,'current-generation')
            if not retain(token,pump):pump.close()
            remember(token,remove=True);pumps.pop(token,None)
        else:raise ValueError('Invalid control operation')
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            owned={}
            def adopt(token,pump,pid,codec,phase,incoming=0):
                candidate=held.get(token)
                if candidate is None:return pump
                if not live_handoff.intent(data_root,candidate.live_identity) or candidate.input.ended:
                    held.pop(token,None);candidate.close();return pump
                if not live_handoff.reusable(data_root,candidate.live_identity):return pump
                # If DATA preceded START, the placeholder owns those bytes.
                # Preserve that ordinary decode path rather than dropping or
                # duplicating input already submitted to another container.
                if pump.received or (pid,codec)!=(candidate.video_pid,candidate.video_codec):
                    held.pop(token,None);candidate.close();return pump
                if candidate.input.size+incoming>candidate.input.capacity:return pump
                trace('adopt',candidate,phase,proof_accepted=True)
                held.pop(token,None);candidate.lease=self;candidate.audio_pid=pump.audio_pid
                candidate.generation=pump.generation
                candidate.transport_stop_deferred=False
                candidate.trick_mode=pump.trick_mode;candidate.trick_speed=pump.trick_speed
                candidate.rate(0 if pump.paused else pump.speed)
                pump.close();pumps[token]=candidate;owned[token]=candidate
                if phase=='first-data':candidate.start(pid,codec)
                candidate.explicit_started=True
                candidate.live_identity=live_handoff.snapshot(data_root)
                remember(token,pid=pid,codec=codec,enabled=True,audio_pid=candidate.audio_pid,start_order=candidate.start_order)
                return candidate
            try:
                while True:
                    magic,operation,token,size=MESSAGE.unpack(read_exact(self.rfile,MESSAGE.size))
                    if magic!=MAGIC or size>256*1024:raise ValueError('Invalid decoder message')
                    data=read_exact(self.rfile,size)
                    if operation==QUEUE_STATUS:
                        if len(data)!=4:raise ValueError('Invalid Playpump queue query')
                        generation=struct.unpack('>I',data)[0]
                        with lock:
                            current=pumps.get(token)
                            valid=current is not None and current.generation==generation and generation!=0
                            queued=current.input.size if valid else 0
                            played=max(0,current.received-queued) if valid else 0
                        self.wfile.write(struct.pack('>4I',0 if valid else 2,queued,played>>32,played&0xffffffff));self.wfile.flush()
                        continue
                    if operation==CONTROL:
                        if len(data)<8:raise ValueError('Invalid decoder control')
                        command,generation=struct.unpack('>2I',data[:8])
                        with lock:
                            current=pumps.get(token)
                            valid=current is not None and current.generation==generation and generation!=0
                            if valid:control(token,current,command,data[8:])
                        self.wfile.write(struct.pack('>I',0 if valid else 2));self.wfile.flush()
                        continue
                    with lock:
                        if operation==OPEN:
                            if len(data) not in (4,8):raise ValueError('Invalid Playpump registration')
                            generation = struct.unpack('>I', data[4:])[0] if len(data) == 8 else 0
                            current = pumps.get(token)
                            if current and current.reconnect(generation, self):
                                owned[token] = current
                                self.wfile.write(struct.pack('>I', 0))
                                self.wfile.flush()
                                continue
                            # Reconnection may arrive before the previous
                            # handler's finally block runs. Its current START
                            # state is authoritative even when no startup/EOF
                            # restore entry has been produced yet. An explicit
                            # STOP must suppress an older saved restore entry.
                            resume=dict(started[token]) if token in started else restored.get(token)
                            restored.pop(token,None)
                            previous=held.pop(token,None)
                            active=pumps.pop(token,None)
                            if previous is None:previous=active
                            elif active is not None and active is not previous:active.close()
                            defer=(previous is not None and previous.presented_frames and not previous.video_enabled
                                and not previous.stopped and not previous.input.ended
                                and live_handoff.intent(data_root,previous.live_identity))
                            trace('open',previous,'deferred' if defer else 'new',candidate=previous is not None)
                            if defer:
                                previous.audio_pid=None;held[token]=previous
                            elif previous:previous.close()
                            pumps[token]=Pump(token,plane)
                            pumps[token].generation=generation
                            pumps[token].lease=self
                            pumps[token].handoff_reused=False
                            owned[token]=pumps[token]
                        # A reused hardware handle can be opened on a new TCP
                        # connection before the old connection finishes closing.
                        # Old DATA/CLOSE/finally must never touch its replacement.
                        pump=owned.get(token)
                        if pump is None or pumps.get(token) is not pump or pump.lease is not self:pump=None
                    if operation==OPEN and not defer and resume and resume.get('enabled') and resume.get('pid') is not None:
                        with lock:
                            if pumps.get(token) is pump and pump.lease is self:
                                pump.audio_pid=resume.get('audio_pid')
                                if resume.get('trick_words'):pump.trick(resume['trick_words'])
                                pump.rate(resume.get('rate',1.0))
                                pump.start_order=resume.get('start_order',0)
                                pump.start(resume['pid'],resume.get('codec',0))
                                pump.live_identity=live_handoff.snapshot(data_root)
                                remember(token,**resume)
                                print(f'OPENTE3_DECODER_RESUMED token={token} pid={resume["pid"]}',flush=True)
                    if operation==OPEN and len(data)==8:
                        self.wfile.write(struct.pack('>I',0));self.wfile.flush()
                    if operation in (DATA,DATA_ACK):
                        if pump is None:raise ValueError('Unknown Playpump')
                        received_bytes=len(data)
                        with lock:
                            if pumps.get(token) is not pump or pump.lease is not self:raise EOFError
                            if pump.explicit_started and not pump.received:
                                pump=adopt(token,pump,pump.video_pid,pump.video_codec,'first-data',len(data))
                            source=pump.input
                            if pump.transport_running:
                                pump.transport.feed(data);data=pump.align(data)
                                pump.supply_program_tables(data)
                            else:data=b''
                        try:
                            if data:source.push(data,valid=lambda:pumps.get(token) is pump and pump.lease is self and pump.input is source and pump.transport_running)
                        except EOFError:
                            # STOP wakes a paused full FIFO through CONTROL.
                            # Discard that pre-seek batch without closing the
                            # still-valid DATA lease or its replacement input.
                            if (pumps.get(token) is not pump or pump.lease is not self or
                                    pump.input is source and pump.transport_running):raise
                        with lock:
                            if pump.input is source and pump.transport_running:pump.received+=received_bytes
                        if operation==DATA_ACK:
                            self.wfile.write(struct.pack('>I',0));self.wfile.flush()
                    elif operation==START:
                        if pump is None or len(data)!=8:raise ValueError('Invalid decoder start')
                        pid,codec=struct.unpack('>2I',data)
                        with lock:
                            if pumps.get(token) is not pump or pump.lease is not self:raise ValueError('Replaced Playpump')
                            pump=adopt(token,pump,pid,codec,'explicit-start')
                            # An explicit start can select this input again.
                            # A seek's internal transport restart cannot.
                            if not pump.video_enabled or pump is not plane.owner:
                                pump.start_order=time.monotonic_ns()
                            pump.start(pid,codec)
                            pump.explicit_started=True;pump.handoff_reused=False
                            pump.live_identity=live_handoff.snapshot(data_root)
                            trace('start',pump,'explicit')
                            remember(token,pid=pid,codec=codec,enabled=True,audio_pid=pump.audio_pid,start_order=pump.start_order)
                        self.wfile.write(struct.pack('>I',0));self.wfile.flush()
                    elif operation in (AUDIO,RATE,TRICK_STATE,AUDIO_ADVANCE,FRAME_ADVANCE,STOP,CLOSE,PUMP_START,PUMP_STOP) and pump is not None:
                        with lock:
                            if pumps.get(token) is pump and pump.lease is self:
                                control(token,pump,operation,data)
                        if operation==CLOSE:owned.pop(token,None)
                    elif operation==WINDOW:
                        try:plane.window(data)
                        except ValueError as error:
                            # One malformed window message must not drop the
                            # connection (and with it the playing Playpump).
                            print(f'OPENTE3_DECODER_WINDOW_IGNORED {error}',flush=True)
                    elif operation==WINDOW_INPUTS:
                        try:plane.window_inputs(data)
                        except ValueError as error:
                            print(f'OPENTE3_DECODER_WINDOW_INPUTS_IGNORED {error}',flush=True)
                    elif operation==CHANNEL_CHANGE_MODE:
                        try:plane.channel_change(data)
                        except ValueError as error:
                            print(f'OPENTE3_DECODER_CHANNEL_CHANGE_IGNORED {error}',flush=True)
            except (EOFError,ConnectionError,OSError):pass
            except Exception as error:print(f'OPENTE3_DECODER_CONNECTION_ERROR {type(error).__name__}: {error}',flush=True)
            finally:
                with lock:
                    for token,pump in owned.items():
                        if pumps.get(token) is not pump or pump.lease is not self:
                            trace('eof',pump,'stale-owner');continue
                        if pump.wait_for_reconnect():
                            continue
                        trace('eof',pump,'current-owner')
                        pump.close()
                        pumps.pop(token,None)
                        # The adapter reconnects with OPEN and DATA only (no
                        # START), so resume a started Playpump on that OPEN.
                        if started.get(token,{}).get('enabled'):restored[token]=dict(started[token])
    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address=True;daemon_threads=True
    def status():
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
            udp.bind(('127.0.0.1',status_port))
            while True:
                data,peer=udp.recvfrom(64)
                if data==b'OTVQ\0\0\0\1':udp.sendto(plane.status(),peer)
                elif len(data)==20 and data[:8]==b'OTVQ\0\0\0\2':
                    udp.sendto(plane.status_v2(*struct.unpack('>3I',data[8:])),peer)
    threading.Thread(target=status,name='Nexus status',daemon=True).start()
    def diagnostics():
        while True:
            with plane.lock:
                owner=plane.owner
                row={'observed_at':time.monotonic(),'published_video_frames':plane.frames,
                     'window_input_mask':plane.attached_mask,'channel_change_mode':plane.channel_change_mode,
                     'video_rect':plane.rect,'preview_rect':plane.preview_rect,'output_size':plane.output_size,
                     'plane_sequence':plane.sequence,'window_events':list(plane.window_events),
                     'published_video_pts90k':plane.pts,'audio_pts90k':plane.audio_pts,'visible':plane.visible,
                     'owner':owner.token if owner else None,'owner_generation':getattr(owner,'generation',None)}
                samples=list(plane.presentation_samples)
                if len(samples)>2 and samples[-1][0]>samples[0][0]:
                    gaps=sorted((b[0]-a[0])*1000 for a,b in zip(samples,samples[1:]))
                    row['decoded_presentation_timing']={
                        'sample_frames':len(samples),
                        'frames_per_second':(len(samples)-1)/(samples[-1][0]-samples[0][0]),
                        'gap_median_ms':gaps[len(gaps)//2],
                        'gap_95th_ms':gaps[int((len(gaps)-1)*.95)],'gap_max_ms':gaps[-1]}
                if owner:row.update({'received_ts_bytes':owner.received,'buffered_ts_bytes':owner.input.size,
                    'paused':owner.paused,'speed':owner.speed,'video_pid':owner.video_pid,'audio_pid':owner.audio_pid,
                    'decode_thread_alive':getattr(owner,'thread',None) is not None and owner.thread.is_alive(),
                    'decoder':dict(owner.metrics),'transport':owner.transport.snapshot(),
                    'input_read_wait':owner.input.wait_snapshot(),
                    'video_presentation_queue':owner.video_presenter.snapshot()})
            with lock:
                row['inputs']=[{'token':pump.token,'generation':getattr(pump,'generation',None),'received_ts_bytes':pump.received,
                    'buffered_ts_bytes':pump.input.size,'video_enabled':pump.video_enabled,
                    'paused':pump.paused,'presented_frames':pump.presented_frames,
                    'input_read_wait':pump.input.wait_snapshot(),
                    'decoder':dict(pump.metrics),'video_presentation_queue':pump.video_presenter.snapshot()} for pump in pumps.values()]
            plane.diagnostics.write_text(json.dumps(row,indent=2))
            time.sleep(2)
    threading.Thread(target=diagnostics,name='Nexus diagnostics',daemon=True).start()
    with Server(('127.0.0.1',port),Handler) as server:
        print(f'OPENTE3_DECODER_LIBRARY version={av.__version__}',flush=True)
        print(f'OPENTE3_DECODER_READY port={port}',flush=True);server.serve_forever()


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,default=ROOT/'research/brf/boot/native-video.live')
    cli.add_argument('--port',type=int,default=11409)
    cli.add_argument('--status-port',type=int,default=11410)
    cli.add_argument('--audio-port',type=int,default=11403,help='zero disables audible output in isolated tests')
    args=cli.parse_args()
    from linux_video import VideoServer
    plane=Plane(args.output,args.audio_port,network=VideoServer() if sys.platform=='linux' else None)
    import faulthandler
    faulthandler.enable(all_threads=True)
    try:serve(plane,args.port,args.status_port,args.output.parent/'decoder-pumps.json')
    finally:plane.close()
