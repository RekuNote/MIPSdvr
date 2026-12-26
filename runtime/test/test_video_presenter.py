"""Real threaded queue and production decoder scheduling, without media or device IO."""
import ast
from collections import deque
from fractions import Fraction
import json
from pathlib import Path
import queue
import sys
import threading
import time
from types import SimpleNamespace
import unittest

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
from video_presenter import VideoPresenter
from video_timing import FrameCadence


def frame(stamp=0., size=100):
    return SimpleNamespace(time=stamp, planes=[SimpleNamespace(buffer_size=size)])


class QueueTests(unittest.TestCase):
    def create(self, callback, **kwargs):
        item = VideoPresenter(callback, **kwargs)
        self.addCleanup(item.close)
        return item

    def test_preserves_order_and_retains_raw_planes_without_pixel_conversion(self):
        seen = []
        presenter = self.create(lambda value, fps, sar, **kw: seen.append((value, fps, sar)))
        frames = [frame(n / 24) for n in range(12)]
        generation = presenter.generation()
        for value in frames:
            self.assertTrue(presenter.submit(value, (24, 1), (1, 1), generation))
        presenter.finish()
        self.assertTrue(presenter.wait(1))
        self.assertEqual([row[0] for row in seen], frames)
        self.assertTrue(all(row[1:] == ((24, 1), (1, 1)) for row in seen))
        self.assertEqual(presenter.snapshot()['retained_bytes'], 0)

    def test_both_byte_and_frame_caps_include_inflight_frame(self):
        entered, release = threading.Event(), threading.Event()
        def present(*args, **kwargs):
            entered.set(); release.wait(1)
        self.addCleanup(release.set)
        presenter = self.create(present, max_frames=3, max_bytes=250)
        generation = presenter.generation()
        self.assertTrue(presenter.submit(frame(size=100), (24, 1), (1, 1), generation))
        self.assertTrue(entered.wait(.5))
        self.assertTrue(presenter.submit(frame(size=100), (24, 1), (1, 1), generation))
        result = []
        producer = threading.Thread(target=lambda: result.append(presenter.submit(frame(size=100), (24, 1), (1, 1), generation)))
        producer.start(); self.addCleanup(producer.join, 1)
        self.assertFalse(threading.Event().wait(.03))
        self.assertTrue(producer.is_alive())
        self.assertEqual(presenter.snapshot()['retained_frames'], 2)
        self.assertEqual(presenter.snapshot()['retained_bytes'], 200)
        presenter.reset()
        producer.join(.5)
        self.assertEqual(result, [False])
        self.assertEqual(presenter.snapshot()['retained_bytes'], 100)
        release.set(); presenter.finish()
        self.assertTrue(presenter.wait(.5))
        self.assertLessEqual(presenter.snapshot()['peak_bytes'], 250)

    def test_frame_count_cap_independent_of_byte_limit(self):
        entered, release = threading.Event(), threading.Event()
        def present(*args, **kwargs):entered.set(); release.wait(1)
        self.addCleanup(release.set)
        presenter = self.create(present, max_frames=1, max_bytes=100000)
        generation = presenter.generation()
        presenter.submit(frame(), (24, 1), (1, 1), generation)
        self.assertTrue(entered.wait(.5))
        producer = threading.Thread(target=presenter.submit, args=(frame(), (24, 1), (1, 1), generation))
        producer.start(); self.addCleanup(producer.join, 1)
        time.sleep(.02)
        self.assertTrue(producer.is_alive())
        started = time.monotonic()
        self.assertFalse(presenter.close(timeout=.02))
        self.assertLess(time.monotonic() - started, .15)
        producer.join(.5)
        self.assertFalse(producer.is_alive())
        release.set(); self.assertTrue(presenter.wait(.5))
        self.assertIsNone(presenter.error)

    def test_eof_waits_for_last_callback_and_rejects_later_submission(self):
        entered, release = threading.Event(), threading.Event()
        seen = []
        def present(value, *args, **kwargs):
            entered.set(); release.wait(1); seen.append(value.time)
        self.addCleanup(release.set)
        presenter = self.create(present)
        generation = presenter.generation()
        presenter.submit(frame(0), (24, 1), (1, 1), generation)
        presenter.submit(frame(1), (24, 1), (1, 1), generation)
        self.assertTrue(entered.wait(.5))
        presenter.finish()
        self.assertFalse(presenter.wait(.02))
        self.assertFalse(presenter.submit(frame(2), (24, 1), (1, 1), generation))
        release.set(); self.assertTrue(presenter.wait(.5))
        self.assertEqual(seen, [0, 1])

    def test_reset_discards_stale_pending_and_accepts_only_new_generation(self):
        entered, release = threading.Event(), threading.Event()
        seen = []
        def present(value, *args, generation):
            if value.time == 0:entered.set(); release.wait(1)
            if presenter.valid(generation):seen.append(value.time)
        self.addCleanup(release.set)
        presenter = self.create(present)
        old = presenter.generation()
        presenter.submit(frame(0), (24, 1), (1, 1), old)
        self.assertTrue(entered.wait(.5))
        presenter.submit(frame(1), (24, 1), (1, 1), old)
        presenter.reset()
        self.assertFalse(presenter.submit(frame(2), (24, 1), (1, 1), old))
        presenter.submit(frame(3), (24, 1), (1, 1), presenter.generation())
        release.set(); presenter.finish(); self.assertTrue(presenter.wait(.5))
        self.assertEqual(seen, [3])

    def test_invalid_or_oversized_storage_never_enters_queue(self):
        presenter = self.create(lambda *a, **kw: None, max_bytes=200)
        for size in (0, -1, 201):
            with self.subTest(size=size), self.assertRaises(ValueError):
                presenter.submit(frame(size=size), (24, 1), (1, 1), presenter.generation())
        self.assertEqual(presenter.snapshot()['retained_bytes'], 0)

    def test_worker_failure_releases_storage_and_wakes_blocked_producer(self):
        entered, release = threading.Event(), threading.Event()
        def present(*args, **kwargs):
            entered.set(); release.wait(1); raise ValueError('fixture')
        self.addCleanup(release.set)
        presenter = self.create(present, max_frames=1)
        generation = presenter.generation()
        presenter.submit(frame(), (24, 1), (1, 1), generation)
        self.assertTrue(entered.wait(.5))
        result = []
        producer = threading.Thread(target=lambda: result.append(presenter.submit(frame(), (24, 1), (1, 1), generation)))
        producer.start(); self.addCleanup(producer.join, 1)
        release.set(); producer.join(.5)
        self.assertEqual(result, [False])
        self.assertIsInstance(presenter.error, ValueError)
        self.assertEqual(presenter.snapshot()['retained_bytes'], 0)

    def test_four_native_inputs_have_fixed_independent_caps(self):
        presenters = [self.create(lambda *a, **kw: None) for _ in range(4)]
        self.assertEqual(sum(p.snapshot()['max_bytes'] for p in presenters), 256 * 1024 * 1024)
        self.assertEqual(sum(p.snapshot()['max_frames'] for p in presenters), 128)


