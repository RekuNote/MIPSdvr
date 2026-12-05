"""Native tuner DVR feeder (experimental): one MPEG-TS stream per virtual tuner.

native/nexus_transport.c connects to 127.0.0.1:11430+N (10.0.2.2 in the
firmware namespace) for tuner N's record pump and section filters. Each tuner
plays the Jellyfin channel it was tuned to. Every client receives the live TS
from the moment it connects. Slow clients have bounded buffering; an exhausted
client is explicitly disconnected rather than receiving silently damaged TS.

Channel selection is a stand-in until the native lineup carries tuning data:
the session's /run/opente3-nimN tune record, mapped through
jellyfin/tuner-channels.json ({"<frequency>": "<channel id>"}), else the
channel in tuner-test-channel, else the last live channel.
"""
import json,os,queue,socket,sys,threading,time
from pathlib import Path
from tuner_failure_diagnostics import FailureStats

PORT=11430
TUNERS=4
IDLE=10
CHUNK=188*64
CLIENT_BYTES=8*1024*1024


class ClockStats:
    """Payload-free PCR continuity, independently of decoded video clocks."""
    def __init__(self):
        self.tail=b'';self.first_wall=None;self.last_wall=None;self.last=None
        self.ticks=0;self.samples=0;self.forward_jumps=0;self.backward_jumps=0
    def feed(self,data):
        data=self.tail+data;count=len(data)//188;now=time.monotonic()
        for at in range(0,count*188,188):
            p=data[at:at+188]
            if p[0]!=0x47 or not p[3]&0x20 or p[4]<7 or not p[5]&0x10:continue
            value=(p[6]<<25)|(p[7]<<17)|(p[8]<<9)|(p[9]<<1)|(p[10]>>7)
            if self.last is not None:
                delta=(value-self.last)&((1<<33)-1)
                if delta>1<<32:delta-=1<<33
                self.ticks+=delta
                self.forward_jumps+=delta>90000
                self.backward_jumps+=delta<0
            if self.first_wall is None:self.first_wall=now
            self.last_wall=now;self.last=value;self.samples+=1
        self.tail=data[count*188:]
    def snapshot(self):
        return dict(samples=self.samples,pcr_seconds=self.ticks/90000,
                    wall_seconds=self.last_wall-self.first_wall if self.first_wall is not None else 0,
                    forward_jumps=self.forward_jumps,backward_jumps=self.backward_jumps)


def data():
    from setup_linux_translation import data_root
    return Path(data_root())


def tuned(index):
    root=data()
    try:
        session=json.loads((root/'viewer-session.json').read_text())['session_id']
        fields=(root/'linuxfs/sessions'/session/f'run/opente3-nim{index}').read_text().split()
        # "request word0 word1 modulation word3" (native/linux_user_disk.c);
        # the carrier frequency is the largest tune word.
        mapping=json.loads((root/'jellyfin/tuner-channels.json').read_text())
        # Digital tunes put the frequency at a different word; take any match.
        for value in fields[1:]:
            if str(int(value)) in mapping:return mapping[str(int(value))]
    except (OSError,ValueError,KeyError,IndexError):pass
    for name in ('tuner-test-channel','jellyfin/last-live-channel.json'):
        try:
            text=(root/name).read_text().strip()
            return json.loads(text)['id'] if text.startswith('{') else text
        except (OSError,ValueError,KeyError):pass
    return None


