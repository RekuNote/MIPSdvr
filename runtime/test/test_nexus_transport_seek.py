"""Production transport reset methods, with deterministic decoded test pictures."""
import ast
from collections import deque
from fractions import Fraction
import io,json,queue,socket,sys,tempfile,threading,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

TOOLS=Path(__file__).resolve().parents[1]/'tools';sys.path.insert(0,str(TOOLS))
from video_presenter import VideoPresenter
from video_timing import FrameCadence

class Frame:
    planes=[SimpleNamespace(buffer_size=100)]
    def __init__(self,stamp):self.time=stamp

class Fixture(unittest.TestCase):
    def setUp(self):
        tree=ast.parse((TOOLS/'nexus_decoder.py').read_text())
        nodes=[n for n in tree.body if isinstance(n,ast.ClassDef) and n.name in ('Input','TransportStats','Pump')]
        self.opened=[]
        stream=SimpleNamespace(type='video',id=256,index=0,guessed_rate=Fraction(24),average_rate=None,
            sample_aspect_ratio=Fraction(1),codec_context=SimpleNamespace())
        class Packet:
            pos=0;size=5
            def __init__(self,stamp):self.stream=stream;self.pts=stamp*90000;self.stamp=stamp
            def decode(self):return [Frame(self.stamp)]
        opened=self.opened
        class Container:
            streams=[stream]
            def __init__(self,source):self.source=source;opened.append(source)
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def demux(self):
                while True:
                    data=self.source.read(5)
                    if not data:return
                    yield Packet(int(data))
        av=SimpleNamespace(open=lambda source,**kw:Container(source),VideoFrame=Frame,AudioFrame=type('Audio',(),{}),
            AudioResampler=lambda **kw:None,error=SimpleNamespace(InvalidDataError=ValueError))
        ns=dict(io=io,json=json,queue=queue,socket=socket,threading=threading,time=time,deque=deque,
            NATIVE_DVR=False,av=av,VideoPresenter=VideoPresenter,FrameCadence=FrameCadence)
        exec(compile(ast.fix_missing_locations(ast.Module(body=nodes,type_ignores=[])),str(TOOLS/'nexus_decoder.py'),'exec'),ns)
        self.ns=ns;self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)
        self.published=[]
        def publish(owner,frame,*args):self.published.append(frame.time);return True
        plane=SimpleNamespace(diagnostics=Path(self.directory.name)/'plane.json',source_fps=None,audio_port=0,
            error=0,visible=True,audio_pts=0,owner=None,lock=threading.RLock(),closed_pumps=deque(maxlen=16),
            prepare=lambda f:f,begin=lambda p:setattr(plane,'owner',p),publish_prepared=publish,stop=lambda p:None)
        self.pump=ns['Pump'](7,plane);self.addCleanup(self.pump.close)
        witness=SimpleNamespace(presented=lambda *a,**kw:None,control=lambda *a,**kw:None)
        self.stub=patch.dict(sys.modules,{'vod_autoplay':SimpleNamespace(DecoderWitness=lambda *a:witness)})
        self.stub.start();self.addCleanup(self.stub.stop)
    def wait(self,predicate):
        until=time.monotonic()+1
        while not predicate() and time.monotonic()<until:time.sleep(.002)
        self.assertTrue(predicate())
    def test_paused_seek_opens_fresh_demux_and_prerolls_new_position(self):
        p=self.pump;p.rate(0);p.start(256,5);old=p.input
        old.push(b'00120');self.wait(lambda:self.published==[120])
        old.push(b'00121');self.wait(lambda:p.video_presenter.snapshot()['retained_frames']>0)
        p.transport_stop();p.transport_start();fresh=p.input
        self.assertIsNot(old,fresh);self.assertTrue(old.ended);self.assertEqual(old.size,0)
        fresh.push(b'00030');self.wait(lambda:self.published==[120,30])
        self.assertTrue(p.paused);self.assertFalse(fresh.ended)
        self.assertEqual(self.opened,[old,fresh]);self.assertEqual(p.plane.error,0)
        fresh.push(b'00031');time.sleep(.03);self.assertEqual(self.published,[120,30])
        p.rate(1);self.wait(lambda:self.published==[120,30,31])
    def test_resume_witness_binds_to_fresh_epoch_and_only_visible_picture(self):
        import vod_resume
        import uuid
        p=self.pump;data=p.plane.diagnostics.parent
        identity=uuid.UUID(int=1).hex;owner=uuid.UUID(int=101).hex
        client=SimpleNamespace(url='http://fixture.invalid:8096',user_id='fixture-user')
        item=dict(Id=identity,Type='Movie',RunTimeTicks=6000000000)
        folder=data/'linuxfs/sessions/fixture/run';folder.mkdir(parents=True)
        (data/'jellyfin').mkdir()
        (data/'viewer-session.json').write_text(json.dumps(dict(running=True,session_id='fixture')))
        (folder/'opente3-vod-active').write_text(identity)
        def accept(owner,start_ms=0):
            (data/'jellyfin/current-media.json').write_text(json.dumps(dict(session='fixture',kind='vod',id=identity,owner=owner)))
            self.assertIsNotNone(vod_resume.begin(data,identity,owner,client,600000,start_ms))
        def saved():return vod_resume.position(data,item,client)
        accept(owner);p.rate(0);p.start(256,5)
        p.input.push(b'00120');self.wait(lambda:saved()==118600)
        old=p.resume_witness;old_epoch=p.decode_epoch
        p.plane.visible=False
        p.transport_stop();self.assertTrue(old.closed)
        accept(uuid.UUID(int=102).hex,30000);p.transport_start()
        self.assertIsNot(p.resume_witness,old)
        self.assertFalse(old.presented(501.4))
        self.assertFalse(p.present_video(Frame(500),(24,1),(1,1),decode_epoch=old_epoch))
        p.input.push(b'00031');self.wait(lambda:self.published==[120,31])
        self.assertEqual(saved(),118600)
        # A new visible presentation at the current epoch can advance or rewind.
        p.plane.visible=True;p.rate(1);p.input.push(b'00032')
        self.wait(lambda:saved()==30600)

    def test_rewritten_trick_picture_clock_is_not_a_resume_position(self):
        p=self.pump;p.rate(0);p.start(256,5)
        witness=SimpleNamespace(presented=lambda *a,**kw:samples.append(a[0]),
            control=lambda *a:None,close=lambda:None,flush=lambda:None)
        samples=[];p.resume_witness=witness
        # Exercise the production publication method rather than asserting
        # a helper which never sees the actual Nexus trick-mode clock.
        p.pace=lambda *a,**kw:True
        self.assertTrue(p.present_video(Frame(120),(24,1),(1,1)))
        p.trick_mode=2
        self.assertTrue(p.present_video(Frame(300),(24,1),(1,1)))
        self.assertEqual(samples,[120])
        p.trick_mode=0
        self.assertTrue(p.present_video(Frame(40),(24,1),(1,1)))
        self.assertEqual(samples,[120,40])
        self.assertEqual(self.published,[120,300,40])

    def test_resume_survives_same_http_track_reopen_and_late_seek_owner(self):
        import vod_resume
        import uuid
        p=self.pump;data=p.plane.diagnostics.parent
        identity=uuid.UUID(int=1).hex;first_owner=uuid.UUID(int=101).hex
        client=SimpleNamespace(url='http://fixture.invalid:8096',user_id='fixture-user')
        item=dict(Id=identity,Type='Movie',RunTimeTicks=6000000000)
        folder=data/'linuxfs/sessions/fixture/run';folder.mkdir(parents=True)
        (data/'jellyfin').mkdir()
        (data/'viewer-session.json').write_text(json.dumps(dict(running=True,session_id='fixture')))
        (folder/'opente3-vod-active').write_text(identity)
        def accept(owner,start=0):
            (data/'jellyfin/current-media.json').write_text(json.dumps(dict(session='fixture',kind='vod',id=identity,owner=owner)))
            return vod_resume.begin(data,identity,owner,client,600000,start)
        accept(first_owner);p.start(256,5);p.pace=lambda *a,**kw:True
        self.assertTrue(p.present_video(Frame(101.4),(24,1),(1,1)))
        original=p.resume_witness;proof=dict(original.proof)
        self.assertEqual(accept(first_owner,120000),proof)  # Host track loop keeps its HTTP lease owner.
        self.assertTrue(p.present_video(Frame(121.4),(24,1),(1,1)))
        original.flush();self.assertEqual(vod_resume.position(data,item,client),120000)
        old_epoch=p.decode_epoch;p.transport_stop();p.transport_start()
        self.assertTrue(original.closed);self.assertIsNot(p.resume_witness,original)
        # Native PUMP_START can precede the new Range HTTP request's mark/begin.
        self.assertIsNotNone(accept(uuid.UUID(int=102).hex,30000))
        self.assertFalse(p.present_video(Frame(500),(24,1),(1,1),decode_epoch=old_epoch))
        self.assertTrue(p.present_video(Frame(31.4),(24,1),(1,1),decode_epoch=p.decode_epoch))
        p.resume_witness.flush()
        self.assertEqual(vod_resume.position(data,item,client),30000)
        self.assertFalse(original.presented(501.4))
        # Two further native seeks can arrive before the first new picture.
        p.transport_stop();p.transport_start();accept(uuid.UUID(int=103).hex,20000)
        p.transport_stop();p.transport_start();accept(uuid.UUID(int=104).hex,10000)
        self.assertTrue(p.present_video(Frame(11.4),(24,1),(1,1),decode_epoch=p.decode_epoch))
        p.resume_witness.flush();self.assertEqual(vod_resume.position(data,item,client),10000)
        # A request accepted between STOP and START is this epoch's captured
        # owner even when a further accepted seek arrives before its picture.
        p.transport_stop();accept(uuid.UUID(int=105).hex,40000);p.transport_start()
        accept(uuid.UUID(int=106).hex,20000)
        self.assertTrue(p.present_video(Frame(21.4),(24,1),(1,1),decode_epoch=p.decode_epoch))
        p.resume_witness.flush();self.assertEqual(vod_resume.position(data,item,client),20000)

    def test_stop_unblocks_full_paused_data_and_keeps_new_fifo_clean(self):
        p=self.pump;p.input=self.ns['Input'](capacity=4);old=p.input;old.push(b'full')
        blocked=threading.Event();done=[]
        def writer():
            blocked.set()
            try:old.push(b'late');done.append('accepted')
            except EOFError:done.append('discarded')
        worker=threading.Thread(target=writer);worker.start();self.assertTrue(blocked.wait(.2))
        p.transport_stop();worker.join(.5);self.assertEqual(done,['discarded'])
        p.transport_start();self.assertFalse(p.input.ended);self.assertEqual(p.input.size,0)
    def test_flush_invalidates_paused_audio_and_queued_pcm(self):
        p=self.pump;p.rate(0);p.presented_frames=1;old_epoch=p.decode_epoch;result=[]
        worker=threading.Thread(target=lambda:result.append(p.pace(120,audio=True,decode_epoch=old_epoch)))
        worker.start();time.sleep(.02);p.transport_stop();worker.join(.5)
        self.assertEqual(result,[False]);p.transport_start()
        self.assertFalse(p.pace(120,audio=True,decode_epoch=old_epoch))
        resampler=SimpleNamespace(resample=lambda frame:[SimpleNamespace(time=120,samples=2,planes=[b'12345678'])])
        p.sound(None,resampler,257,old_epoch);self.assertTrue(p.audio_queue.empty())
    def test_data_reconnect_keeps_paused_decoder_until_real_seek(self):
        p = self.pump
        p.generation = 42
        p.rate(0)
        p.start(256, 5)
        source = p.input
        source.push(b'00120')
        self.wait(lambda: self.published == [120])
        source.push(b'00121')
        self.wait(lambda: p.video_presenter.snapshot()['retained_frames'] > 0)
        self.assertTrue(p.wait_for_reconnect())
        self.assertFalse(p.reconnect(43, object()))
        self.assertTrue(p.reconnect(42, object()))
        self.assertTrue(p.paused)
        self.assertIs(p.input, source)
        p.rate(1)
        self.wait(lambda: self.published == [120, 121])
        self.assertEqual(self.opened, [source])
        p.transport_stop()
        p.transport_start()
        self.assertTrue(source.ended)
        self.assertIsNot(p.input, source)

    def test_reconnect_expires_and_rejects_legacy_generation(self):
        p = self.pump
        p.generation = 0
        p.start(256, 5)
        self.assertFalse(p.wait_for_reconnect())
        self.assertFalse(p.reconnect(0, object()))
        p.generation = 42
        self.assertTrue(p.wait_for_reconnect())
        p.reconnect_deadline = time.monotonic() - 1
        self.assertFalse(p.reconnect(42, object()))

    def test_late_local_picture_resumes_without_live_delay(self):
        p = self.pump
        now = [10.]
        p.input.last_starvation = now[0]
        p.origin_pts, p.origin_wall = 0., 9.
        with patch.dict(self.ns, {'time': SimpleNamespace(monotonic=lambda: now[0])}), \
                patch.object(p.condition, 'wait', side_effect=lambda delay: now.__setitem__(0, now[0]+delay)):
            self.assertTrue(p.pace(0.))
            self.assertEqual(now[0], 10.)
            p.native_live = True
            p.origin_wall = 9.
            self.assertTrue(p.pace(0.))
            self.assertAlmostEqual(now[0], 11.)
            self.assertEqual(p.metrics['live_cushion_s'], 1.)
            p.origin_wall = 10.
            self.assertTrue(p.pace(0.))
            self.assertAlmostEqual(now[0], 11.)

    def test_selected_rewind_does_not_burst_expired_deadlines_after_stall(self):
        p=self.pump;p.trick([0,(-300)&0xffffffff,2,0,256,0]);p.frame_interval=.04
        now=[10.0]
        def wait(delay):now[0]+=max(delay,.000001)
        with patch.dict(self.ns,{'time':SimpleNamespace(monotonic=lambda:now[0])}),patch.object(p.condition,'wait',side_effect=wait):
            self.assertTrue(p.pace(120));self.assertAlmostEqual(now[0],10.0)
            self.assertTrue(p.pace(117));self.assertAlmostEqual(now[0],10.12,places=5)
            now[0]=11.0 # a demux stall longer than several repeat periods
            self.assertTrue(p.pace(114));self.assertAlmostEqual(now[0],11.0)
            self.assertEqual(p.metrics['trick_clock_resyncs'],1)
            self.assertTrue(p.pace(111));self.assertAlmostEqual(now[0],11.12,places=5)
            self.assertTrue(p.pace(108));self.assertAlmostEqual(now[0],11.24,places=5)
            self.assertEqual(p.origin_pts,108)
        self.assertEqual(p.trick_speed,-.3);self.assertEqual(p.trick_rate,300)

    def test_signed_reverse_rate_keeps_direction_and_bounded_repeat(self):
        p=self.pump;p.trick([0,(-300)&0xffffffff,2,0,256,0])
        self.assertEqual(p.trick_speed,-.3);self.assertEqual(p.trick_rate,300);self.assertEqual(p.speed,.3)
        self.assertFalse(p.paused);p.rate(0);self.assertTrue(p.paused)
    def test_real_handoff_stop_defers_without_dropping_source(self):
        p=self.pump;old=p.input;old.push(b'00010');p.transport_stop(defer=True)
        self.assertFalse(old.ended);self.assertEqual(old.size,5)
        # Successful original OPEN/adopt clears this marker; START preserves it.
        p.transport_stop_deferred=False;p.transport_start();self.assertIs(p.input,old)
    def test_same_pump_start_after_deferred_stop_is_an_actual_seek(self):
        p=self.pump;old=p.input;old.push(b'00010');p.transport_stop(defer=True);p.transport_start()
        self.assertTrue(old.ended);self.assertEqual(old.size,0);self.assertIsNot(p.input,old)
    def test_initial_redundant_start_preserves_data_and_pause(self):
        p=self.pump;p.rate(0);old=p.input;old.push(b'00010');p.transport_start()
        self.assertIs(p.input,old);self.assertEqual(old.size,5);self.assertTrue(p.paused)
    def test_video_configuration_while_transport_stopped_waits_for_restart(self):
        p=self.pump;p.transport_stop();p.start(256,5);self.assertFalse(p.started)
        p.transport_start();p.input.push(b'00042');self.wait(lambda:self.published==[42])
        self.assertEqual(len(self.opened),1)

if __name__=='__main__':unittest.main()
