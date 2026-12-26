"""Exact current-tuner packet identity and real H.264 mid-GOP recovery."""
import ast,io,os,threading
from collections import deque
from pathlib import Path
import shutil,socket,struct,subprocess,sys,tempfile,time
import unittest

TOOLS=Path(__file__).resolve().parents[1]/'tools';sys.path.insert(0,str(TOOLS))
from native_video_preroll import History,Server,fetch,prime_source,before_target,video_pts,NAME,VOD_NAME,WITNESS,PACKET,LIMIT,WRAP,PrerollAudioClock
from mpegts_psi import program_tables


def packet(payload,pid=256,pusi=False,counter=0):
    assert len(payload)<=184
    return bytes([0x47,(pid>>8)|(0x40 if pusi else 0),pid&255,0x10|counter])+payload+b'\xff'*(184-len(payload))

def fixture():
    data=packet(b'\0\0\1\xe0\0\0\x80\0\0\0\0\1\x67one\0\0\1\x68two\0\0\1\x65idr',pusi=True)
    data+=b''.join(packet(bytes([n])*184,counter=n%16) for n in range(1,25))
    return data


class PrerollIdentity(unittest.TestCase):
    def test_missing_audio_timestamps_follow_samples_only_after_a_real_anchor(self):
        from fractions import Fraction
        from types import SimpleNamespace
        clock=PrerollAudioClock()
        def frame(pts=None):
            return SimpleNamespace(pts=pts,sample_rate=44100,samples=1024,time_base=Fraction(1,90000))
        first=frame()
        self.assertFalse(clock.stamp(first,1))
        self.assertIsNone(first.pts)
        self.assertFalse(clock.stamp(frame(90000),1))
        for i in range(1,101):
            item=frame()
            self.assertTrue(clock.stamp(item,1))
            self.assertEqual(item.pts,90000+round(i*1024*90000/44100))
        self.assertFalse(clock.stamp(frame(42),1))
        item=frame()
        self.assertTrue(clock.stamp(item,1))
        self.assertEqual(item.pts,42+round(1024*90000/44100))
        self.assertFalse(clock.stamp(frame(),2))

    def test_stale_film_marker_cannot_select_vod_history_for_live_tv(self):
        import json
        from native_video_preroll import vod_path, VOD_NAME
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            run = root / 'linuxfs/sessions/session1/run'
            run.mkdir(parents=True)
            (root / 'jellyfin').mkdir()
            (root / 'viewer-session.json').write_text(json.dumps(dict(running=True, session_id='session1')))
            (root / 'jellyfin/current-media.json').write_text(json.dumps(dict(kind='vod', session='session1', id='film')))
            marker = run / 'opente3-vod-active'
            self.assertIsNone(vod_path(root))
            marker.write_text('other')
            self.assertIsNone(vod_path(root))
            marker.write_text('film')
            self.assertEqual(vod_path(root), root / VOD_NAME)
            marker.unlink()
            self.assertIsNone(vod_path(root))

    def test_vod_seek_keeps_only_the_current_opening(self):
        from jellyfin_media import MediaGateway
        gateway = MediaGateway.__new__(MediaGateway)
        gateway.vod_history = History()
        previous = gateway.capture_vod_start('previous')
        current = gateway.capture_vod_start('current')
        data = fixture()
        current(data[:777])
        previous(data)
        current(data[777:])
        witness = data[10*PACKET:18*PACKET]
        self.assertEqual(gateway.vod_history.lookup(witness, 256), data[:10*PACKET])
        current(b'\x47' * LIMIT)
        self.assertLessEqual(gateway.vod_history.end, LIMIT)

    def test_actual_native_input_probe_deadline_preserves_normal_read_and_fifo(self):
        tree=ast.parse((TOOLS/'nexus_decoder.py').read_text())
        node=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Input')
        namespace=dict(io=io,deque=deque,threading=threading,time=time)
        exec(compile(ast.Module(body=[node],type_ignores=[]),'nexus_decoder.py','exec'),namespace)
        source=namespace['Input']();start=time.monotonic()
        wrapped,target,outcome=prime_source(source,256,'unused',query=lambda *args:self.fail('No witness must not query'))
        self.assertEqual(outcome,'no-witness');self.assertIsNone(target)
        self.assertLess(time.monotonic()-start,.4)
        source.push(b'unchanged original transport')
        self.assertEqual(source.size,28)
        self.assertEqual(wrapped.read(),b'unchanged original transport')
        self.assertEqual(source.size,0)

    def test_unique_exact_video_packets_accept_and_retune_ambiguity_ttl_refuse(self):
        now=[10.];history=History(clock=lambda:now[0]);epoch=object();history.reset(epoch)
        data=fixture();history.feed(data[:777]);history.feed(data[777:])
        witness=data[10*PACKET:18*PACKET]
        self.assertEqual(history.lookup(witness,256),data[:10*PACKET])
        altered=bytearray(witness);altered[90]^=1
        self.assertIsNone(history.lookup(bytes(altered),256))
        history.feed(data);self.assertIsNone(history.lookup(witness,256))
        history.reset(object());self.assertIsNone(history.lookup(witness,256))
        history.feed(data);now[0]=17.;self.assertIsNone(history.lookup(witness,256))
        self.assertLessEqual(history.length,LIMIT)

    def test_vod_can_be_identified_on_its_first_keyframe_without_a_prefix(self):
        data=fixture()
        witness=data[:WITNESS]
        history=History()
        history.reset(object())
        history.feed(data)
        self.assertEqual(history.lookup(witness,256,identify=True),b'')
        history.feed(data)
        self.assertIsNone(history.lookup(witness,256,identify=True))

    def test_audio_interleave_does_not_authorize_or_change_video_witness(self):
        history=History();history.reset(object());data=fixture()
        mixed=b''.join(data[at:at+PACKET]+packet(b'audio',257) for at in range(0,len(data),PACKET))
        history.feed(mixed)
        self.assertEqual(history.lookup(data[10*PACKET:18*PACKET],256),data[:10*PACKET])
        self.assertIsNone(history.lookup(packet(b'audio',257)*8,256))

    def test_memory_corruption_and_pts_wrap_fail_closed(self):
        history=History(limit=188*30);history.reset(object())
        for _ in range(40):history.feed(fixture())
        self.assertLessEqual(history.length,188*30)
        history.feed(b'bad'+fixture());self.assertIsNone(history.epoch)
        from fractions import Fraction
        self.assertTrue(before_target(WRAP-900, Fraction(1,90000),100))
        self.assertFalse(before_target(200, Fraction(1,90000),100))
        self.assertTrue(before_target(None,Fraction(1,90000),100))