class Tuner:
    def __init__(self,index,source,ffmpeg):
        self.index,self.source,self.ffmpeg=index,source,ffmpeg
        self.clients=set();self.connections={};self.lock=threading.Lock();self.stream=None;self.identity=None;self.idle=None
        self.client_overflows=0;self.retunes=0;self.bytes_received=0;self.clock=ClockStats();self.failures=FailureStats()

    def attach(self,connection):
        output=queue.Queue(maxsize=(CLIENT_BYTES+CHUNK-1)//CHUNK)
        with self.lock:
            identity=tuned(self.index)
            if self.stream and identity and identity!=self.identity:self.stop(retune=True)
            self.clients.add(output);self.idle=None
            self.connections[output]=connection
            if self.stream is None:
                try:self.start()
                except Exception as error:
                    failure=self.failures.record(error)
                    if failure is not None:
                        print('OPENTE3_TUNER_FEED_FAILED '+json.dumps(dict(tuner=self.index,**failure),sort_keys=True),flush=True)
            if self.stream is None:
                self.clients.discard(output);self.connections.pop(output,None);connection.close();return
        try:
            while True:
                chunk=output.get()
                if chunk is None:break
                connection.sendall(chunk)
        except OSError:pass
        finally:
            with self.lock:
                self.clients.discard(output)
                self.connections.pop(output,None)
                if not self.clients:self.idle=time.monotonic()
            connection.close()

    def start(self):
        identity=tuned(self.index)
        if not identity:
            print(f'OPENTE3_TUNER_FEED tuner={self.index} channel=none',flush=True);return
        from jellyfin_media import LiveStream
        try:
            owner=self.source.source_for(identity) if hasattr(self.source,'source_for') else self.source
            self.stream=LiveStream(owner.client,identity,self.ffmpeg,best=True,realtime=True)
        except Exception:
            # Channels added in Jellyfin after start-up: rebuild the source once.
            from jellyfin_source import configured_source
            self.source=configured_source('api')
            owner=self.source.source_for(identity) if hasattr(self.source,'source_for') else self.source
            self.stream=LiveStream(owner.client,identity,self.ffmpeg,best=True,realtime=True)
        self.identity=identity
        self.clock=ClockStats()
        print(f'OPENTE3_TUNER_FEED tuner={self.index} channel={identity}',flush=True)
        threading.Thread(target=self.pump,args=(self.stream,),daemon=True).start()

    def pump(self,stream):
        while True:
            chunk=stream.process.stdout.read(CHUNK)
            with self.lock:
                if not chunk or self.stream is not stream:break
                self.broadcast(chunk)
        with self.lock:
            if self.stream is stream:self.stop()

    def end_output(self,output,discard=False):
        if discard:
            while True:
                try:output.get_nowait()
                except queue.Empty:break
            connection=self.connections.get(output)
            if connection:
                try:connection.shutdown(socket.SHUT_RDWR)
                except OSError:pass
        while True:
            try:output.put_nowait(None);break
            except queue.Full:
                try:output.get_nowait()
                except queue.Empty:pass

    def broadcast(self,chunk):
        """Called with the tuner lock; one slow client cannot damage another."""
        self.bytes_received+=len(chunk);self.clock.feed(chunk)
        for output in list(self.clients):
            try:output.put_nowait(chunk)
            except queue.Full:
                self.client_overflows+=1
                self.end_output(output,discard=True)
                self.clients.discard(output);self.connections.pop(output,None)
                if not self.clients:self.idle=time.monotonic()
                print(f'OPENTE3_TUNER_CLIENT_OVERFLOW tuner={self.index}',flush=True)

    def stop(self,retune=False):
        stream,self.stream=self.stream,None
        if retune:
            self.retunes+=1;print(f'OPENTE3_TUNER_RETUNE tuner={self.index}',flush=True)
        for output in list(self.clients):
            self.end_output(output,discard=retune)
        if stream:
            try:stream.close()
            except Exception:pass

    def reap(self):
        identity=tuned(self.index)
        with self.lock:
            if self.stream and identity and identity!=self.identity:
                self.stop(retune=True)
            if self.stream and not self.clients and self.idle and time.monotonic()-self.idle>IDLE:self.stop()

    def snapshot(self):
        with self.lock:
            return dict(tuner=self.index,clients=len(self.clients),stream_active=self.stream is not None,
                        client_overflows=self.client_overflows,retunes=self.retunes,bytes_received=self.bytes_received,
                        clock=self.clock.snapshot(),failures=self.failures.snapshot(),progress=dict(getattr(self.stream,'progress',{})),
                        warnings=dict(getattr(self.stream,'warning_counts',{})))


def serve(tuner):
    listener=socket.socket();listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    listener.bind(('127.0.0.1',PORT+tuner.index));listener.listen(8)
    while True:
        connection,_=listener.accept()
        threading.Thread(target=tuner.attach,args=(connection,),daemon=True).start()


def main():
    if Path('/etc/opente3/host.json').is_file():
        from debian_config import read_settings,connection_environment
        os.environ.update(connection_environment(read_settings()))
        os.environ.setdefault('OPENTE3_TRANSLATION_DATA','/var/lib/opente3')
    from linux_jellyfin import environment
    os.environ.update(environment())
    from jellyfin_source import configured_source
    source=configured_source('api')
    tuners=[Tuner(i,source,'/usr/bin/ffmpeg') for i in range(TUNERS)]
    for tuner in tuners:threading.Thread(target=serve,args=(tuner,),daemon=True).start()
    print('OPENTE3_TUNER_FEEDER_READY',flush=True)
    while True:
        time.sleep(2)
        for tuner in tuners:tuner.reap()
        # One private bounded record per tuner; no URLs, source IDs or payload.
        target=data()/'tuner-feeder.status.json';pending=target.with_suffix('.tmp')
        pending.write_text(json.dumps(dict(observed_at=time.monotonic(),tuners=[t.snapshot() for t in tuners])))
        pending.chmod(0o600);pending.replace(target)


if __name__=='__main__':main()
