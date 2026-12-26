"""The startup guide import is bounded on a fresh database (Release53)."""
from pathlib import Path
import sys,unittest
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import importlib.util
spec=importlib.util.spec_from_file_location('linux_backend_under_test',Path(__file__).resolve().parents[1]/'tools/linux_backend.py')
lb=importlib.util.module_from_spec(spec)
try:spec.loader.exec_module(lb)
except ImportError as error:raise unittest.SkipTest(str(error))
startup_epg_channels=lb.startup_epg_channels


class StartupEpgChannelsTest(unittest.TestCase):
    def test_warm_boot_reuses_valid_visible_guide_and_repairs_gaps(self):
        existing={(n,0) for n in range(1,8)}
        entries=self.entries(8)
        before=repr(entries)
        selected=startup_epg_channels(entries,existing,coverage={1:5000,2:1100,3:0},
                                      visible={1,2,3,8},now=1000)
        self.assertEqual(selected,[2,3,8])
        self.assertEqual(repr(entries),before)
        self.assertEqual(startup_epg_channels(entries,existing,True,coverage={1:999999},
                                             visible={8},now=1000),list(range(1,9)))

    def entries(self,count):return [{'number':[n,0]} for n in range(1,count+1)]

    def test_fresh_database_is_capped(self):
        self.assertEqual(startup_epg_channels(self.entries(1000),set()),list(range(1,lb.STARTUP_NEW_CHANNELS+1)))

    def test_known_channels_are_always_imported(self):
        existing={(n,0) for n in range(1,1001)}
        self.assertEqual(len(startup_epg_channels(self.entries(1000),existing)),1000)

    def test_mixed_keeps_known_plus_bounded_new(self):
        existing={(n,0) for n in range(1,301)}
        self.assertEqual(len(startup_epg_channels(self.entries(1000),existing)),300+lb.STARTUP_NEW_CHANNELS)


class FreshDatabaseTest(unittest.TestCase):
    def test_fresh_tivo_database_caps_even_known_channels(self):
        entries=[{'number':[n,0]} for n in range(1,1001)]
        existing={(n,0) for n in range(1,1001)}
        self.assertEqual(len(startup_epg_channels(entries,existing,True)),lb.STARTUP_NEW_CHANNELS)


if __name__=='__main__':unittest.main()
