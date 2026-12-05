"""Actual cadence and presentation methods with a virtual clock/owned pixels.

No AV decoder, media file, live device, frame capture or wall-clock sleep.
"""
import ast
from collections import deque
from fractions import Fraction
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

TOOLS=Path(__file__).resolve().parents[1]/'tools';sys.path.insert(0,str(TOOLS))
from video_timing import FrameCadence,PreparedPicture


class Clock:
    now=0.
    def monotonic(self):return self.now


def actual_methods(name,methods,clock):
    tree=ast.parse((TOOLS/'nexus_decoder.py').read_text(encoding='utf-8'))
    parent=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==name)
    nodes=[n for n in parent.body if isinstance(n,ast.FunctionDef) and n.name in methods]
    if len(nodes)!=len(methods):raise AssertionError('Missing production method')
    cls=ast.ClassDef(name=name,bases=[],keywords=[],body=nodes,decorator_list=[])
    namespace={'time':clock,'PreparedPicture':PreparedPicture,'PLANE_OFFSET':128}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[cls],type_ignores=[])),str(TOOLS/'nexus_decoder.py'),'exec'),namespace)
    return namespace[name]


class Condition:
    def __init__(self,clock):self.clock=clock
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def wait(self,seconds):self.clock.now+=max(seconds,.000000001)


class CadenceTests(unittest.TestCase):
    def test_quantized_ntsc_and_integer_rates_are_recovered_across_timestamp_phases(self):
        rates=[(24000,1001),(24,1),(25,1),(30000,1001),(30,1),(50,1),(60000,1001),(60,1)]
        for rate in rates:
            for phase in (0.,.0001,.0004,.0008):
                for quantize in (lambda value:int(value*1000)/1000,lambda value:round(value*1000)/1000):
                    cadence=FrameCadence();fallback=(1000,33)
                    for n in range(260):result=cadence.observe(100000+quantize(n*rate[1]/rate[0]+phase),fallback)
                    with self.subTest(rate=rate,phase=phase):self.assertEqual(result,rate)
                    self.assertLessEqual(len(cadence.deltas),120)

    def test_quantized_mean_does_not_report_the_biased_33ms_median(self):
        cadence=FrameCadence()
        for n in range(160):result=cadence.observe(int(n*1001/30)/1000,(1000,33))
        self.assertEqual(result,(30000,1001));self.assertNotEqual(result,(1000,33))

    def test_missing_stamp_skips_gap_and_discontinuity_resets_learning(self):
        cadence=FrameCadence()
        for n in range(70):cadence.observe(n/25,(25,1))
        count=len(cadence.deltas);self.assertEqual(cadence.observe(None,(25,1)),(25,1))
        self.assertEqual(cadence.observe(72/25,(25,1)),(25,1));self.assertEqual(len(cadence.deltas),count)
        self.assertEqual(cadence.observe(-1,(25,1)),(25,1));self.assertEqual(len(cadence.deltas),0)

    def test_unstable_or_nonfinite_pts_does_not_invent_a_stable_rate(self):
        cadence=FrameCadence();at=0.;fallback=(27,1)
        for n in range(160):at+=.02 if n%2 else .04;result=cadence.observe(at,fallback)
        self.assertEqual(result,fallback)
        self.assertEqual(cadence.observe(float('nan'),fallback),fallback);self.assertEqual(len(cadence.deltas),0)

    def test_stable_unlisted_cadence_remains_its_own_rate(self):
        cadence=FrameCadence()
        for n in range(150):result=cadence.observe(n/37.5,(25,1))
        self.assertEqual(result,(75,2))


