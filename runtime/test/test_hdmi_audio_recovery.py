"""Recover a genuinely lost TV audio handshake without disturbing working audio."""
from pathlib import Path
import sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import display_policy as policy
TEXT='HDMI-1 connected primary 1920x1080+0+0\n\taudio: on\n\t\tsupported: off, auto, on\n'
class Recovery(unittest.TestCase):
    def setUp(self):policy._audio_link_attempts.clear()
    def test_working_audio_is_never_toggled(self):
        with patch.object(policy,'missing_audio_eld',return_value=False),patch.object(policy.subprocess,'run') as run:
            run.return_value.stdout=TEXT;policy.enable_hdmi_audio(recover_missing_eld=True)
            self.assertEqual(run.call_count,1)
    def test_lost_tv_handshake_is_refreshed_once(self):
        with patch.object(policy,'missing_audio_eld',return_value=True),patch.object(policy,'display_has_audio',return_value=True),patch.object(policy.subprocess,'run') as run:
            run.return_value.stdout=TEXT
            policy.enable_hdmi_audio(recover_missing_eld=True);policy.enable_hdmi_audio(recover_missing_eld=True)
            self.assertEqual([call.args[0][-1] for call in run.call_args_list[1:3]],['off','on'])
            self.assertEqual(run.call_count,4)
    def test_silent_display_not_forced(self):
        with patch.object(policy,'missing_audio_eld',return_value=True),patch.object(policy,'display_has_audio',return_value=False),patch.object(policy.subprocess,'run') as run:
            run.return_value.stdout=TEXT;policy.enable_hdmi_audio(recover_missing_eld=True)
            self.assertEqual(run.call_count,1)
    def test_real_edid_and_eld_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);card=root/'card0-HDMI-A-1';card.mkdir();(card/'status').write_text('connected\n')
            base=bytearray(128);base[:8]=b'\x00\xff\xff\xff\xff\xff\xff\x00';base[126]=1
            extension=bytearray(128);extension[:4]=bytes((2,3,4,0x40));extension[-1]=(-sum(extension))&255
            (card/'edid').write_bytes(base+extension)
            self.assertTrue(policy.display_has_audio('HDMI-1',root))
            extension[3]=0;extension[-1]=0;extension[-1]=(-sum(extension))&255;(card/'edid').write_bytes(base+extension)
            self.assertFalse(policy.display_has_audio('HDMI-1',root))
            sound=root/'card0';sound.mkdir();eld=sound/'eld#2.4';eld.write_text('eld_valid 0\n')
            self.assertTrue(policy.missing_audio_eld(root));eld.write_text('eld_valid 1\n')
            self.assertFalse(policy.missing_audio_eld(root))
if __name__=='__main__':unittest.main()
