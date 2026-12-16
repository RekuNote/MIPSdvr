"""Public artifact audit refuses owner state even with valid SHA inventories."""
import hashlib,importlib.util,io,json,sys,tarfile,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'packaging/debian'))
import release_audit

class ReleasePrivacy(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.factory=patch.object(release_audit,'validate_factory_seed',return_value={'factory_only':True});self.factory.start();self.addCleanup(self.factory.stop)
    def payload(self,name='project/tools/example.py',body=b'print("application code")\n'):
        with tarfile.open(self.root/'application.tar.gz','w:gz') as archive:
            info=tarfile.TarInfo(name);info.size=len(body);archive.addfile(info,io.BytesIO(body))
        self.inventory()
    def inventory(self):
        rows=[hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name for p in sorted(self.root.iterdir()) if p.name!='SHA256SUMS']
        (self.root/'SHA256SUMS').write_text('\n'.join(rows)+'\n')
    def test_clean_code_and_empty_factory_settings_pass(self):
        self.payload('project/packaging/debian/settings.ini',b'[jellyfin]\nurl=\ntoken=\nusername=\n[startup]\nautoboot=true\n')
        self.assertTrue(release_audit.audit(self.root)['passed'])
    def test_generated_databases_channels_and_app_accounts_are_rejected(self):
        for name in ('project/research/usermode/jellyfin/connection-stats.sqlite3','project/channels/list.m3u',
                     'project/android/registry.json','project/.ssh/authorized_keys','project/.git/config'):
            with self.subTest(name=name):
                self.payload(name,b'private state')
                with self.assertRaises(ValueError):release_audit.audit(self.root)
    def test_private_key_is_rejected_even_when_filename_looks_like_source(self):
        self.payload('project/resources/public.pem',b'-----BEGIN PRIVATE KEY-----\n'+b'A'*64+b'\n-----END PRIVATE KEY-----\n')
        with self.assertRaises(ValueError):release_audit.audit(self.root)
    def test_saved_server_or_token_in_default_configuration_is_rejected(self):
        for field in ('url','password','api_key','ssid'):
            with self.subTest(field=field):
                self.payload('project/packaging/debian/settings.ini',('[settings]\n'+field+'=private-fixture-value\n').encode())
                with self.assertRaises(ValueError):release_audit.audit(self.root)
    def test_unlisted_extra_files_and_mutated_files_are_rejected(self):
        self.payload();(self.root/'extra').write_text('unlisted')
        with self.assertRaises(ValueError):release_audit.audit(self.root)
        (self.root/'extra').unlink();(self.root/'application.tar.gz').write_bytes(b'corrupted')
        with self.assertRaises(ValueError):release_audit.audit(self.root)
    def test_symlink_cannot_substitute_release_input(self):
        self.payload();outside=self.root/'outside';outside.write_bytes(b'not an archive')
        try:(self.root/'link').symlink_to(outside)
        except OSError:self.skipTest('symlink support unavailable')
        self.inventory()
        with self.assertRaises(ValueError):release_audit.audit(self.root)

if __name__=='__main__':unittest.main()