class PresentationTests(unittest.TestCase):
    def setUp(self):
        self.clock=Clock();self.clock.now=0.
        self.Pump=actual_methods('Pump',{'pace','present_video','picture_cadence'},self.clock)
        self.Plane=actual_methods('Plane',{'prepare','publish_prepared'},self.clock)
        self.plane=self.Plane();self.plane.lock=threading.RLock();self.plane.frames=1;self.plane.sequence=0
        self.plane.attached_mask=1;self.plane.presentation_samples=deque(maxlen=600);self.plane.pts=0;self.plane.source_fps=None
        self.commits=[];clock=self.clock;commits=self.commits
        class Memory:
            def __setitem__(self,key,value):clock.now+=.0002;commits.append(clock.now)
        self.plane.memory=Memory();self.plane.write_header=lambda:None
        self.plane.begin=lambda pump:setattr(self.plane,'owner',pump)
        self.pump=self.Pump();self.pump.plane=self.plane;self.plane.owner=self.pump
        for key,value in dict(video_enabled=True,stopped=False,presented_frames=1,paused=False,frame_steps=0,
            audio_discard_before=None,speed=1.,trick_mode=0,trick_rate=1000,frame_interval=1001/30000,
            origin_pts=0.,origin_wall=0.).items():setattr(self.pump,key,value)
        self.pump.condition=Condition(self.clock);self.pump.metrics={};self.witness=[]
        self.pump.autoplay=SimpleNamespace(presented=lambda stamp,**flags:self.witness.append((stamp,flags,self.clock.now)))
        self.stub=patch.dict(sys.modules,{'uhd':SimpleNamespace(video_limit=lambda:(1920,1080))});self.stub.start()
    def tearDown(self):self.stub.stop()
    def frame(self,stamp,cost=.01,on_prepare=None):
        clock=self.clock
        class Pixels:
            line_size=12
            def __bytes__(self):return b'abcdefghPAD!ijklmnopPAD!'
        class Frame:
            width=2;height=2;time_base=Fraction(1,90000)
            pts=int(stamp*90000) if stamp is not None else None
            time=stamp
            def reformat(self,**kwargs):
                clock.now+=cost
                if on_prepare:on_prepare()
                return SimpleNamespace(planes=[Pixels()])
        return Frame()

    def test_expensive_conversion_occurs_before_deadline_not_added_to_it(self):
        for n,cost in enumerate((.003,.017,.006,.014,.004),1):
            due=n*1001/30000
            self.assertTrue(self.pump.present_video(self.frame(due,cost),(30000,1001),(1,1)))
            self.assertAlmostEqual(self.commits[-1],due+.0002,places=8)
            self.assertEqual(self.witness[-1][2],self.commits[-1])
        self.assertEqual(self.pump.metrics['presented_by_trick_mode'],{'0':5})

    def test_real_prepare_removes_row_padding_and_preserves_picture_pts_without_publication(self):
        picture=self.plane.prepare(self.frame(.3))
        self.assertEqual(picture.pixels,b'abcdefghijklmnop');self.assertEqual(picture.pts90k,27000)
        self.assertEqual((picture.width,picture.height),(2,2));self.assertEqual(self.commits,[])

    def test_stop_during_preparation_and_rejected_ownership_never_count_or_witness(self):
        self.assertFalse(self.pump.present_video(self.frame(.03,on_prepare=lambda:setattr(self.pump,'stopped',True)),(30,1),(1,1)))
        self.assertEqual(self.commits,[]);self.assertEqual(self.witness,[])
        self.pump.stopped=False;self.plane.owner=object()
        self.assertFalse(self.pump.present_video(self.frame(.06),(30,1),(1,1)))
        self.assertEqual(self.pump.presented_frames,1);self.assertEqual(self.commits,[]);self.assertEqual(self.witness,[])

    def test_paused_frame_advance_publishes_once_and_witness_keeps_pause_fact(self):
        self.pump.paused=True;self.pump.frame_steps=1
        self.assertTrue(self.pump.present_video(self.frame(.03),(30,1),(1,1)))
        self.assertEqual(self.pump.frame_steps,0);self.assertEqual(self.pump.metrics['frame_advance_frames'],1)
        self.assertTrue(self.witness[0][1]['paused'])

    def test_selected_picture_reverse_retains_source_interval_and_repeat_pacing(self):
        self.pump.trick_mode=2;self.pump.trick_rate=300;self.pump.origin_wall=None
        cadence=FrameCadence();self.plane.source_fps=(30000,1001)
        rate=self.pump.picture_cadence(20,(25,1),cadence)
        self.assertEqual(rate,(30000,1001));self.assertEqual(len(cadence.deltas),0)
        self.assertTrue(self.pump.present_video(self.frame(20),(30000,1001),(1,1)))
        first=self.commits[-1]
        self.assertTrue(self.pump.present_video(self.frame(19),(30000,1001),(1,1)))
        self.assertAlmostEqual(self.commits[-1]-first,3*1001/30000,places=8)
        self.assertNotIn('clock_resyncs',self.pump.metrics)

    def test_audio_late_drop_does_not_reanchor_shared_video_clock(self):
        self.clock.now=1.;before=(self.pump.origin_pts,self.pump.origin_wall)
        self.assertFalse(self.pump.pace(.1,audio=True));self.assertEqual(before,(self.pump.origin_pts,self.pump.origin_wall))
        self.assertEqual(self.pump.metrics['audio_clock_drops'],1)


if __name__=='__main__':unittest.main(verbosity=2)
