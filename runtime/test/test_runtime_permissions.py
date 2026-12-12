"""Old updater directory modes cannot block a newly signed public helper."""
from pathlib import Path
import os,struct,sys,tempfile,unittest,subprocess
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import runtime_permissions


@unittest.skipUnless(os.name=='posix' and hasattr(os,'geteuid') and os.geteuid()==0,'Linux root descriptor permissions')
class RuntimePermissions(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.root.chmod(0o711);self.folder=self.root/'toolchain/mips';self.folder.mkdir(parents=True,mode=0o700)
        header=bytearray(52);header[:7]=b'\x7fELF\x01\x02\x01';struct.pack_into('>H',header,18,8)
        self.binary=self.folder/'mind-forward';self.binary.write_bytes(header);self.binary.chmod(0o755)
    def test_legacy_new_directory_is_traversable_without_changing_other_files(self):
        private=self.root/'private-account';private.write_text('fixture');private.chmod(0o600)
        self.assertTrue(runtime_permissions.prepare(self.root))
        self.assertEqual(self.folder.stat().st_mode&0o777,0o755)
        self.assertEqual(private.stat().st_mode&0o777,0o600)
        import pwd
        account=pwd.getpwnam('nobody')
        readable=subprocess.run(['/usr/bin/test','-r',str(self.binary)],user=account.pw_uid,group=account.pw_gid,extra_groups=[])
        self.assertEqual(readable.returncode,0)
        self.assertFalse(runtime_permissions.prepare(self.root))
    def test_foreign_or_non_executable_payload_cannot_relax_directory(self):
        self.binary.write_bytes(b'other content')
        with self.assertRaises(RuntimeError):runtime_permissions.prepare(self.root)
        self.assertEqual(self.folder.stat().st_mode&0o777,0o700)
    def test_symlink_directory_cannot_change_an_outside_directory(self):
        self.binary.unlink();self.folder.rmdir();outside=self.root/'outside';outside.mkdir(mode=0o700)
        self.folder.symlink_to(outside,target_is_directory=True)
        with self.assertRaises(OSError):runtime_permissions.prepare(self.root)
        self.assertEqual(outside.stat().st_mode&0o777,0o700)


if __name__=='__main__':unittest.main()
