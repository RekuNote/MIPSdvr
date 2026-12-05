"""Exercise repository repair on owned temporary trees, including real APT."""
import functools
import hashlib
import http.server
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest


DEFAULT_HELPER = Path(__file__).resolve().parents[1] / 'tools/ensure_debian_sources.py'
HELPER = Path(os.environ.get('MIPSDVR_APT_HELPER', DEFAULT_HELPER))
spec = importlib.util.spec_from_file_location('mipsdvr_test_apt_sources', HELPER)
sources = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sources)
REPRODUCTIONS = []


def fields(paragraph):
    """Read an APT stanza independently, including continuation values."""
    result = {}
    key = None
    for line in paragraph.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if line[:1].isspace():
            if key:
                result[key] += ' ' + line.strip()
            continue
        name, separator, value = line.partition(':')
        key = name.lower() if separator else None
        if key:
            result[key] = value.strip()
    return result


def active_uris(text, deb822=False):
    if deb822:
        result = []
        for paragraph in re.split(r'\n\s*\n', text):
            stanza = fields(paragraph)
            if stanza.get('enabled', 'yes').lower() != 'no':
                result.extend(stanza.get('uris', '').split())
        return result
    result = []
    for line in text.splitlines():
        match = re.match(r'^\s*deb(?:-src)?\s+(?:\[[^\]]*\]\s+)?(\S+)', line)
        if match:
            result.append(match.group(1))
    return result


class RepositoryRepairTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mipsdvr-apt-sources-')
        self.root = Path(self.temp.name)
        (self.root / 'etc/apt/sources.list.d').mkdir(parents=True)
        (self.root / 'etc/apt/sources.list').write_text('')
        (self.root / 'etc/os-release').write_text('ID=debian\nVERSION_CODENAME=trixie\n')

    def tearDown(self):
        self.temp.cleanup()

    def write(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
        return path

    def snapshot(self):
        return {str(path.relative_to(self.root)): path.read_bytes()
                for path in self.root.rglob('*') if path.is_file()}

    def test_legacy_live_media_forms_are_disabled(self):
        uris = ('file:/run/live/medium', 'file:///run/live/medium',
                'file:/lib/live/mount/medium', 'file:/run/opentivo-media',
                'file:/cdrom', 'cdrom:[Debian GNU/Linux Live]/')
        for uri in uris:
            with self.subTest(uri=uri):
                original = 'deb [trusted=yes] ' + uri + ' trixie main\n'
                repaired = sources.disable_installation_media(original)
                self.assertEqual(active_uris(repaired), [])
                self.assertEqual(sources.disable_installation_media(repaired), repaired)

    def test_comments_disabled_lines_and_custom_repositories_are_preserved(self):
        unchanged = ('# selected custom repositories\n'
                     '# deb file:/run/live/medium trixie main\n'
                     'deb [signed-by=/keys/custom.gpg] https://mirror.example/debian trixie main\n'
                     'deb-src https://mirror.example/debian trixie main\n'
                     'deb [trusted=yes] file:/srv/packages ./\n'
                     'deb file:/run/live/medium-backup ./\n'
                     'deb file:/cdrom-custom ./\n')
        self.assertEqual(sources.disable_installation_media(unchanged), unchanged)

    def test_legacy_media_line_does_not_remove_adjacent_network_source(self):
        network = 'deb [signed-by=/keys/custom.gpg] https://mirror.example/debian trixie main\n'
        repaired = sources.disable_installation_media('deb file:/run/live/medium trixie main\n' + network)
        self.assertIn(network, repaired)
        self.assertEqual(active_uris(repaired), ['https://mirror.example/debian'])

    def test_deb822_media_only_is_disabled(self):
        original = ('Types: deb deb-src\nURIs: file:/run/live/medium\n'
                    'Suites: trixie\nComponents: main non-free-firmware\nTrusted: yes\n')
        repaired = sources.disable_installation_media(original, deb822=True)
        self.assertEqual(active_uris(repaired, True), [])
        self.assertEqual(sources.disable_installation_media(repaired, True), repaired)

    def test_deb822_mixed_continuation_uris_keep_network_and_unrelated_file(self):
        original = ('# user repository stanza\nTypes: deb\nURIs:\n'
                    ' file:///run/live/medium\n https://mirror.example/debian\n file:/srv/packages\n'
                    'Suites: trixie\nComponents: main\nSigned-By: /keys/custom.gpg\n')
        repaired = sources.disable_installation_media(original, deb822=True)
        self.assertEqual(active_uris(repaired, True), ['https://mirror.example/debian', 'file:/srv/packages'])
        for value in ('# user repository stanza', 'Types: deb', 'Suites: trixie',
                      'Components: main', 'Signed-By: /keys/custom.gpg'):
            self.assertIn(value, repaired)

    def test_deb822_disabled_stanza_is_unchanged(self):
        original = ('Types: deb\nURIs: file:/run/live/medium\nSuites: trixie\n'
                    'Components: main\nEnabled: no\n')
        self.assertEqual(sources.disable_installation_media(original, True), original)

    def test_deb822_separate_valid_stanza_is_preserved(self):
        valid = ('Types: deb\nURIs: https://mirror.example/debian\nSuites: trixie\n'
                 'Components: main\nSigned-By: /keys/custom.gpg\n')
        original = 'Types: deb\nURIs: file:/cdrom\nSuites: trixie\nComponents: main\n\n' + valid
        repaired = sources.disable_installation_media(original, True)
        self.assertIn(valid, repaired)
        self.assertEqual(active_uris(repaired, True), ['https://mirror.example/debian'])

    def test_network_source_detection_honours_types_enabled_and_continuations(self):
        self.assertTrue(sources.has_binary_network_source('deb [arch=amd64] https://mirror.example/debian trixie main\n'))
        self.assertFalse(sources.has_binary_network_source('# deb https://mirror.example/debian trixie main\n'))
        self.assertFalse(sources.has_binary_network_source('deb-src https://mirror.example/debian trixie main\n'))
        stanza = 'Types: deb\nURIs:\n https://mirror.example/debian\nSuites: trixie\nComponents: main\n'
        self.assertTrue(sources.has_binary_network_source(stanza, True))
        self.assertFalse(sources.has_binary_network_source(stanza + 'Enabled: no\n', True))
        self.assertFalse(sources.has_binary_network_source(stanza.replace('Types: deb\n', 'Types: deb-src\n'), True))

    def test_root_repair_cleans_media_even_with_existing_network_source(self):
        media = self.write('etc/apt/sources.list', 'deb [trusted=yes] file:/run/live/medium trixie main\n')
        custom = self.write('etc/apt/sources.list.d/custom.list', 'deb https://mirror.example/debian trixie main\n')
        before = custom.read_bytes()
        sources.ensure_sources(self.root)
        self.assertEqual(active_uris(media.read_text()), [])
        self.assertEqual(custom.read_bytes(), before)
        network_uris = []
        for path in (self.root / 'etc/apt/sources.list.d').iterdir():
            if path.suffix in ('.list', '.sources'):
                network_uris.extend(uri for uri in active_uris(path.read_text(), path.suffix == '.sources')
                                    if uri.startswith(('http://', 'https://')))
        self.assertEqual(network_uris, ['https://mirror.example/debian'])
        snapshot = self.snapshot()
        sources.ensure_sources(self.root)
        self.assertEqual(self.snapshot(), snapshot)

    def test_offline_only_root_receives_signed_debian_network_sources(self):
        old = self.write('etc/apt/sources.list.d/live.sources',
                         'Types: deb\nURIs: file:/run/live/medium\nSuites: trixie\nComponents: main\n')
        sources.ensure_sources(self.root)
        self.assertEqual(active_uris(old.read_text(), True), [])
        candidates = [p for p in (self.root / 'etc/apt/sources.list.d').glob('*.sources')
                      if sources.has_binary_network_source(p.read_text(), True)]
        self.assertTrue(candidates)
        combined = '\n'.join(p.read_text() for p in candidates)
        for value in ('deb.debian.org/debian', 'security.debian.org/debian-security',
                      'trixie-updates', 'trixie-security', 'non-free-firmware',
                      'Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg'):
            self.assertIn(value, combined)
        self.assertNotIn('Trusted: yes', combined)
        snapshot = self.snapshot()
        sources.ensure_sources(self.root)
        self.assertEqual(self.snapshot(), snapshot)

    def test_unrelated_file_repository_is_retained_by_root_repair(self):
        custom = self.write('etc/apt/sources.list.d/local.list', 'deb [trusted=yes] file:/srv/packages ./\n')
        before = custom.read_bytes()
        sources.ensure_sources(self.root)
        self.assertEqual(custom.read_bytes(), before)

    def test_disabled_recovery_filename_is_not_overwritten(self):
        original = ('Types: deb\nURIs: https://custom.example/debian\nSuites: trixie\n'
                    'Components: main\nEnabled: no\n')
        custom = self.write('etc/apt/sources.list.d/mipsdvr.sources', original)
        sources.ensure_sources(self.root)
        self.assertEqual(custom.read_text(), original)
        self.assertTrue(any(path != custom and sources.has_binary_network_source(path.read_text(), True)
                            for path in custom.parent.glob('*.sources')))

    @unittest.skipUnless(sys.platform == 'linux', 'Linux symlink boundary test')
    def test_symlink_source_and_backup_cannot_escape_selected_root(self):
        for relative in ('etc/apt/sources.list', 'etc/apt/sources.list.mipsdvr-backup'):
            with self.subTest(relative=relative), tempfile.TemporaryDirectory(prefix='mipsdvr-outside-') as outside:
                external = Path(outside) / 'source.list'
                external.write_text('deb file:/run/live/medium trixie main\n')
                link = self.root / relative
                if link.exists():
                    link.unlink()
                link.symlink_to(external)
                before = external.read_bytes()
                with self.assertRaisesRegex(RuntimeError, 'escapes'):
                    sources.ensure_sources(self.root)
                self.assertEqual(external.read_bytes(), before)
                link.unlink()
                (self.root / 'etc/apt/sources.list').write_text('')

    @unittest.skipUnless(sys.platform == 'linux', 'Linux symlink boundary test')
    def test_symlink_sourceparts_directory_cannot_escape_selected_root(self):
        with tempfile.TemporaryDirectory(prefix='mipsdvr-outside-') as outside:
            external = Path(outside)
            source = external / 'source.list'
            source.write_text('deb file:/run/live/medium trixie main\n')
            parts = self.root / 'etc/apt/sources.list.d'
            parts.rmdir()
            parts.symlink_to(external, target_is_directory=True)
            before = source.read_bytes()
            with self.assertRaisesRegex(RuntimeError, 'escapes'):
                sources.ensure_sources(self.root)
            self.assertEqual(source.read_bytes(), before)

    @unittest.skipUnless(sys.platform == 'linux', 'Linux symlink boundary test')
    def test_symlink_os_release_cannot_escape_selected_root(self):
        with tempfile.TemporaryDirectory(prefix='mipsdvr-outside-') as outside:
            external = Path(outside) / 'os-release'
            external.write_text('ID=debian\nVERSION_CODENAME=trixie\n')
            link = self.root / 'etc/os-release'
            link.unlink()
            link.symlink_to(external)
            before = external.read_bytes()
            with self.assertRaisesRegex(RuntimeError, 'escapes'):
                sources.ensure_sources(self.root)
            self.assertEqual(external.read_bytes(), before)


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@unittest.skipUnless(sys.platform == 'linux' and shutil.which('apt-get') and shutil.which('apt-cache'),
                     'real isolated Debian APT requires Linux apt-get and apt-cache')
class ActualAptTests(unittest.TestCase):
    setUp = RepositoryRepairTests.setUp
    tearDown = RepositoryRepairTests.tearDown
    write = RepositoryRepairTests.write
    snapshot = RepositoryRepairTests.snapshot

    def actual_apt(self, deb822):
        repo = self.root / 'http-fixture'
        repo.mkdir()
        package_name = 'mipsdvr-repository-regression-fixture'
        package = ('Package: ' + package_name + '\nVersion: 1\nArchitecture: all\n'
                   'Description: temporary repository regression fixture\nFilename: fixture.deb\n'
                   'Size: 0\nSHA256: ' + hashlib.sha256(b'').hexdigest() + '\n\n')
        (repo / 'Packages').write_text(package)
        handler = functools.partial(QuietHandler, directory=str(repo))
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join()))
        uri = 'http://127.0.0.1:' + str(server.server_port) + '/'
        if deb822:
            self.write('etc/apt/sources.list.d/fixture.sources',
                       'Types: deb\nURIs:\n file:/run/live/medium\n ' + uri + '\nSuites: ./\nTrusted: yes\n')
        else:
            self.write('etc/apt/sources.list', 'deb [trusted=yes] file:/run/live/medium trixie main non-free-firmware\n')
            self.write('etc/apt/sources.list.d/fixture.list', 'deb [trusted=yes] ' + uri + ' ./\n')
        lists = self.root / 'apt-lists'
        (lists / 'partial').mkdir(parents=True)
        cache = self.root / 'apt-cache'
        cache.mkdir()
        status = self.write('apt-status', '')
        (self.root / 'etc/apt/apt.conf.d').mkdir()
        config = self.write('etc/apt/apt.conf', 'Dir::Etc "' + str(self.root / 'etc/apt') + '";\n')
        environment = os.environ.copy()
        environment['APT_CONFIG'] = str(config)
        options = ['-o', 'Dir::Etc=' + str(self.root / 'etc/apt'),
                   '-o', 'Dir::Etc::main=' + str(config),
                   '-o', 'Dir::Etc::parts=' + str(self.root / 'etc/apt/apt.conf.d'),
                   '-o', 'Dir::Etc::sourcelist=' + str(self.root / 'etc/apt/sources.list'),
                   '-o', 'Dir::Etc::sourceparts=' + str(self.root / 'etc/apt/sources.list.d'),
                   '-o', 'Dir::State::lists=' + str(lists), '-o', 'Dir::State::status=' + str(status),
                   '-o', 'Dir::Cache=' + str(cache), '-o', 'Debug::NoLocking=true',
                   '-o', 'APT::Get::List-Cleanup=false', '-o', 'Acquire::Languages=none',
                   '-o', 'APT::Update::Error-Mode=any']
        if hasattr(os, 'geteuid') and os.geteuid() == 0:
            options += ['-o', 'APT::Sandbox::User=root']
        def invoke(command, *arguments):
            return subprocess.run([command, *options, *arguments], text=True,
                                  capture_output=True, timeout=35, env=environment)
        baseline = invoke('apt-get', 'update')
        self.assertEqual(baseline.returncode, 100, baseline.stdout + baseline.stderr)
        self.assertIn('file:/run/live/medium', baseline.stderr)
        self.assertIn('No such file or directory', baseline.stderr)
        initial_policy = invoke('apt-cache', 'policy', package_name)
        self.assertIn('Candidate: 1', initial_policy.stdout, initial_policy.stdout + initial_policy.stderr)
        sources.ensure_sources(self.root)
        snapshot = self.snapshot()
        sources.ensure_sources(self.root)
        self.assertEqual(self.snapshot(), snapshot)
        fixed = invoke('apt-get', 'update')
        self.assertEqual(fixed.returncode, 0, fixed.stdout + fixed.stderr)
        self.assertNotIn('Failed to fetch', fixed.stderr)
        policy = invoke('apt-cache', 'policy', package_name)
        self.assertEqual(policy.returncode, 0, policy.stdout + policy.stderr)
        self.assertIn('Candidate: 1', policy.stdout)
        REPRODUCTIONS.append({'format': 'deb822-mixed-continuation' if deb822 else 'legacy-list',
                              'baseline_exit': baseline.returncode, 'fixed_exit': fixed.returncode,
                              'network_fixture_available_before': True, 'package_candidate_after': '1',
                              'host_apt_configuration_modified': False, 'packages_installed': False})

    def test_real_apt_legacy_baseline100_fixed0(self):
        self.actual_apt(False)

    def test_real_apt_deb822_baseline100_fixed0(self):
        self.actual_apt(True)


if __name__ == '__main__':
    program = unittest.main(verbosity=2, exit=False)
    receipt_path = os.environ.get('MIPSDVR_APT_TEST_RECEIPT')
    if receipt_path:
        Path(receipt_path).write_text(json.dumps({'helper': str(HELPER),
            'helper_sha256': hashlib.sha256(HELPER.read_bytes()).hexdigest(),
            'tests_run': program.result.testsRun, 'failures': len(program.result.failures),
            'errors': len(program.result.errors), 'skips': len(program.result.skipped),
            'passed': program.result.wasSuccessful(), 'real_apt_reproductions': REPRODUCTIONS}, indent=2) + '\n')
    raise SystemExit(0 if program.result.wasSuccessful() else 1)
