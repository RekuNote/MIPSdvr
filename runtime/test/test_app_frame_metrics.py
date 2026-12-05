"""Actual receiver callbacks distinguish bounded replacements from report rates."""
import collections,json,queue,struct,sys,tempfile,threading,types,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from youtube_app import FRAME,Surface
from video_timing import FrameCadence

class Stream:
    def __init__(self,parts,after=None):self.parts=list(parts);self.closed=False;self.after=after
    def recv(self,size):
        part=self.parts.pop(0) if self.parts else b''
        if self.after:self.after(part)
        if len(part)>size:raise AssertionError('Fixture violates recv size')
        return part
    def close(self):self.closed=True

class Metrics(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.surface=Surface.__new__(Surface);s=self.surface
        s.folder=Path(self.temp.name);s.frame_lock=threading.Lock();s.frames=queue.Queue(maxsize=1)
        s.received=s.consumed=s.replaced=0;s.arrivals=collections.deque(maxlen=360);s.generation=7;s.magic=b'OTYT'
        s.pixels=s.size=None;s.launch=s.folder/'launch';s.process=None;s.stopping=s.last_active=False
        s.control=types.SimpleNamespace(recv=lambda length:(_ for _ in ()).throw(BlockingIOError()))
    def parts(self,values):
        result=[]
        for value in values:result.extend((FRAME.pack(b'OTYT',1280,720,1280*720*4),bytes([value])*(1280*720*4)))
        return result
    def test_actual_replacements_are_counted_and_latest_frame_is_consumed(self):
        s=self.surface;stream=Stream(self.parts([1,2,3]));s._read(stream,7)
        self.assertTrue(stream.closed)
        stats=s.stats();self.assertEqual((stats['received_frames'],stats['receiver_replaced_frames'],stats['queued_frames']),(3,2,1))
        self.assertTrue(s.update());self.assertEqual(s.pixels[0],3)
        stats=s.stats();self.assertEqual(stats['received_frames'],stats['consumed_frames']+stats['receiver_replaced_frames']+stats['queued_frames'])
        self.assertFalse(s.update());self.assertEqual(s.consumed,1)
    def test_generation_change_during_full_frame_read_never_counts_stale_frame(self):
        s=self.surface
        def changed(part):
            if len(part)>16:s.generation+=1
        stream=Stream(self.parts([1]),changed);s._read(stream,7)
        self.assertTrue(stream.closed);self.assertEqual(s.received,0);self.assertTrue(s.frames.empty())
    def test_invalid_header_never_enters_receiver_counts_or_queue(self):
        s=self.surface;s._read(Stream([FRAME.pack(b'OTYT',1,1,4)]),7)
        self.assertEqual(s.received,0);self.assertTrue(s.frames.empty())
    def test_sender_video_snapshot_keeps_its_separate_clock(self):
        s=self.surface;(s.folder/'video-metrics.json').write_text(json.dumps({'metric_monotonic':123,'transported_frames':4}))
        stats=s.stats();self.assertEqual(stats['video']['metric_monotonic'],123)
        self.assertGreater(stats['receiver_metric_monotonic'],0);self.assertEqual(stats['received_frames'],0)
    def test_common_native_source_cadences_are_inferred_without_frame_conversion(self):
        for numerator,denominator in FrameCadence.COMMON:
            with self.subTest(rate=(numerator,denominator)):
                fit=FrameCadence();result=None
                for frame in range(121):result=fit.observe(round(frame*denominator/numerator,3),(0,1))
                self.assertEqual(result,(numerator,denominator))

if __name__=='__main__':unittest.main(verbosity=2)
