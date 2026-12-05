"""Exercise host-reader delivery on owned Linux trees, never an installation."""
import importlib.util
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import runtime_dependencies as dependencies
import usb_updates as updates


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


deployment=load('adapter_delivery_deployment',ROOT/'packaging/debian/deploy.py')
bundle=load('adapter_delivery_bundle',ROOT/'packaging/debian/build_bundle.py')
READER='opente3-bluray-reader'
ELF=b'\x7fELF\x02\x01\x01'+bytes(9)+b'\x03\x00\x3e\x00'+bytes(44)
POSIX_ROOT=sys.platform=='linux' and hasattr(os,'geteuid') and os.geteuid()==0


@unittest.skipUnless(POSIX_ROOT,'Real Linux root chown/mode/fsync fixture')
class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='opentivo-adapter-delivery-')
        self.root=Path(self.temp.name)
        self.data=self.root/'data';self.data.mkdir()
        self.package=self.root/'private-package';self.package.mkdir(mode=0o700)
        self.media=self.root/'media'
        for name in ('adapters','toolchain','storage'):(self.media/name).mkdir(parents=True)
        for name in ('libopente3-linux-user.so','libopente3-linux-nexus.so','libopente3-linux-clock.so','pod-socket','tvbus-switcher',READER):
            source=self.media/'adapters'/name;source.write_bytes(ELF if name==READER else name.encode());source.chmod(0o644)
        (self.media/'firmware-manifest.json').write_text('{}')
        self.reader=self.data/'adapters'/READER
        self.pins=patch.multiple(updates,DATA=self.data,WORK=self.package)
        self.pins.start()
        self.reader_pin=patch.object(dependencies,'HOST_READER',self.reader);self.reader_pin.start()

    def tearDown(self):
        self.reader_pin.stop();self.pins.stop();self.temp.cleanup()

    @staticmethod
    def metadata(path):
        info=path.stat()
        return (stat.S_IMODE(info.st_mode),info.st_uid,info.st_gid)

    def staged(self,name='adapters/'+READER,index=0):
        target=self.data/name
        return updates.stage_replacement(self.media/name,target,name,self.package,index),target

    def test_new_reader_stage_replace_and_rollback_restore_absence(self):
        (pending,record),target=self.staged()
        self.assertEqual(self.metadata(pending)[0],0o755)
        self.assertIsNone(record['backup'])
        updates.replace_private(pending,target)
        self.assertEqual(target.read_bytes(),ELF)
        self.assertEqual(self.metadata(target)[0],0o755)
        updates.restore_files({'files':[record]},self.package)
        self.assertFalse(target.exists())

    def test_existing_reader_pending0755_backup0640_and_real_rollback_owner(self):
        self.reader.parent.mkdir();self.reader.write_bytes(b'old-reader')
        self.reader.chmod(0o640);os.chown(self.reader,1000,1000)
        before=self.metadata(self.reader)
        (pending,record),target=self.staged()
        self.assertEqual(self.metadata(pending),(0o755,1000,1000))
        self.assertEqual(self.metadata(Path(record['backup'])),before)
        self.assertEqual(record['metadata']['mode'],0o640)
        updates.replace_private(pending,target)
        updates.restore_files({'files':[record]},self.package)
        self.assertEqual(target.read_bytes(),b'old-reader')
        self.assertEqual(self.metadata(target),before)

    def test_only_exact_reader_gets_executable_override(self):
        for index,name in enumerate(('adapters/another-reader','adapters/sub/'+READER,'adapters/libopente3-linux-user.so')):
            source=self.media/name;source.parent.mkdir(parents=True,exist_ok=True);source.write_bytes(b'ordinary-adapter')
            (pending,record),target=self.staged(name,index)
            self.assertEqual(self.metadata(pending)[0],0o644,name)
        target=self.data/'adapters/libopente3-linux-nexus.so';target.write_bytes(b'old-nexus');target.chmod(0o640)
        (pending,record),target=self.staged('adapters/libopente3-linux-nexus.so',10)
        self.assertEqual(self.metadata(pending)[0],0o640)

    def test_staging_rejects_reader_symlink_without_changing_linked_file(self):
        self.reader.parent.mkdir();outside=self.root/'untouched';outside.write_bytes(b'outside');outside.chmod(0o600)
        self.reader.symlink_to(outside)
        with self.assertRaises(updates.InvalidRelease):self.staged()
        self.assertEqual(outside.read_bytes(),b'outside');self.assertEqual(self.metadata(outside)[0],0o600)

    def test_private_bundle_copy_includes_reader_and_sets0755(self):
        output=self.root/'bundle-adapters'
        bundle.copy_adapters(self.media/'adapters',output)
        self.assertEqual({p.name for p in output.iterdir()},{p.name for p in (self.media/'adapters').iterdir()})
        self.assertEqual((output/READER).read_bytes(),ELF)
        self.assertEqual(self.metadata(output/READER)[0],0o755)
        self.assertEqual(self.metadata(output/'libopente3-linux-user.so')[0],0o644)

    def test_fresh_install_copy_makes_reader_executable_without_changing_library_modes(self):
        with patch.object(deployment,'DATA',self.data):deployment.copy_runtime_data(self.media)
        self.assertEqual(self.reader.read_bytes(),ELF);self.assertEqual(self.metadata(self.reader)[0],0o755)
        self.assertEqual(self.metadata(self.data/'adapters/libopente3-linux-user.so')[0],0o644)

    def test_existing_install_update_repairs_reader_and_preserves_existing_library_mode(self):
        self.reader.parent.mkdir();self.reader.write_bytes(b'old-reader');self.reader.chmod(0o640)
        for name in ('toolchain','storage'):(self.data/name).mkdir()
        other=self.data/'adapters/libopente3-linux-user.so';other.write_bytes(b'old-user');other.chmod(0o640)
        (self.data/'runtime.ext4').write_bytes(b'owned-fixture')
        app=self.root/'project';(app/'downloads').mkdir(parents=True)
        (app/'downloads/TCD746320-20.7.4d.RC15.vhd').write_bytes(b'owned-fixture')
        config=self.root/'settings.ini';config.write_text('owned-fixture')
        original_exists=Path.exists
        def exists(path):
            return True if path==Path('/etc/opente3/host.json') else original_exists(path)
        with patch.multiple(deployment,DATA=self.data,APP=app),patch.object(Path,'exists',exists):
            deployment.update(self.media,SimpleNamespace(pw_uid=1000,pw_gid=1000),config)
        self.assertEqual(self.reader.read_bytes(),ELF);self.assertEqual(self.metadata(self.reader),(0o755,1000,1000))
        self.assertEqual(self.metadata(other)[0],0o640)

    def test_legacy_updater0644_reader_is_repaired_by_explicit_root_prestart(self):
        self.reader.parent.mkdir();self.reader.write_bytes(ELF);self.reader.chmod(0o644);os.chown(self.reader,1000,1000)
        os.setxattr(self.reader,'user.delivery-fixture',b'preserve')
        before=self.metadata(self.reader);body=self.reader.read_bytes()
        self.assertTrue(dependencies.prepare_adapters())
        self.assertEqual(self.metadata(self.reader),(0o755,before[1],before[2]))
        self.assertEqual(self.reader.read_bytes(),body)
        self.assertEqual(os.getxattr(self.reader,'user.delivery-fixture'),b'preserve')
        self.assertTrue(dependencies.prepare_adapters())

    def test_prestart_absent_reader_is_optional_and_does_not_create_directories(self):
        self.assertFalse(dependencies.prepare_adapters())
        self.assertFalse(self.reader.parent.exists())

    def test_prestart_rejects_mips_and_malformed_reader_without_mode_changes(self):
        self.reader.parent.mkdir()
        for body in (b'not-elf',b'\x7fELF\x01\x02\x01'+bytes(9)+b'\x00\x03\x00\x08'+bytes(44)):
            self.reader.write_bytes(body);self.reader.chmod(0o640)
            with self.assertRaises(RuntimeError):dependencies.prepare_adapters()
            self.assertEqual(self.metadata(self.reader)[0],0o640)

    def test_prestart_rejects_file_and_ancestor_symlinks_without_chmod(self):
        outside=self.root/'outside';outside.mkdir();other=outside/READER;other.write_bytes(ELF);other.chmod(0o640)
        self.reader.parent.mkdir();self.reader.symlink_to(other)
        with self.assertRaises(OSError):dependencies.prepare_adapters()
        self.reader.unlink();self.reader.parent.rmdir();self.reader.parent.symlink_to(outside,target_is_directory=True)
        with self.assertRaises(OSError):dependencies.prepare_adapters()
        self.assertEqual(self.metadata(other)[0],0o640)

    def test_prestart_refuses_nonroot_and_nonregular_reader(self):
        with patch.object(dependencies.os,'geteuid',return_value=1000):
            with self.assertRaises(RuntimeError):dependencies.prepare_adapters()
        self.reader.parent.mkdir();os.mkfifo(self.reader,0o600)
        with self.assertRaises(RuntimeError):dependencies.prepare_adapters()

    def test_candidate_runtime_unit_runs_permission_step_before_readonly_dependencies(self):
        units=deployment.service_definitions(SimpleNamespace(pw_name='fixture'))
        unit=units['opente3-runtime.service']
        prepare='ExecStartPre=/usr/bin/python3 /opt/opente3/project/tools/runtime_dependencies.py prepare-adapters'
        check='ExecStartPre=/usr/bin/python3 /opt/opente3/project/tools/runtime_dependencies.py check'
        self.assertLess(unit.index(prepare),unit.index(check))
        self.assertLess(unit.index(check),unit.index('ExecStart=/usr/bin/python3 /opt/opente3/project/tools/debian_runtime.py'))
        self.assertNotIn('\nUser=',unit)


if __name__=='__main__':unittest.main(verbosity=2)