class FakeVideo:
    def __init__(self, stamp):
        self.time = stamp
        self.planes = [SimpleNamespace(buffer_size=100)]


class FakeAudio:
    def __init__(self, stamp):self.time = stamp


def actual_pump(av):
    source = TOOLS / 'nexus_decoder.py'
    tree = ast.parse(source.read_text(encoding='utf-8'))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Pump')
    methods = {'decode', 'pace', 'present_video', 'picture_cadence', 'rate', 'advance_frame', 'stop_video', 'sound', 'close', 'trick'}
    cls.body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in methods]
    if len(cls.body) != len(methods):raise AssertionError('Missing production method')
    namespace = dict(time=time, NATIVE_DVR=False, FrameCadence=FrameCadence, av=av, queue=queue, json=json)
    exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), str(source), 'exec'), namespace)
    return namespace['Pump']()


class DecoderTests(unittest.TestCase):
    def create(self, frames, *, paused=False, trick=0):
        stream = SimpleNamespace(type='video', id=256, index=0,
                                 guessed_rate=Fraction(24), average_rate=None,
                                 sample_aspect_ratio=Fraction(1), codec_context=SimpleNamespace())
        audio = SimpleNamespace(type='audio', id=257, index=1)
        class Packet:
            pos = 0; size = 100
            def __init__(self, value):
                self.value = value
                self.stream = stream if isinstance(value, FakeVideo) else audio
                self.pts = int(value.time * 90000)
            def decode(self):return [self.value]
        class Container:
            streams = [stream, audio]
            def __enter__(self):return self
            def __exit__(self, *args):pass
            def demux(self):return (Packet(value) for value in frames)
        av = SimpleNamespace(open=lambda *a, **kw: Container(), VideoFrame=FakeVideo, AudioFrame=FakeAudio,
                             AudioResampler=lambda **kw: object(), error=SimpleNamespace(InvalidDataError=ValueError))
        pump = actual_pump(av)
        pump.condition = threading.Condition()
        for key, value in dict(stopped=False, video_enabled=True, video_pid=256, audio_pid=257,
                               video_codec=5, paused=paused, speed=1., clock_serial=0,
                               frame_steps=0, presented_frames=1 if paused else 0,
                               audio_discard_before=None, trick_mode=trick, trick_rate=1000,
                               origin_pts=None, origin_wall=None, frame_interval=1/24,decode_epoch=0).items():
            setattr(pump, key, value)
        pump.metrics = dict(video_frames=0, audio_frames=0, video_packets=0, audio_packets=0)
        pump.input = SimpleNamespace(ended=False, size=0, wait_snapshot=lambda: {},
                                     end=lambda: setattr(pump.input, 'ended', True))
        pump.token=7;pump.received=0;pump.next_audio_stamp=None;pump.stamp_audio_pid=None
        pump.audio_queue=queue.Queue(maxsize=32)
        pump.udp=SimpleNamespace(close=lambda: None)
        pump.publications = []
        pump.plane = SimpleNamespace(source_fps=None, visible=True, error=0,
                                     prepare=lambda value: value,
                                     begin=lambda owner: None, stop=lambda owner: None)
        def publish(owner, value, fps, sar):
            pump.publications.append((value.time, time.monotonic()));return True
        pump.plane.publish_prepared = publish
        pump.plane.lock=threading.RLock();pump.plane.closed_pumps=deque(maxlen=16)
        import tempfile
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        pump.plane.diagnostics = Path(directory.name) / 'plane.json'
        pump.autoplay = SimpleNamespace(presented=lambda *a, **kw: None, control=lambda *a, **kw: None)
        pump.video_presenter = VideoPresenter(pump.present_video)
        def cleanup():
            with pump.condition:pump.stopped=True;pump.condition.notify_all()
            pump.video_presenter.close()
        self.addCleanup(cleanup)
        return pump

    def test_mux_video_group_does_not_delay_audio_until_its_pts_is_stale(self):
        # A legal TS packet order: half a second of video PES, then matching
        # audio PES. The old synchronous present call waited for all 12 video
        # deadlines before reaching the audio, exceeding its 250 ms tolerance.
        pump = self.create([FakeVideo(n/24) for n in range(12)] + [FakeAudio(0)])
        observed = []
        def sound(value, *args):
            observed.append((time.monotonic(), pump.pace(value.time, audio=True)))
        pump.sound = sound
        start = time.monotonic();pump.decode(pump.input,pump.decode_epoch,pump.video_presenter)
        self.assertEqual(len(observed), 1)
        self.assertLess(observed[0][0]-start, .25)
        self.assertTrue(observed[0][1])
        self.assertNotIn('audio_clock_drops', pump.metrics)
        self.assertEqual([value[0] for value in pump.publications], [n/24 for n in range(12)])
        self.assertGreater(pump.publications[-1][1]-start, .4)
        self.assertTrue(pump.input.ended)
        self.assertEqual(pump.metrics['phase'], 'ended')
        self.assertEqual(pump.video_presenter.snapshot()['retained_bytes'], 0)

    def test_paused_decode_retains_audio_and_eof_until_video_resumes(self):
        pump = self.create([FakeVideo(0), FakeAudio(0), FakeVideo(1/24)], paused=True)
        audio_seen = threading.Event()
        pump.sound = lambda *args: audio_seen.set()
        worker = threading.Thread(target=pump.decode,args=(pump.input,pump.decode_epoch,pump.video_presenter))
        worker.start();self.addCleanup(worker.join, 1)
        self.assertTrue(audio_seen.wait(.5))
        self.assertFalse(pump.input.ended)
        self.assertEqual(pump.publications, [])
        pump.rate(1)
        worker.join(.5)
        self.assertFalse(worker.is_alive())
        self.assertEqual([row[0] for row in pump.publications], [0, 1/24])

    def test_pause_interrupts_existing_deadline_and_resume_reanchors(self):
        pump = self.create([])
        pump.presented_frames = 1
        pump.origin_pts=0;pump.origin_wall=time.monotonic()
        result=[]
        worker=threading.Thread(target=lambda: result.append(pump.pace(.2)))
        worker.start();self.addCleanup(worker.join, 1)
        time.sleep(.02);pump.rate(0)
        time.sleep(.23)
        self.assertTrue(worker.is_alive())
        self.assertEqual(result, [])
        pump.rate(1);worker.join(.25)
        self.assertEqual(result, [True])

    def test_live_audio_waits_for_first_picture_before_anchoring_clock(self):
        pump = self.create([])
        pump.live_identity = 'live:test'
        result = []
        worker = threading.Thread(target=lambda: result.append(pump.pace(9.99, audio=True)))
        worker.start();self.addCleanup(worker.join, 1)
        deadline=time.monotonic()+1
        while not pump.metrics.get('live_audio_start_waits') and time.monotonic()<deadline:time.sleep(.005)
        self.assertTrue(worker.is_alive())
        self.assertEqual(result, [])
        self.assertIsNone(pump.origin_pts)
        self.assertTrue(pump.present_video(FakeVideo(10.), (24,1), (1,1)))
        worker.join(.25)
        self.assertEqual(result, [True])
        self.assertEqual(pump.origin_pts,10.)
        self.assertGreaterEqual(pump.metrics['live_start_reserve_s'],.35)

    def test_native_live_audio_cannot_block_demux_before_first_picture(self):
        pump = self.create([])
        pump.native_live = True
        for n in range(pump.audio_queue.maxsize):
            pump.audio_queue.put_nowait((n/50, b'pcm', 257, 0))
        result = []
        worker = threading.Thread(target=lambda: result.append(pump.pace(0., audio=True)))
        worker.start()
        worker.join(.5)
        self.assertEqual(result, [False])
        self.assertIsNone(pump.origin_pts)
        self.assertEqual(pump.metrics['live_audio_preroll_drops'],1)

    def test_stopped_generation_cannot_publish_after_prepare_finishes(self):
        pump = self.create([])
        entered, release = threading.Event(), threading.Event()
        def prepare(value):entered.set();release.wait(.5);return value
        pump.plane.prepare=prepare
        self.addCleanup(release.set)
        generation=pump.video_presenter.generation()
        pump.video_presenter.submit(FakeVideo(0), (24,1), (1,1), generation)
        self.assertTrue(entered.wait(.5))
        pump.stop_video()
        # A subsequent START can re-enable the same pump; the old prepared
        # picture must still be rejected by its presentation generation.
        pump.video_enabled=True
        release.set();pump.video_presenter.finish()
        self.assertTrue(pump.video_presenter.wait(.5))
        self.assertEqual(pump.publications, [])

    def test_frame_advance_presents_exactly_one_queued_picture(self):
        pump = self.create([], paused=True)
        generation=pump.video_presenter.generation()
        for n in range(3):pump.video_presenter.submit(FakeVideo(n/24), (24,1), (1,1), generation)
        pump.advance_frame()
        deadline=time.monotonic()+.5
        while not pump.publications and time.monotonic()<deadline:time.sleep(.002)
        time.sleep(.03)
        self.assertEqual([row[0] for row in pump.publications], [0])
        self.assertEqual(pump.metrics['frame_advance_frames'], 1)
        self.assertTrue(pump.paused)

    def test_selected_picture_reverse_does_not_prefetch_trick_frames(self):
        pump=self.create([FakeVideo(10), FakeVideo(9), FakeVideo(8)], trick=2)
        pump.decode(pump.input,pump.decode_epoch,pump.video_presenter)
        self.assertEqual([row[0] for row in pump.publications], [10,9,8])
        self.assertEqual(pump.video_presenter.snapshot()['peak_frames'], 0)
        self.assertNotIn('clock_resyncs', pump.metrics)

    def test_close_wakes_full_decode_queue_and_paused_presentation_with_bounded_join(self):
        pump=self.create([FakeVideo(n/24) for n in range(100)], paused=True)
        pump.sound=lambda *args: None
        decoder=threading.Thread(target=pump.decode,args=(pump.input,pump.decode_epoch,pump.video_presenter))
        decoder.start();self.addCleanup(decoder.join, 1)
        deadline=time.monotonic()+.5
        while pump.video_presenter.snapshot()['retained_frames']<32 and time.monotonic()<deadline:time.sleep(.002)
        self.assertEqual(pump.video_presenter.snapshot()['retained_frames'], 32)
        started=time.monotonic();pump.close()
        self.assertLess(time.monotonic()-started, .3)
        decoder.join(.5)
        self.assertFalse(decoder.is_alive())
        self.assertFalse(pump.video_presenter.thread.is_alive())
        self.assertEqual(pump.video_presenter.snapshot()['retained_bytes'], 0)
        self.assertIsNone(pump.video_presenter.error)
        self.assertEqual(pump.plane.error, 0)
        self.assertTrue(pump.input.ended)

    def test_sound_keeps_exact_resampled_pcm_while_paused(self):
        pump=self.create([], paused=True)
        pcm=bytes(range(192))*10
        output=SimpleNamespace(time=2., samples=480, planes=[pcm])
        resampler=SimpleNamespace(resample=lambda value: [output])
        pump.sound(FakeAudio(2.), resampler, 257,pump.decode_epoch)
        self.assertEqual(pump.audio_queue.get_nowait(), (2., pcm, 257,pump.decode_epoch))
        self.assertAlmostEqual(pump.next_audio_stamp, 2.01)
        self.assertEqual(pump.metrics['audio_resampled_samples'], 480)

    def test_trick_mode_change_invalidates_old_queued_frame_even_at_same_rate(self):
        pump=self.create([], paused=False)
        entered,release=threading.Event(),threading.Event()
        def prepare(value):entered.set();release.wait(.5);return value
        pump.plane.prepare=prepare
        self.addCleanup(release.set)
        generation=pump.video_presenter.generation()
        pump.video_presenter.submit(FakeVideo(0), (24,1), (1,1), generation)
        self.assertTrue(entered.wait(.5))
        pump.trick([0,1000,2,0,256,0])
        release.set();pump.video_presenter.finish()
        self.assertTrue(pump.video_presenter.wait(.5))
        self.assertEqual(pump.publications, [])
        self.assertEqual(pump.trick_mode, 2)


if __name__ == '__main__':unittest.main(verbosity=2)
