"""Native tuner DVR is on by default, but never during first-run setup (Release53)."""
from pathlib import Path
import os,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from native_tuners import enable_default,active


class NativeTunersDefaultTest(unittest.TestCase):
    def test_enabled_once_by_default(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(enable_default(d));self.assertFalse(enable_default(d))
            with patch.dict(os.environ,{'OPENTE3_FIRST_RUN_NATIVE':'0'}):self.assertTrue(active(d))

    def test_opt_out_is_respected(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/'native-tuners-disabled').touch()
            self.assertFalse(enable_default(d));self.assertFalse(active(d))

    def test_inactive_during_first_run(self):
        with tempfile.TemporaryDirectory() as d:
            enable_default(d)
            with patch.dict(os.environ,{'OPENTE3_FIRST_RUN_NATIVE':'1'}):self.assertFalse(active(d))


class StorageCapTest(unittest.TestCase):
    def test_cap_fits_the_disk(self):
        from collections import namedtuple
        from native_tuners import storage_cap_gib
        Usage=namedtuple('Usage','total used free')
        with tempfile.TemporaryDirectory() as d:
            with patch('shutil.disk_usage',lambda p:Usage(0,0,20<<30)):self.assertEqual(storage_cap_gib(Path(d),True),16)
            with patch('shutil.disk_usage',lambda p:Usage(0,0,500<<30)):self.assertEqual(storage_cap_gib(Path(d),True),64)
            self.assertEqual(storage_cap_gib(Path(d),False),1)


if __name__=='__main__':unittest.main()
