"""Prime native TS decoding only from an exact current-tuner byte witness.

Eight unchanged TS packets must occur exactly once in a current, bounded
tuner history. Only its preceding SPS/PPS/IDR is returned. No channel ID,
hardware token, PID alone, URL, last picture, or cached decoder authorizes it.
"""
from collections import deque
from fractions import Fraction
import io,os,socket,stat,struct,threading,time
from pathlib import Path
from tuner_clock import pes_stamp,unwrap,WRAP

PACKET=188
WITNESS=8*PACKET
LIMIT=2*1024*1024  # Four tuner histories total at most 8 MiB.
TTL=6.
NAME='native-video-preroll.sock'
VOD_NAME='vod-video-preroll.sock'
REQUEST=struct.Struct('>4sIIQ')
REPLY=struct.Struct('>4sI')


def video_pts(data,pid):
    """First complete configured-video PES timestamp, never an inferred time."""
    for at in range(0,len(data)-PACKET+1,PACKET):
        p=data[at:at+PACKET]
        if p[0]!=0x47 or p[1]&0x80 or not p[1]&0x40 or not p[3]&0x10:continue
        if ((p[1]&31)<<8|p[2])!=pid:continue
        start=4+(1+p[4] if p[3]&0x20 else 0)
        pes=p[start:]
        if len(pes)<14 or pes[:3]!=b'\0\0\1' or not 0xe0<=pes[3]<=0xef:continue
        flags=pes[7]>>6
        if flags in (2,3) and pes[8]>=5:
            value=pes_stamp(pes[9:14],3 if flags==3 else 2)
            if value is not None:return value
    return None


def before_target(pts,time_base,target):
    if target is None:return False
    if pts is None or time_base is None:return True
    ticks=round(pts*time_base*90000)
    return unwrap(ticks%WRAP,target)<target


class PrerollAudioClock:
    """Time consecutive PCM frames from the same stream within one decode."""
    def __init__(self):
        self.stream=None
        self.next_time=None

    def stamp(self,frame,index):
        # AAC may have one timestamp per PES and many frames per PES.
        # Keep exact sample time until converting to the decoder's ticks.
        rate=frame.sample_rate
        base=frame.time_base
        if not rate or not base or self.stream!=(index,rate):
            self.next_time=None
            self.stream=(index,rate)
        if not rate or not base:return False
        missing=frame.pts is None
        if missing:
            if self.next_time is None:return False
            frame.pts=round(self.next_time/base)
        else:
            self.next_time=frame.pts*base
        self.next_time+=Fraction(frame.samples,rate)
        return missing


