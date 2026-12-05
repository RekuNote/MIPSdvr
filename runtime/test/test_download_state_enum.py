"""Download offers report only Trio DownloadState values (Release53)."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
with patch.dict(sys.modules,{'jellyfin_artwork':SimpleNamespace(shared_artwork=None)}):
    from jellyfin_ondemand import DOWNLOAD_STATES

# tcdui schema: 0 scheduled, 1 inProgress, 2 complete, 3 deleted, 4 cancelled, 5 contentDeleted, 6 reset.
TRIO={'scheduled','inProgress','complete','deleted','cancelled','contentDeleted','reset'}


class DownloadStateEnumTest(unittest.TestCase):
    def test_every_internal_state_maps_into_the_firmware_enum(self):
        self.assertLessEqual(set(DOWNLOAD_STATES.values()),TRIO)
        for state in ('queued','started','completed','failed','cancelled'):self.assertIn(state,DOWNLOAD_STATES)

    def test_active_and_finished_downloads(self):
        self.assertEqual(DOWNLOAD_STATES['started'],'inProgress')
        self.assertEqual(DOWNLOAD_STATES['completed'],'complete')


if __name__ == '__main__':
    unittest.main()
