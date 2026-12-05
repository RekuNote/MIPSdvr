"""Battery shares native modal dimming; no firmware assets or UI are needed."""
import json,os,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import central_status as status_module
from PIL import Image,ImageFont

class BatteryDimming(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.folder=self.root/'system-info';self.folder.mkdir()
        self.marker=self.folder/'central-visible'
        (self.folder/'battery.json').write_text(json.dumps({'available':True,'show':True,'percentage':100}))
        self.status=status_module.CentralStatus(self.root)
        self.status.font=lambda size:ImageFont.load_default()
        self.status.meter=Image.new('RGBA',(130,14),(210,180,150,255))
        self.read=patch.object(status_module,'read',return_value={});self.read.start()
        self.addCleanup(self.read.stop);self.addCleanup(self.temp.cleanup)
    def marker_value(self,value):
        previous=self.marker.stat().st_mtime_ns if self.marker.exists() else time.time_ns()
        self.marker.write_text(value);os.utime(self.marker,ns=(previous+1000000,previous+1000000))
    def pixels(self,value):
        self.marker_value(value);self.assertTrue(self.status.update((1280,720)))
        return Image.frombytes('RGBA',(1280,720),self.status.pixels,'raw','BGRA')
    def test_legacy_marker_stays_at_normal_brightness(self):
        self.marker_value('1 0\n1\n')
        self.assertEqual(self.status.state((1280,720)),(100,None,False,255))
    def test_native_modal_dims_text_and_complete_meter_without_changing_edge_alpha(self):
        normal=self.pixels('1 0\n1\n255\n')
        dimmed=self.pixels('1 0\n1\n068\n')
        self.assertEqual(normal.getchannel('A').tobytes(),dimmed.getchannel('A').tobytes())
        for channel in range(3):
            expected=normal.getchannel(channel).point([(v*68+127)//255 for v in range(256)])
            self.assertEqual(expected.tobytes(),dimmed.getchannel(channel).tobytes())
        self.assertEqual(dimmed.getpixel((991,247)),(56,48,40,255))
    def test_marker_change_bypasses_status_poll_throttle_and_restores_brightness(self):
        before=self.pixels('1 0\n1\n255\n').tobytes()
        self.pixels('1 0\n1\n068\n')
        self.assertEqual(self.pixels('1 0\n1\n255\n').tobytes(),before)
    def test_bad_new_field_cannot_black_out_battery(self):
        for value in ('broken','-1','256'):
            with self.subTest(value=value):
                self.marker_value('1 0\n1\n'+value+'\n')
                self.assertEqual(self.status.state((1280,720))[-1],255)
    def test_visibility_and_guide_rules_still_apply(self):
        self.marker_value('0 0\n0\n068\n');self.assertIsNone(self.status.state((1280,720)))
        (self.folder/'native-scene').write_text('1\nfixture\n0\n')
        self.assertEqual(self.status.state((1280,720)),(100,None,True,255))
        self.assertIsNone(self.status.state((720,480)))

if __name__=='__main__':unittest.main(verbosity=2)