class History:
    def __init__(self,limit=LIMIT,clock=time.monotonic):
        self.limit=limit;self.clock=clock;self.lock=threading.RLock()
        self.reset()
    def reset(self,epoch=None):
        with self.lock:
            self.epoch=epoch;self.parts=deque();self.length=0;self.end=0;self.tail=b''
            self.codes=b'';self.pes={};self.candidates={};self.starts=deque(maxlen=128);self.updated=0.
    def feed(self,data):
        with self.lock:
            if self.epoch is None:return
            data=self.tail+data;complete=len(data)//PACKET*PACKET;self.tail=data[complete:]
            data=data[:complete]
            if not data:return
            # FFmpeg's native feed is packet-aligned. Refuse corrupt history
            # rather than guess a boundary or search a different tuner.
            if data[::PACKET]!=b'G'*(len(data)//PACKET):self.reset();return
            start=self.end;self.parts.append(data);self.length+=len(data);self.end+=len(data)
            scan=self.codes+data;base=start-len(self.codes);at=0
            while True:
                at=scan.find(b'\0\0\1',at)
                if at<0 or at+3>=len(scan):break
                absolute=base+at;packet_start=absolute//PACKET*PACKET
                local=packet_start-base
                # The four-byte lookbehind can contain a prefix but not its
                # packet header. Such a boundary is simply not a candidate.
                if local>=0 and local+PACKET<=len(scan):
                    p=scan[local:local+PACKET];code=scan[at+3]
                    pid=(p[1]&31)<<8|p[2]
                    payload=4+(1+p[4] if p[3]&0x20 else 0)
                    if p[3]&0x10 and absolute-packet_start>=payload:
                        if 0xe0<=code<=0xef and p[1]&0x40 and (pid in self.pes or len(self.pes)<32):
                            self.pes[pid]=packet_start;self.candidates.pop(pid,None)
                        elif code&31==7 and pid in self.pes:
                            self.candidates[pid]=[self.pes[pid],False]
                        elif code&31==8 and pid in self.candidates:self.candidates[pid][1]=True
                        elif code&31==5:
                            candidate=self.candidates.pop(pid,None)
                            if candidate and candidate[1] and (candidate[0],pid) not in self.starts:
                                self.starts.append((candidate[0],pid))
                at+=3
            self.codes=data[-PACKET:]  # Keep a full prior header for split reads.
            while self.length>self.limit and self.parts:
                self.length-=len(self.parts.popleft())
            floor=self.end-self.length
            while self.starts and self.starts[0][0]<floor:self.starts.popleft()
            self.pes={pid:offset for pid,offset in self.pes.items() if offset>=floor}
            self.candidates={pid:c for pid,c in self.candidates.items() if c[0]>=floor}
            self.updated=self.clock()
    def lookup(self,witness,pid,*,identify=False):
        if len(witness)!=WITNESS or witness[::PACKET]!=b'G'*8:return None
        # Require real video content; repeated null/PAT/clock packets cannot
        # stand in for a media identity, even if they happen to match.
        if not all((((witness[i+1]&31)<<8)|witness[i+2])==pid
                   for i in range(0,WITNESS,PACKET)):return None
        with self.lock:
            if self.epoch is None or not 0<=self.clock()-self.updated<=TTL:return None
            raw=b''.join(self.parts)
            positions=[at for at in range(0,len(raw),PACKET) if ((raw[at+1]&31)<<8|raw[at+2])==pid]
            video=b''.join(raw[at:at+PACKET] for at in positions);at=video.find(witness)
            if at<0 or at%PACKET or video.find(witness,at+1)>=0:return None
            absolute=self.end-self.length+positions[at//PACKET]
            starts=[offset for offset,video in self.starts if video==pid and offset<=absolute]
            if not starts:return b'' if identify else None
            first=starts[-1]-(self.end-self.length)
            prefix=b''.join(raw[pos:pos+PACKET] for pos in positions if first<=pos<positions[at//PACKET])
            return prefix if len(prefix)<=LIMIT and len(prefix)%PACKET==0 else None


def read_exact(connection,size):
    data=bytearray()
    while len(data)<size:
        part=connection.recv(size-len(data))
        if not part:raise ConnectionError('Preroll connection ended')
        data.extend(part)
    return bytes(data)


class Server:
    def __init__(self,path,histories,uid):
        self.path=Path(path);self.histories=histories;self.uid=uid;self.closed=threading.Event()
        self.server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        # Do not unlink an unknown path or another process's live endpoint.
        if self.path.exists():
            st=self.path.lstat()
            if not stat.S_ISSOCK(st.st_mode) or st.st_uid not in (os.geteuid(),uid):raise ValueError('Preroll socket ownership')
            try:
                with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as probe:probe.connect(str(self.path))
            except ConnectionRefusedError:self.path.unlink()
            else:raise ValueError('Preroll endpoint already active')
        self.server.bind(str(self.path));os.chown(self.path,uid,-1);self.path.chmod(0o600)
        self.inode=self.path.stat().st_ino;self.server.listen(2);self.server.settimeout(.2)
        self.thread=threading.Thread(target=self.run,name='Native exact-source preroll',daemon=True);self.thread.start()
    def run(self):
        recent=deque(maxlen=8)
        while not self.closed.is_set():
            try:connection,_=self.server.accept()
            except socket.timeout:continue
            except OSError:return
            with connection:
                try:
                    connection.settimeout(.15)
                    _,uid,_=struct.unpack('3i',connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                    if uid!=self.uid:continue
                    now=time.monotonic()
                    if len(recent)==8 and now-recent[0]<1:continue
                    recent.append(now)
                    magic,pid,length,target=REQUEST.unpack(read_exact(connection,REQUEST.size))
                    if magic not in (b'NPR1',b'NPR2') or length!=WITNESS or not 0<pid<0x1fff or target>=WRAP:continue
                    identify=magic==b'NPR2'
                    witness=read_exact(connection,length);matches=[]
                    if video_pts(witness,pid)!=target:continue
                    for history in self.histories:
                        with history.lock:
                            prefix=history.lookup(witness,pid,identify=identify)
                            if prefix is not None:matches.append((history,history.epoch,prefix))
                    # Two tuners with the same source are ambiguous too: do
                    # not select one by channel, PID, index, or token.
                    if len(matches)==1:
                        history,epoch,prefix=matches[0]
                        # Serialize the final epoch check with reset/retune.
                        # A slow local client has the same .15-second bound.
                        with history.lock:
                            if history.epoch is not epoch:prefix=None
                            response=b'NPR2' if identify and prefix is not None else b'NPR1'
                            connection.sendall(REPLY.pack(response,len(prefix) if prefix else 0)+(prefix or b''))
                    else:connection.sendall(REPLY.pack(b'NPR1',0))
                except (OSError,ValueError,ConnectionError,struct.error):pass
    def close(self):
        self.closed.set();self.server.close();self.thread.join(.3)
        try:
            if self.path.lstat().st_ino==self.inode:self.path.unlink()
        except FileNotFoundError:pass


def fetch(path,witness,pid,target,*,identify=False):
    """One bounded transition query; absence/ambiguity leaves native TS alone."""
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
            connection.settimeout(.15);connection.connect(str(path))
            _,uid,_=struct.unpack('3i',connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            if uid not in (0,os.geteuid()):return None
            requested=b'NPR2' if identify else b'NPR1'
            connection.sendall(REQUEST.pack(requested,pid,len(witness),target)+witness)
            magic,length=REPLY.unpack(read_exact(connection,REPLY.size))
            if magic!=requested or length>LIMIT or length%PACKET:return None
            if not length:return b'' if identify else None
            prefix=read_exact(connection,length)
            return prefix if prefix[::PACKET]==b'G'*(length//PACKET) else None
    except (OSError,ValueError,ConnectionError,struct.error):return None


class Source(io.RawIOBase):
    def __init__(self,source,prefix):self.source=source;self.prefix=prefix
    def readable(self):return True
    def seekable(self):return False
    def read(self,size=-1):
        if size<0:size=32768
        if self.prefix:
            value=self.prefix[:size];self.prefix=self.prefix[len(value):];return value
        return self.source.read(size)


def vod_context(data, *, require_request=True):
    """The active native VOD generation, shared across seeks in one title."""
    import json
    import re
    data = Path(data)
    try:
        view = json.loads((data / 'viewer-session.json').read_text())
        session = view['session_id']
        if not view['running'] or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', session):
            return None
        active = data / 'linuxfs/sessions' / session / 'run/opente3-vod-active'
        with active.open() as marker:
            identity = marker.read(81).strip()
            stat = os.fstat(marker.fileno())
        if not identity:
            return None
        if require_request:
            media = json.loads((data / 'jellyfin/current-media.json').read_text())
            if media['kind'] != 'vod' or media['session'] != session or media['id'] != identity:
                return None
        return session,identity,stat.st_dev,stat.st_ino
    except (OSError, ValueError, KeyError, TypeError):
        return None


def vod_path(data):
    return Path(data) / VOD_NAME if vod_context(data) else None


def prime_source(source,pid,path,query=fetch,*,identify=False):
    """Consume the normal startup probe once and return an exact video prefix.

    Original FIFO accounting still goes through source.read. Only this fresh
    software decoder sees the earlier video references. Native SCT/disk data,
    pointers and transport bytes are never edited or replayed to the firmware.
    """
    buffered=bytearray();began=time.monotonic();target=None;first=None;witness=[]
    while len(buffered)<256*1024:
        value=source.read_preroll(32768,began+.15) if hasattr(source,'read_preroll') else source.read(32768)
        if not value:break
        buffered.extend(value)
        # Search only the bounded startup probe; transitions are infrequent.
        target=None;first=None;witness=[]
        for at in range(0,len(buffered)-PACKET+1,PACKET):
            p=bytes(buffered[at:at+PACKET])
            if p[0]!=0x47:return Source(source,bytes(buffered)),None,'unaligned'
            if ((p[1]&31)<<8|p[2])!=pid:continue
            if first is None:
                target=video_pts(p,pid)
                if target is None:continue
                first=at
            witness.append(p)
            if len(witness)==8:break
        if len(witness)==8 or time.monotonic()-began>=.15:break
    if first is None or len(witness)!=8:return Source(source,bytes(buffered)),None,'no-witness'
    options={'identify':True} if identify else {}
    prefix=query(path,b''.join(witness),pid,target,**options)
    if not prefix:
        return Source(source,bytes(buffered)),None,'matched' if identify and prefix==b'' else 'unavailable'
    # Keep the probe's PSI/audio in front of the earlier video references.
    # Otherwise seconds of video-only preroll exhaust FFmpeg's short probe:
    # PyAV selects video alone, or opens AAC without its parser and drops
    # most of each multi-frame PES. Only this private decoder's interleave
    # changes. Each PID retains its exact bytes/order, including every audio
    # packet once; native transport and FIFO accounting remain untouched.
    complete=len(buffered)//PACKET*PACKET
    head=b''.join(buffered[at:at+PACKET] for at in range(0,complete,PACKET)
                  if ((buffered[at+1]&31)<<8|buffered[at+2])!=pid)
    video=b''.join(buffered[at:at+PACKET] for at in range(first,complete,PACKET)
                   if ((buffered[at+1]&31)<<8|buffered[at+2])==pid)
    result=Source(source,head+prefix+video+bytes(buffered[complete:]))
    # A short first read may contain only video. Let FFmpeg reach the
    # original PAT/PMT and audio even after a long video-only prefix.
    # The prefix is capped at LIMIT and this is a probe ceiling, not a read.
    result.probe_size=len(prefix)+256*1024
    return result,target,'primed'
