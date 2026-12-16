"""Both supported compiler routes retain the installed native app hooks."""
from pathlib import Path
import re,sys,unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from build_guest_shim import LINUX_USER_SOURCES

class LinuxUserAdapterBuild(unittest.TestCase):
    def test_zig_and_gcc_include_the_complete_installed_adapter(self):
        gcc=(ROOT/'tools/build_linux_user_adapter.sh').read_text()
        expected=re.findall(r'\bnative/([a-z_]+\.c)\b',gcc)
        self.assertEqual(set(LINUX_USER_SOURCES),set(expected))
        self.assertEqual(len(LINUX_USER_SOURCES),len(set(LINUX_USER_SOURCES)))
        for source in LINUX_USER_SOURCES:self.assertTrue((ROOT/'native'/source).is_file(),source)
        self.assertIn('youtube_app.c',LINUX_USER_SOURCES)
        self.assertIn('appact_mrv.c',LINUX_USER_SOURCES)

if __name__=='__main__':unittest.main()
