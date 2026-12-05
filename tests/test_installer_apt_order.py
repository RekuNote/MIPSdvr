"""Drive installer backends to their package boundary using owned fixtures only."""
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


def locate(environment, candidates, fallback):
    if os.environ.get(environment):
        return Path(os.environ[environment])
    for ancestor in Path(__file__).resolve().parents:
        for relative in candidates:
            candidate = ancestor / relative
            if candidate.is_file():
                return candidate
    return Path(fallback)


CANONICAL = ('/mnt/d/' if sys.platform == 'linux' else 'D:/') + 'OpenTE3-Translation/media-creation-tool'
INSTALLER = locate('MIPSDVR_INSTALLER_SOURCE',
                   ('media-creation-tool/installer/live/install_system.py', 'installer/live/install_system.py'),
                   CANONICAL + '/installer/live/install_system.py')
HELPER = locate('MIPSDVR_APT_HELPER',
                ('runtime/tools/ensure_debian_sources.py', 'tools/ensure_debian_sources.py'),
                CANONICAL + '/runtime-source/project/tools/ensure_debian_sources.py')
REAL_RUN = subprocess.run
REAL_POPEN = subprocess.Popen
RESULTS = []


class BoundaryReached(Exception):
    pass


@unittest.skipUnless(sys.platform == 'linux', 'Linux backend fixture and real repository-helper subprocess')
class InstallerAptOrderTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('mipsdvr_installer_apt_order', INSTALLER)
        self.backend = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.backend)
        self.temp = tempfile.TemporaryDirectory(prefix='mipsdvr-installer-apt-order-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = self.root / 'selected-target'
        self.live = self.root / 'live-session'
        self.media = self.root / 'usb/opente3'
        for relative in ('etc/apt/sources.list.d', 'etc/default', 'etc/sudoers.d',
                         'etc/lightdm/lightdm.conf.d', 'etc/systemd/system', 'etc/opentivo',
                         'var/lib/dbus', 'var/lib/opente3', 'usr/sbin'):
            (self.target / relative).mkdir(parents=True, exist_ok=True)
        self.write(self.target / 'etc/passwd', 'root:x:0:0:root:/root:/bin/bash\n')
        self.write(self.target / 'etc/os-release', 'ID=debian\nVERSION_CODENAME=trixie\n')
        self.write(self.target / 'etc/apt/sources.list', 'deb [trusted=yes] file:/run/live/medium trixie main\n')
        self.custom = self.write(self.target / 'etc/apt/sources.list.d/custom.list',
                                 'deb [signed-by=/keys/fixture.gpg] https://mirror.example/debian trixie main\n')
        self.custom_bytes = self.custom.read_bytes()
        self.dns = b'nameserver 192.0.2.53\n'
        self.write(self.live / 'etc/resolv.conf', self.dns)
        self.write(self.live / 'usr/share/zoneinfo/Etc/UTC', b'fixture-zone')
        self.write(self.live / 'etc/NetworkManager/system-connections/retained.nmconnection', 'id=fixture-new\n')
        self.markers = {}
        for relative, data in (
                ('var/lib/opente3/recording-fixture.ts', b'retained recording bytes'),
                ('etc/opentivo/device-name', b'Retained Device\n'),
                ('etc/opentivo/country', b'Retained Country\n'),
                ('etc/hostname', b'retained-host\n'),
                ('etc/opente3/host.json', b'{"user":"fixture"}\n'),
                ('etc/NetworkManager/system-connections/retained.nmconnection', b'id=fixture-retained\n')):
            path = self.write(self.target / relative, data)
            self.markers[path] = path.read_bytes()
        self.outside_dns = self.write(self.root / 'outside-target-resolver', b'outside resolver must stay unchanged\n')
        self.outside_dns_bytes = self.outside_dns.read_bytes()
        (self.target / 'etc/resolv.conf').symlink_to(self.outside_dns)
        self.media.mkdir(parents=True)
        shutil.copyfile(HELPER, self.media / 'ensure-debian-sources.py')
        self.write(self.media / 'install-target.sh', '#!/bin/sh\nexit 0\n')
        self.refresh_manifest()
        self.write(self.media.parent / 'live/filesystem.squashfs', b'fixture: never extracted by a real command')
        self.selected = {'path': '/dev/mipsdvr-fixture-never-opened', 'size': 64 * 1024 ** 3, 'model': 'Fixture only'}
        self.existing = {'root': '/dev/mipsdvr-fixture-never-opened2',
                         'esp': '/dev/mipsdvr-fixture-never-opened1', 'hostname': 'retained-host'}
        self.commands = []
        self.helper_calls = 0
        self.boundary = None

    @staticmethod
    def write(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else value.encode())
        return path

    def refresh_manifest(self):
        manifest = ''.join(hashlib.sha256(path.read_bytes()).hexdigest() + '  ' + path.name + '\n'
                           for path in sorted(self.media.iterdir()) if path.name != 'SHA256SUMS')
        self.write(self.media / 'SHA256SUMS', manifest)

    def mapped_path(self, *arguments):
        path = Path(*arguments)
        if not path.is_absolute() or path.is_relative_to(self.root):
            return path
        mapping = {'/mnt/opentivo-install': self.target,
                   '/etc/resolv.conf': self.live / 'etc/resolv.conf',
                   '/usr/share/zoneinfo': self.live / 'usr/share/zoneinfo',
                   '/etc/NetworkManager/system-connections': self.live / 'etc/NetworkManager/system-connections',
                   '/sys/firmware/efi/efivars': self.live / 'sys/firmware/efi/efivars'}
        if str(path) not in mapping:
            raise AssertionError('Backend reached an unmapped absolute path: ' + str(path))
        return mapping[str(path)]

    def assert_repaired(self):
        self.assertEqual(self.helper_calls, 1)
        active_lines = [line for line in (self.target / 'etc/apt/sources.list').read_text().splitlines()
                        if line.strip() and not line.lstrip().startswith('#')]
        self.assertEqual(active_lines, [])
        self.assertEqual(self.custom.read_bytes(), self.custom_bytes)
        self.assertEqual((self.target / 'etc/resolv.conf').read_bytes(), self.dns)
        self.assertFalse((self.target / 'etc/resolv.conf').is_symlink())
        self.assertEqual(self.outside_dns.read_bytes(), self.outside_dns_bytes)

    def assert_markers_retained(self):
        for path, before in self.markers.items():
            self.assertEqual(path.read_bytes(), before, str(path.relative_to(self.target)))

    def fake_command(self, arguments, **kwargs):
        arguments = list(map(str, arguments))
        self.commands.append(arguments)
        helper = str(self.media / 'ensure-debian-sources.py')
        if len(arguments) >= 2 and arguments[1] == helper:
            self.assertEqual(arguments, [sys.executable, helper, '--root', str(self.target)])
            with patch.object(subprocess, 'Popen', REAL_POPEN):
                result = REAL_RUN(arguments, text=True, capture_output=True, timeout=20)
            result.check_returncode()
            self.helper_calls += 1
            return None
        if arguments[0] == 'chroot':
            self.assertEqual(arguments[1], str(self.target))
            command = arguments[2:]
            if command[0] == 'apt-get':
                self.assertEqual(command[-1], 'update')
                self.assert_repaired()
                self.boundary = 'first-apt-update'
                raise BoundaryReached()
            if command[:2] == ['/bin/bash', '/var/cache/opente3-installer/install-target.sh']:
                self.assertEqual(command[2:], ['--update'])
                self.assert_repaired()
                self.assert_markers_retained()
                self.boundary = 'update-target-script'
                raise BoundaryReached()
            self.assertIn(command[0], ('userdel', 'useradd', 'chpasswd', 'passwd', 'usermod', 'ln'))
            return None
        self.assertIn(arguments[0], ('mount', 'mkfs.vfat', 'mkfs.ext4', 'unsquashfs'))
        return None

    def fake_subprocess(self, arguments, **kwargs):
        arguments = list(map(str, arguments))
        self.commands.append(arguments)
        self.assertIn(arguments[0], ('e2fsck', 'umount'))
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    def fake_output(self, arguments, **kwargs):
        self.assertEqual(arguments[:5], ['blkid', '-s', 'UUID', '-o', 'value'])
        self.assertIn(arguments[-1], (self.existing['root'], self.existing['esp']))
        return 'fixture-uuid\n'

    @contextlib.contextmanager
    def controlled(self):
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(self.backend, 'Path', side_effect=self.mapped_path))
            stack.enter_context(patch.object(self.backend, 'run', side_effect=self.fake_command))
            stack.enter_context(patch.object(self.backend, 'disks', return_value=[self.selected]))
            stack.enter_context(patch.object(self.backend, 'partition_disk', return_value=(self.existing['esp'], self.existing['root'])))
            stack.enter_context(patch.object(self.backend, 'unmount_disk', return_value=[]))
            stack.enter_context(patch.object(self.backend, 'existing_install', return_value=self.existing))
            stack.enter_context(patch.object(self.backend.os, 'geteuid', return_value=0))
            stack.enter_context(patch.object(self.backend.subprocess, 'run', side_effect=self.fake_subprocess))
            stack.enter_context(patch.object(self.backend.subprocess, 'check_output', side_effect=self.fake_output))
            stack.enter_context(patch.object(self.backend.subprocess, 'Popen', side_effect=AssertionError('Unexpected process launch')))
            stack.enter_context(patch.dict(os.environ, {'MIPSDVR_INSTALL_PASSWORD': 'fixture-only-value'}))
            yield

    def test_fresh_install_repairs_sources_and_dns_before_first_apt_update(self):
        with self.controlled(), self.assertRaises(BoundaryReached):
            self.backend.install(self.media, self.selected, 'United Kingdom', 'Etc/UTC', 'fixture-host',
                                 lambda *args: None, device_name='Fixture Device')
        self.assertEqual(self.boundary, 'first-apt-update')
        self.assert_repaired()
        RESULTS.append({'flow': 'fresh-install', 'boundary': self.boundary, 'real_helper_invocations': self.helper_calls,
                        'outside_resolver_unchanged': True, 'real_disk_commands': 0})

    def test_update_repairs_before_target_script_and_preserves_recordings_settings(self):
        with self.controlled(), self.assertRaises(BoundaryReached):
            self.backend.update(self.media, self.selected, self.existing, lambda *args: None)
        self.assertEqual(self.boundary, 'update-target-script')
        self.assert_repaired()
        self.assert_markers_retained()
        RESULTS.append({'flow': 'update', 'boundary': self.boundary, 'real_helper_invocations': self.helper_calls,
                        'recording_and_settings_markers_unchanged': True,
                        'outside_resolver_unchanged': True, 'real_disk_commands': 0})

    def test_failed_repository_repair_stops_fresh_install_before_apt(self):
        self.write(self.media / 'ensure-debian-sources.py', 'raise RuntimeError("fixture repository repair failure")\n')
        self.refresh_manifest()
        with self.controlled(), self.assertRaises(subprocess.CalledProcessError):
            self.backend.install(self.media, self.selected, 'United Kingdom', 'Etc/UTC', 'fixture-host', lambda *args: None)
        self.assertIsNone(self.boundary)
        self.assertEqual(self.helper_calls, 0)
        self.assertFalse(any('apt-get' in command for command in self.commands))

    def test_failed_repository_repair_stops_update_before_target_script(self):
        self.write(self.media / 'ensure-debian-sources.py', 'raise RuntimeError("fixture repository repair failure")\n')
        self.refresh_manifest()
        with self.controlled(), self.assertRaises(subprocess.CalledProcessError):
            self.backend.update(self.media, self.selected, self.existing, lambda *args: None)
        self.assertIsNone(self.boundary)
        self.assertEqual(self.helper_calls, 0)
        self.assertFalse(any('install-target.sh' in argument for command in self.commands for argument in command))
        self.assert_markers_retained()


if __name__ == '__main__':
    program = unittest.main(verbosity=2, exit=False)
    receipt_path = os.environ.get('MIPSDVR_INSTALLER_APT_TEST_RECEIPT')
    if receipt_path:
        Path(receipt_path).write_text(json.dumps({'installer': str(INSTALLER),
            'installer_sha256': hashlib.sha256(INSTALLER.read_bytes()).hexdigest(),
            'helper_sha256': hashlib.sha256(HELPER.read_bytes()).hexdigest(),
            'tests_run': program.result.testsRun, 'failures': len(program.result.failures),
            'errors': len(program.result.errors), 'skips': len(program.result.skipped),
            'passed': program.result.wasSuccessful(), 'backend_boundaries': RESULTS}, indent=2) + '\n')
    raise SystemExit(0 if program.result.wasSuccessful() else 1)
