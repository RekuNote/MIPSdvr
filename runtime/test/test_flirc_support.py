import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from flirc_support import RULE,install_rule


class FlircSupportTests(unittest.TestCase):
    def test_rule_covers_both_receiver_generations_and_bootloader_modes(self):
        for product in ('0000','0001','0002','0004','0005','0006'):
            self.assertIn('20a0',RULE.lower());self.assertIn(product,RULE)

    def test_rule_is_written_atomically_and_udev_reload_is_best_effort(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'99-flirc.rules'
            with patch('flirc_support.subprocess.run') as run:
                self.assertEqual(install_rule(path),path)
                self.assertEqual(path.read_text(),RULE)
                self.assertEqual(run.call_count,2)
                self.assertIn('--reload-rules',run.call_args_list[0].args[0])
                self.assertIn('--subsystem-match=usb',run.call_args_list[1].args[0])
