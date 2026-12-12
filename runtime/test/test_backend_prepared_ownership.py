import tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from linux_backend import own_prepared_tree

class OwnershipTests(unittest.TestCase):
    account=SimpleNamespace(pw_uid=123,pw_gid=456)

    def test_vanished_cache_file_does_not_prevent_remaining_files_being_owned(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);vanished=root/'cache.tmp';vanished.write_text('atomic')
            persistent=root/'settings.json';persistent.write_text('{}');seen=[]
            def chown(path,uid,gid,**options):
                self.assertEqual((uid,gid,options),(123,456,{'follow_symlinks':False}))
                if path==vanished:vanished.unlink();raise FileNotFoundError()
                seen.append(path)
            with patch('linux_backend.os.chown',side_effect=chown):own_prepared_tree(root,self.account)
            self.assertEqual(set(seen),{root,persistent})

    def test_missing_persistent_root_remains_fatal(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch('linux_backend.os.chown',side_effect=FileNotFoundError):
                with self.assertRaises(FileNotFoundError):own_prepared_tree(Path(folder),self.account)

    def test_permission_failure_is_not_silenced(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch('linux_backend.os.chown',side_effect=PermissionError):
                with self.assertRaises(PermissionError):own_prepared_tree(Path(folder),self.account)

if __name__=='__main__':unittest.main()
