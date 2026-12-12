import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import volume_control as volume
from tivo_remote import RemoteControl

class Pulse:
    def __init__(self,levels=(32768,16384),muted=False):self.levels=levels;self.muted=muted;self.calls=[]
    def snapshot(self):
        return [{'name':'hdmi','mute':self.muted,'volume':{str(i):{'value':v} for i,v in enumerate(self.levels)}}],[],'hdmi'
    def command(self,*args):self.calls.append(args)

class VolumeTests(unittest.TestCase):
    def test_volume_preserves_balance_and_uses_native_feedback(self):
        p=Pulse();sounds=[];volume.adjust('VOLUMEUP',p,sounds.append)
        self.assertEqual(p.calls,[('set-sink-volume','hdmi','36045','18022')])
        self.assertEqual(sounds,['updown_2.pcm'])
    def test_limits_are_zero_and_one_hundred_percent(self):
        p=Pulse((65000,65000));volume.adjust('VOLUMEUP',p,lambda _:None)
        self.assertEqual(p.calls[0][2:],('65536','65536'))
        p=Pulse((1000,1000));volume.adjust('VOLUMEDOWN',p,lambda _:None)
        self.assertEqual(p.calls[0][2:],('0','0'))
    def test_silent_output_can_be_raised(self):
        p=Pulse((0,0),True);volume.adjust('VOLUP',p,lambda _:None)
        self.assertEqual(p.calls,[('set-sink-volume','hdmi','3277','3277'),('set-sink-mute','hdmi','0')])
    def test_mute_feedback_precedes_mute_and_unmute_precedes_feedback(self):
        p=Pulse();order=[]
        p.command=lambda *a:order.append(a)
        volume.adjust('MUTE',p,lambda s:order.append(s))
        self.assertEqual(order,['deselect_2.pcm',('set-sink-mute','hdmi','1')])
        p.muted=True;order.clear();volume.adjust('MUTE',p,lambda s:order.append(s))
        self.assertEqual(order,[('set-sink-mute','hdmi','0'),'select_2.pcm'])
    def test_volume_does_not_reach_original_firmware_or_youtube(self):
        r=RemoteControl(31340)
        with patch('volume_control.press',return_value=True) as press:
            r.press('VOLUMEUP');press.assert_called_once_with('VOLUMEUP')
        self.assertIsNone(r.connection)

if __name__=='__main__':unittest.main()