@unittest.skipUnless(sys.platform=='linux' and shutil.which('ffmpeg'),'real FFmpeg/PyAV fixture needs Linux media tools')
class ActualDecoder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import av
        cls.av=av;cls.folder=tempfile.TemporaryDirectory(prefix='native-preroll-')
        target=Path(cls.folder.name)/'source.ts'
        subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i','testsrc2=size=320x180:rate=50',
            '-f','lavfi','-i','sine=frequency=750:sample_rate=48000','-t','4','-c:v','libx264','-threads','1',
            '-preset','fast','-x264-params','keyint=250:min-keyint=250:scenecut=0:repeat-headers=1',
            '-c:a','aac','-mpegts_start_pid','256','-f','mpegts',str(target)],check=True,capture_output=True,timeout=30)
        cls.raw=target.read_bytes();packets=[cls.raw[at:at+188] for at in range(0,len(cls.raw),188)]
        video=[(i,p,video_pts(p,256)) for i,p in enumerate(packets) if ((p[1]&31)<<8|p[2])==256]
        first=next(stamp for _,_,stamp in video if stamp is not None)
        cls.cut,_,cls.floor=next((i,p,stamp) for i,p,stamp in video if stamp is not None and stamp>=first+180000)
        cls.native=program_tables(256,257,0x0f)+b''.join(p for p in packets[cls.cut:] if ((p[1]&31)<<8|p[2]) in (256,257))
        cls.history=History();cls.history.reset(object());cls.history.feed(cls.raw)
    @classmethod
    def tearDownClass(cls):cls.folder.cleanup()
    def decode(self,source,target=None):
        pictures=[];suppressed=0;invalid=0;audio=[]
        clock=PrerollAudioClock()
        with self.av.open(source,format='mpegts',mode='r',buffer_size=32768,
                          options={'probesize':str(getattr(source,'probe_size',32768)),'analyzeduration':'500000'}) as container:
            for packet in container.demux():
                try:frames=packet.decode()
                except self.av.error.InvalidDataError:invalid+=1;continue
                for frame in frames:
                    if isinstance(frame,self.av.AudioFrame):clock.stamp(frame,packet.stream.index)
                    if before_target(frame.pts,frame.time_base,target):suppressed+=1;continue
                    if isinstance(frame,self.av.VideoFrame):
                        import hashlib
                        pictures.append((round(frame.pts*frame.time_base*90000),hashlib.sha256(frame.to_ndarray().tobytes()).hexdigest()))
                    else:audio.append(round(frame.pts*frame.time_base*90000))
        return pictures,suppressed,invalid,audio
    def test_actual_mid_gop_black_reproduces_and_exact_source_priming_recovers_original_pixels(self):
        baseline,_,invalid,_=self.decode(io.BytesIO(self.native))
        self.assertEqual(baseline,[]);self.assertGreater(invalid,0)
        def query(path,witness,pid,target):
            self.assertEqual(target,self.floor)
            return self.history.lookup(witness,pid)
        source,target,outcome=prime_source(io.BytesIO(self.native),256,'unused',query=query)
        self.assertEqual(outcome,'primed');self.assertEqual(target,self.floor)
        recovered,suppressed,invalid,audio=self.decode(source,target)
        original,_,_,_=self.decode(io.BytesIO(self.raw))
        expected=[row for row in original if row[0]>=target]
        self.assertEqual(recovered,expected);self.assertGreater(len(recovered),50)
        self.assertGreater(suppressed,50);self.assertEqual(invalid,0)
        self.assertEqual([row[0] for row in recovered],sorted(set(row[0] for row in recovered)))
        self.assertTrue(all(stamp>=target for stamp in audio))
    def test_video_only_first_read_does_not_hide_later_audio(self):
        # Give the decoder exactly its video witness before the next PAT/PMT.
        class ShortReads(io.BytesIO):
            def read(self, size=-1):
                return super().read(WITNESS if size<0 else min(size,WITNESS))
        tail = self.raw[self.cut*PACKET:]
        packets = [tail[i:i+PACKET] for i in range(0,len(tail),PACKET)]
        witness, rest = [], []
        for p in packets:
            if len(witness)<8 and ((p[1]&31)<<8|p[2])==256:witness.append(p)
            else:rest.append(p)
        sample = b''.join(witness+rest)
        source,target,outcome=prime_source(ShortReads(sample),256,'unused',
            query=lambda path,w,pid,pts:self.history.lookup(w,pid))
        self.assertEqual(outcome,'primed')
        self.assertLessEqual(source.probe_size,LIMIT+256*1024)
        pictures,_,_,audio=self.decode(source,target)
        self.assertGreater(len(pictures),50)
        self.assertGreater(len(audio),80)
        self.assertEqual(audio,sorted(set(audio)))
        self.assertGreaterEqual(audio[0],target)

    def test_authenticated_service_returns_exact_video_only_prefix_and_refuses_unknown_source(self):
        path=Path(self.folder.name)/NAME;server=Server(path,[self.history],os.getuid())
        try:
            source,target,outcome=prime_source(io.BytesIO(self.native),256,path)
            self.assertEqual(outcome,'primed')
            self.assertEqual(self.decode(source,target)[0],self.decode(io.BytesIO(self.raw),target)[0])
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            bad=bytearray(self.native)
            for at in range(376,len(bad),188):bad[at+100]^=1
            source,target,outcome=prime_source(io.BytesIO(bad),256,path)
            self.assertEqual(outcome,'unavailable');self.assertIsNone(target)
            self.assertEqual(source.read(),bytes(bad[:32768]))
        finally:server.close()
        server=Server(path,[self.history,self.history],os.getuid())
        try:
            source,target,outcome=prime_source(io.BytesIO(self.native),256,path)
            self.assertEqual(outcome,'unavailable');self.assertIsNone(target)
        finally:server.close()

    def test_vod_socket_distinguishes_a_matching_opening_without_a_prefix(self):
        path=Path(self.folder.name)/VOD_NAME
        server=Server(path,[self.history],os.getuid())
        try:
            source,target,outcome=prime_source(io.BytesIO(self.raw),256,path,identify=True)
            self.assertEqual(outcome,'matched')
            self.assertIsNone(target)
            self.assertTrue(source.read())
        finally:server.close()

    @unittest.skipUnless(hasattr(os,'geteuid') and os.geteuid()==0,'different-UID socket fixture needs root')
    def test_even_root_is_rejected_when_it_is_not_the_configured_runtime_peer(self):
        path=Path(self.folder.name)/NAME;server=Server(path,[self.history],1)
        try:
            source,target,outcome=prime_source(io.BytesIO(self.native),256,path)
            self.assertEqual(outcome,'unavailable');self.assertIsNone(target)
        finally:server.close()


if __name__=='__main__':unittest.main(verbosity=2)
