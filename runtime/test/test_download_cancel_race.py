"""A transfer's progress save must not undo a cancel written by another process (Release54)."""
from pathlib import Path
import sys
import tempfile
import unittest
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from jellyfin_downloads import Downloads


class DownloadCancelRaceTest(unittest.TestCase):
    def test_progress_save_keeps_external_cancel(self):
        with tempfile.TemporaryDirectory() as folder:
            downloads=Downloads(root=folder);identity=uuid.uuid4().hex
            row={'id':identity,'state':'started','bytes':0}
            downloads.save(dict(row))
            downloads.cancel(identity)              # another process (the TV) cancels
            downloads.save({**row,'bytes':8<<20})   # stale in-memory progress save
            self.assertEqual(downloads.read(identity)['state'],'cancelled')

    def test_normal_progress_and_completion_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            downloads=Downloads(root=folder);identity=uuid.uuid4().hex
            downloads.save({'id':identity,'state':'started','bytes':0})
            downloads.save({'id':identity,'state':'started','bytes':8<<20})
            self.assertEqual(downloads.read(identity)['state'],'started')
            downloads.save({'id':identity,'state':'completed','bytes':9<<20})
            self.assertEqual(downloads.read(identity)['state'],'completed')


if __name__ == '__main__':
    unittest.main()
