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
from tuner_clock import ClockStats,TuneEpoch
from native_video_preroll import History,Server,NAME

PORT=11430
TUNERS=4
IDLE=10
CHUNK=188*64
CLIENT_BYTES=8*1024*1024
CLIENT_STALL_SECONDS=1
REOPEN_ATTEMPTS=2
REOPEN_STABLE_SECONDS=30
# Backoff before reopen N is REOPEN_BACKOFF_SECONDS*N, so the worst-case wait before
# the final detach is REOPEN_BACKOFF_SECONDS*(1+...+REOPEN_ATTEMPTS) = 3 s.
REOPEN_BACKOFF_SECONDS=1.0
# A Jellyfin PlaybackInfo timeout or a single refused connection is retried on the
# same owner while the firmware is still attached; only the final failure detaches.
OPEN_RETRY_ATTEMPTS=1
OPEN_RETRY_BACKOFF=1.0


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
        self.owner=None;self.owner_worker=None;self.owner_wake=threading.Event();self.owner_shutdown=threading.Event()
        self.epoch=None
        self.video_history=History()
        self.client_space=threading.Event();self.source_reopens=0;self.backpressure_waits=0

    def attach(self,connection):
        output=queue.Queue(maxsize=max(1,CLIENT_BYTES//CHUNK))
        retired=None
        with self.lock:
            identity=tuned(self.index)
            active=self.owner.identity if self.owner else self.identity if self.stream else None
            if active and identity and identity!=active:retired=self._detach_locked(retune=True)
        self._retire(retired)
        with self.lock:
            self.clients.add(output);self.idle=None
            self.connections[output]=connection
            if self.stream is None and self.owner is None:
                try:self.start()
                except Exception as error:
                    failure=self.failures.record(error)
                    if failure is not None:
                        print('OPENTE3_TUNER_FEED_FAILED '+json.dumps(dict(tuner=self.index,**failure),sort_keys=True),flush=True)
            owner=self.owner
            if self.stream is None and owner is None:
                self.clients.discard(output);self.connections.pop(output,None);connection.close();return
        try:
            if owner is not None and not owner.ready.wait(45):
                with self.lock:
                    retired=self._detach_locked() if self.owner is owner else None
                self._retire(retired)
                return
            while True:
                chunk=output.get()
                self.client_space.set()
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
        from types import SimpleNamespace
        if self.epoch is None or self.epoch.identity!=identity:
            self.epoch=TuneEpoch(identity);self.clock=self.epoch.clock
        self.owner=SimpleNamespace(identity=identity,source=self.source,stream=None,started=False,
                                   ready=threading.Event(),done=threading.Event(),cancel=threading.Event(),
                                   epoch=self.epoch,timestamp_offset=0)
        if self.owner_worker is None:
            self.owner_worker=threading.Thread(target=self._own_streams,name=f'Tuner {self.index} stream owner',daemon=True)
            self.owner_worker.start()
        self.owner_wake.set()

    def _open_stream(self,identity,source,*,ticket=None):
        from jellyfin_media import LiveStream
        if ticket is None:
            with self.lock:ticket=self.owner
        def offset():
            with self.lock:
                current=self.owner
                if current is None or current is not ticket or current.cancel.is_set() or current.identity!=identity or current.epoch is not self.epoch:
                    raise RuntimeError('Tuner construction was superseded')
                current.timestamp_offset=current.epoch.offset()
                return current.timestamp_offset
        try:
            offset()
            owner=source.source_for(identity) if hasattr(source,'source_for') else source
            stream=LiveStream(owner.client,identity,self.ffmpeg,best=True,realtime=True,timestamp_offset=offset(),diagnostic_context=self.index,continuity=ticket.epoch.continuity)
        except Exception as error:
            offset()  # A cancelled old ticket must not fetch another source.
            # A transport failure does not invalidate the channel's owner.
            # Rebuilding every provider here multiplied a source timeout by
            # unrelated provider discovery before the existing retry could run.
            from urllib.error import HTTPError
            cause=error
            for _ in range(4):
                if isinstance(cause,HTTPError):
                    if cause is error or cause.code>=500:raise
                elif isinstance(cause,OSError):raise
                cause=getattr(cause,'__cause__',None)
                if cause is None:break
            # Channels added in Jellyfin after start-up: rebuild the source once.
            from jellyfin_source import configured_source
            source=configured_source('api')
            owner=source.source_for(identity) if hasattr(source,'source_for') else source
            stream=LiveStream(owner.client,identity,self.ffmpeg,best=True,realtime=True,timestamp_offset=offset(),diagnostic_context=self.index,continuity=ticket.epoch.continuity)
        return stream,source

    def _own_streams(self):
        # Linux PDEATHSIG follows the creating THREAD, not just its process.
        # Shared ffmpeg must outlive whichever native client connected first.
        # One persistent owner serializes construction/read/close and skips
        # cancelled tickets without accumulating concurrent constructors.
        while not self.owner_shutdown.is_set():
            self.owner_wake.wait();self.owner_wake.clear()
            with self.lock:
                owner=self.owner
                if owner is None or owner.cancel.is_set():continue
                owner.started=True
            stream=None;reopens=0
            try:
                while not owner.cancel.is_set():
                    try:
                        stream,source=self._open_with_retry(owner)
                        with self.lock:
                            owner.stream=stream
                            publish=self.owner is owner and not owner.cancel.is_set() and owner.epoch is self.epoch
                            if publish:
                                self.stream=stream;self.identity=owner.identity;self.source=source;owner.source=source
                                if not reopens:self.video_history.reset(owner.epoch)
                                self.clock.begin_stream(owner.timestamp_offset)
                                owner.ready.set()
                        if not publish:break
                        began=time.monotonic();clock_ticks=self.clock.ticks
                        print(f'OPENTE3_TUNER_FEED tuner={self.index} channel={owner.identity}',flush=True)
                        failure=self.pump(stream,owner,recover=True)
                    finally:
                        self._close_stream(stream);stream=None
                    with self.lock:
                        current=self.owner is owner and not owner.cancel.is_set() and owner.epoch is self.epoch
                        if not current or not isinstance(failure,(EOFError,TimeoutError,OSError)):break
                        if (time.monotonic()-began>=REOPEN_STABLE_SECONDS and
                            self.clock.ticks-clock_ticks>=REOPEN_STABLE_SECONDS*90000):reopens=0
                        if reopens>=REOPEN_ATTEMPTS:
                            self._detach_locked();break
                        reopens+=1;self.source_reopens+=1
                    # Keep this exact owner/epoch and queued bytes while a new
                    # mux is opened. Its existing overlap/clock path decides
                    # what may be emitted, never a client reconnection.
                    if owner.cancel.wait(REOPEN_BACKOFF_SECONDS*reopens):break
            except Exception as error:
                with self.lock:
                    if self.owner is owner:
                        report=self.failures.record(error)
                        if report is not None:print('OPENTE3_TUNER_FEED_FAILED '+json.dumps(dict(tuner=self.index,**report),sort_keys=True),flush=True)
                        self._detach_locked()
            finally:
                # This exact creating thread remains alive until its child
                # has been killed/waited and its own backend lease closed.
                self._close_stream(stream)
                owner.ready.set();owner.done.set()

    def _open_with_retry(self,owner):
        for attempt in range(OPEN_RETRY_ATTEMPTS+1):
            try:return self._open_stream(owner.identity,owner.source,ticket=owner)
            except Exception:
                if attempt>=OPEN_RETRY_ATTEMPTS or owner.cancel.is_set() or self.owner is not owner:raise
                if owner.cancel.wait(OPEN_RETRY_BACKOFF*(attempt+1)):raise
        raise RuntimeError('unreachable')

    def pump(self,stream,owner=None,*,recover=False):
        failure=None;retired=None
        try:
            while True:
                with self.lock:
                    if self.stream is not stream:return
                # LiveStream owns the bounded opening/read deadline and kills
                # only its own ffmpeg. Raw stdout.read bypasses that guard.
                chunk=stream.read()
                with self.lock:
                    if self.stream is not stream:return
                    if not chunk:
                        failure=TimeoutError() if getattr(stream,'read_timed_out',False) else EOFError()
                        break
                # A six-second initial input burst can exceed8MiB at HD
                # bitrates. Let healthy consumers drain rather than dropping
                # them or increasing their cap. One laggard never blocks a
                # client that still has room.
                for offset in range(0,len(chunk),CHUNK):
                    if not self._wait_for_space(stream):return
                    with self.lock:
                        if self.stream is not stream:return
                        self.broadcast(chunk[offset:offset+CHUNK])
        except Exception as error:failure=error
        finally:
            with self.lock:
                if self.stream is stream:
                    if failure is not None:
                        report=self.failures.record(failure)
                        if report is not None:
                            print('OPENTE3_TUNER_FEED_FAILED '+json.dumps(dict(tuner=self.index,**report),sort_keys=True),flush=True)
                    if (recover and owner is not None and self.owner is owner and not owner.cancel.is_set() and
                        isinstance(failure,(EOFError,TimeoutError,OSError)) and not getattr(stream,'terminal_eof',False)):
                        self.stream=None;owner.stream=None
                    else:retired=self._detach_locked()
            if owner is None:self._retire(retired)
        return failure

    def _wait_for_space(self,stream):
        deadline=time.monotonic()+CLIENT_STALL_SECONDS;counted=False
        while True:
            with self.lock:
                if self.stream is not stream:return False
                if not self.clients or any(not getattr(output,'full',lambda:False)() for output in self.clients):return True
                if not counted:self.backpressure_waits+=1;counted=True
                self.client_space.clear()
            remaining=deadline-time.monotonic()
            if remaining<=0:return True # Existing overflow policy retires stuck clients.
            self.client_space.wait(min(.05,remaining))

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
        if self.epoch is not None:self.epoch.continuity.emitted(chunk)
        self.video_history.feed(chunk)
        for output in list(self.clients):
            try:output.put_nowait(chunk)
            except queue.Full:
                self.client_overflows+=1
                self.end_output(output,discard=True)
                self.clients.discard(output);self.connections.pop(output,None)
                if not self.clients:self.idle=time.monotonic()
                print(f'OPENTE3_TUNER_CLIENT_OVERFLOW tuner={self.index}',flush=True)

    def _detach_locked(self,retune=False):
        self.client_space.set()
        self.video_history.reset()
        stream,self.stream=self.stream,None
        owner,self.owner=self.owner,None
        if owner is not None:
            owner.cancel.set();owner.ready.set()
            if not owner.started:owner.done.set()
        if retune:
            self.retunes+=1;print(f'OPENTE3_TUNER_RETUNE tuner={self.index}',flush=True)
        for output in list(self.clients):
            self.end_output(output,discard=True)
        self.clients.clear();self.connections.clear();self.idle=None
        return owner,stream

    @staticmethod
    def _close_stream(stream):
        if stream:
            try:stream.close()
            except Exception:pass

    def _retire(self,retired,wait=False):
        if retired is None:return
        owner,stream=retired
        if owner is None:self._close_stream(stream);return
        stream=owner.stream or stream
        if stream is not None:
            try:stream._kill()
            except Exception:pass
        if wait:owner.done.wait(35)

    def stop(self,retune=False):
        with self.lock:retired=self._detach_locked(retune=retune)
        self._retire(retired,wait=True)

    def shutdown(self):
        self.stop();self.owner_shutdown.set();self.owner_wake.set()
        if self.owner_worker is not None:self.owner_worker.join(timeout=2)

    def reap(self):
        identity=tuned(self.index)
        retired=None
        with self.lock:
            active=self.owner.identity if self.owner else self.identity if self.stream else None
            if active and identity and identity!=active:
                retired=self._detach_locked(retune=True)
            if (self.stream is not None or self.owner is not None) and not self.clients and self.idle and time.monotonic()-self.idle>IDLE:
                retired=self._detach_locked()
        self._retire(retired)

    def snapshot(self):
        with self.lock:
            return dict(tuner=self.index,clients=len(self.clients),stream_active=self.stream is not None,
                        client_overflows=self.client_overflows,retunes=self.retunes,bytes_received=self.bytes_received,
                        source_reopens=self.source_reopens,backpressure_waits=self.backpressure_waits,
                        clock=self.clock.snapshot(),failures=self.failures.snapshot(),progress=dict(getattr(self.stream,'progress',{})),
                        continuity=dict(applied=self.epoch.continuity.applied,suppressed_bytes=self.epoch.continuity.suppressed,
                                        eligible=bool(self.epoch.continuity.enabled and self.epoch.continuity.ledger is not None)) if self.epoch else None,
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
    from linux_host import runtime_account
    try:preroll=Server(data()/NAME,[t.video_history for t in tuners],runtime_account().pw_uid)
    except (OSError,ValueError):
        preroll=None
        print('OPENTE3_NATIVE_PREROLL_UNAVAILABLE',flush=True)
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
