"""Online metadata is informational; installation needs the installed signing key."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import online_updates as online
import mct_update_resources as mct
import usb_update_state as state
from usb_update_manifest import InvalidRelease, read_release

CURRENT = {'version': '0.1.5+installed', 'release_sequence': 56}
FIRMWARE = 'c'*64


def release(sequence=57):
    tag = 'v0.1.5-R'+str(sequence)
    return {'tag_name': tag, 'draft': False, 'prerelease': False, 'assets': [{
        'id': sequence, 'name': online.ASSET_NAME, 'state': 'uploaded', 'size': 123,
        'updated_at': '2026-12-11T00:00:00Z',
        'browser_download_url': 'https://github.com/RekuNote/MIPSdvr/releases/download/'+tag+'/'+online.ASSET_NAME}]}


def bundle(resources):
    """Asset-free minimal PE/CLI/.NET bundle exercising the actual parser."""
    strings = bytearray(b'\0'); rows = bytearray(); contents = bytearray()
    for name, value in resources.items():
        string_index = len(strings); strings += name.encode()+b'\0'
        rows += struct.pack('<IIHH', len(contents), 1, string_index, 0)
        contents += struct.pack('<I', len(value))+value
    metadata = bytearray(0x200+len(strings))
    metadata[:4] = b'BSJB'
    struct.pack_into('<I', metadata, 12, 12)
    metadata[16:28] = b'v4.0.30319\0\0'
    struct.pack_into('<HH', metadata, 28, 0, 2)
    table = struct.pack('<IBBBBQQI', 0, 2, 0, 0, 1, 1 << 40, 0, len(resources))+rows
    struct.pack_into('<II', metadata, 32, 0x60, len(table)); metadata[40:44] = b'#~\0\0'
    struct.pack_into('<II', metadata, 44, 0x200, len(strings)); metadata[52:64] = b'#Strings\0\0\0\0'
    metadata[0x60:0x60+len(table)] = table; metadata[0x200:] = strings
    assembly = bytearray(0x1000+len(contents))
    assembly[:2] = b'MZ'; struct.pack_into('<I', assembly, 0x3c, 128)
    assembly[128:132] = b'PE\0\0'
    struct.pack_into('<HHIIIHH', assembly, 132, 0x14c, 1, 0, 0, 0, 224, 0)
    struct.pack_into('<H', assembly, 152, 0x10b)
    struct.pack_into('<II', assembly, 152+96+14*8, 0x2000, 72)
    struct.pack_into('<IIII', assembly, 376+8, len(assembly)-0x200, 0x2000, len(assembly)-0x200, 0x200)
    struct.pack_into('<II', assembly, 0x200+8, 0x2100, len(metadata))
    struct.pack_into('<II', assembly, 0x200+24, 0x2e00, len(contents))
    assembly[0x300:0x300+len(metadata)] = metadata; assembly[0x1000:] = contents
    main = b'MIPSdvr Media Creation Tool.dll'
    header_offset = 4096+len(assembly)
    header = struct.pack('<IIi', 6, 0, 1)+b'\x04test'+bytes(40)
    header += struct.pack('<qqqB', 4096, len(assembly), 0, 1)+bytes([len(main)])+main
    result = bytearray(header_offset+len(header)); result[4096:header_offset] = assembly
    result[128:128+len(mct.BUNDLE_MARKER)] = mct.BUNDLE_MARKER
    struct.pack_into('<Q', result, 120, header_offset); result[header_offset:] = header
    return bytes(result)


class Metadata(unittest.TestCase):
    def test_same_semver_new_sequence_is_offered_without_downloading(self):
        offer = online.release_offer(release(57), CURRENT)
        self.assertEqual((offer['version'], offer['release_sequence'], offer['source']), ('0.1.5', 57, 'wifi'))
        self.assertEqual(len(offer['release_id']), 64)
        self.assertIsNone(online.release_offer(release(56), CURRENT))
        self.assertIsNone(online.release_offer(release(55), CURRENT))

    def test_draft_prerelease_invalid_tag_missing_wrong_duplicate_and_oversized_assets(self):
        changes = [lambda r: r.update(draft=True), lambda r: r.update(prerelease=True),
                   lambda r: r.update(tag_name='v0.1.5-R57-rc1'), lambda r: r.update(assets=[]),
                   lambda r: r['assets'][0].update(name='MIPSdvr.exe'),
                   lambda r: r['assets'].append(copy.deepcopy(r['assets'][0])),
                   lambda r: r['assets'][0].update(size=online.MAX_MCT+1),
                   lambda r: r['assets'][0].update(browser_download_url='https://example.org/tool.exe')]
        for change in changes:
            value = release(); change(value)
            self.assertIsNone(online.release_offer(value, CURRENT))

    def test_confirmed_identity_changes_when_github_replaces_asset(self):
        first = online.release_offer(release(), CURRENT)
        changed = release(); changed['assets'][0]['id'] += 1
        self.assertNotEqual(first['release_id'], online.release_offer(changed, CURRENT)['release_id'])

    def test_https_hosts_and_redirect_paths_are_fixed(self):
        for url in ('http://github.com/RekuNote/MIPSdvr/releases/download/x/a',
                    'https://github.com.evil.test/a', 'https://github.com:444/a',
                    'https://user:secret@github.com/a', 'https://api.github.com/repos/other/releases/latest',
                    'https://github.com/other/releases/download/x/a',
                    'https://release-assets.githubusercontent.com/a#fragment'):
            with self.assertRaises((InvalidRelease, ValueError)):
                online.safe_url(url, True)
        self.assertEqual(online.safe_url(online.LATEST), online.LATEST)
        self.assertTrue(online.safe_url('https://release-assets.githubusercontent.com/a?download=1', True))

    def test_etag_304_persists_cache_and_offline_is_quiet(self):
        class Client:
            fail = False; unchanged = False; received = []
            def latest(self, etag):
                self.received.append(etag)
                if self.fail:raise OSError('offline')
                return (None if self.unchanged else release()), '"public-etag"', self.unchanged
            def download(self, *args):raise AssertionError('Metadata polling downloaded an MCT')
        with tempfile.TemporaryDirectory() as folder:
            client = Client(); checker = online.Checker(folder, client, clock=lambda: 100000)
            checker.check(); self.assertEqual(checker.candidate(CURRENT)['release_sequence'], 57)
            restarted = online.Checker(folder, client, clock=lambda: 100001)
            client.unchanged = True; restarted.check()
            self.assertEqual(client.received[-1], '"public-etag"')
            self.assertIsNotNone(restarted.candidate(CURRENT))
            client.fail = True; restarted.check()
            self.assertEqual(restarted.next_check, 100001+online.OFFLINE_RETRY)
            self.assertIsNotNone(restarted.candidate(CURRENT))
            with patch.object(restarted, 'clock', lambda: 100001+online.MAX_STALE+1):
                self.assertIsNone(restarted.candidate(CURRENT))

    def test_no_cache_offline_does_not_offer_or_raise(self):
        class Offline:
            def latest(self, _):raise OSError('offline')
        with tempfile.TemporaryDirectory() as folder:
            checker = online.Checker(folder, Offline()); checker.check()
            self.assertIsNone(checker.candidate(CURRENT))

    def test_download_uses_immutable_asset_and_rejects_truncated_oversized_and_wrong_length(self):
        offer = online.release_offer(release(), CURRENT)
        class Response(io.BytesIO):
            status = 200
            def __init__(self, data, declared):
                super().__init__(data); self.headers = {'Content-Length': str(declared)}
        for size, declared in ((122, 123), (124, 123), (123, 124)):
            with tempfile.TemporaryDirectory() as folder:
                client = online.GitHub()
                with patch.object(client, 'open', return_value=Response(b'x'*size, declared)) as opened:
                    with self.assertRaises(InvalidRelease):
                        client.download(offer, Path(folder)/'download', lambda *_: None)
                    self.assertEqual(opened.call_args.args[0], 'https://api.github.com/repos/RekuNote/MIPSdvr/releases/assets/57')

    def test_slow_partial_reads_cannot_bypass_overall_download_deadline(self):
        offer = online.release_offer(release(), CURRENT)
        class Trickle(io.BytesIO):
            status = 200; headers = {'Content-Length': '123'}
            def read(self, *_):raise AssertionError('A full-block read can hide the deadline')
            def read1(self, _):return b'x'
        with tempfile.TemporaryDirectory() as folder:
            client = online.GitHub()
            with patch.object(client, 'open', return_value=Trickle()), patch.object(online.time, 'monotonic', side_effect=[0, 0, online.DOWNLOAD_DEADLINE+1]):
                with self.assertRaises(TimeoutError):client.download(offer, Path(folder)/'download', lambda *_: None)

    def test_abandoned_scratch_cleanup_is_limited_to_private_owned_uuid_directories(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)/'work'; work.mkdir(mode=0o700)
            root = work/'online-downloads'; root.mkdir(mode=0o700)
            abandoned = root/('a'*32); abandoned.mkdir(mode=0o700); (abandoned/'partial.exe').write_bytes(b'partial')
            retained = root/'other-user-directory'; retained.mkdir(); (retained/'keep').write_text('keep')
            transaction = work/('b'*64+'-transaction'); transaction.mkdir()
            (work/'online-check.json').write_text('keep cache')
            outside = Path(folder)/'outside'; outside.mkdir(); (outside/'keep').write_text('keep')
            linked = root/('c'*32)
            try:
                linked.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                linked = None
            online.cleanup_downloads(work)
            self.assertFalse(abandoned.exists())
            self.assertTrue((retained/'keep').is_file())
            self.assertTrue(transaction.is_dir())
            self.assertEqual((work/'online-check.json').read_text(), 'keep cache')
            self.assertTrue((outside/'keep').is_file())
            if linked is not None:self.assertTrue(linked.is_symlink())


class NativeConfirmation(unittest.TestCase):
    def test_wifi_and_usb_share_original_action_with_source_correct_copy(self):
        offer = {'release_id': 'a'*64, 'version': '0.1.5', 'release_sequence': 57}
        with tempfile.TemporaryDirectory() as folder, patch.object(state, 'support_installing', return_value=False):
            data = Path(folder)
            for source in ('usb', 'wifi'):
                candidate = {**offer, 'source': source}
                with patch.object(state, 'available', return_value=candidate):
                    gold = state.gold_star()[0]
                    self.assertEqual(gold['action']['mixId'], state.UPDATE_MIX)
                    self.assertTrue(gold['displayName'].startswith('WiFi Update' if source == 'wifi' else 'USB Update'))
                    self.assertTrue(state.prepare_confirmation(data))
                    prompt = (data/'system-info/update-confirmation.tsv').read_text().splitlines()
                    self.assertFalse((data/'usb-update-request').exists())
                    if source == 'wifi':
                        self.assertIn('network connection', prompt[2])
                        self.assertEqual(prompt[3:], ['Install using WiFi', 'Cancel'])
                        self.assertNotIn('USB', '\n'.join(prompt))
                    else:
                        self.assertEqual(len(prompt), 3)
                        self.assertEqual(prompt[1], 'Update OpenTiVo 0.1.5 (R57)?')
                    self.assertTrue(state.cancel_confirmation(data, prompt[0]))

    def test_download_is_active_and_changed_offer_cannot_use_old_consent(self):
        self.assertTrue(state.active({'phase': 'downloading'}))
        candidate = {'release_id': 'a'*64, 'version': '0.1.5', 'source': 'wifi'}
        with tempfile.TemporaryDirectory() as folder, patch.object(state, 'support_installing', return_value=False), patch.object(state, 'available', side_effect=lambda *_: candidate):
            data = Path(folder); state.prepare_confirmation(data)
            nonce = json.loads((data/'usb-update-confirmation.json').read_text())['nonce']
            candidate['release_id'] = 'b'*64
            self.assertFalse(state.request_start(data, nonce))
            self.assertFalse((data/'usb-update-request').exists())


@unittest.skipUnless(os.name == 'posix', 'Linux updater integration uses fcntl and pwd')
class MonitorContract(unittest.TestCase):
    def test_only_retired_download_errors_invalidate_the_online_offer(self):
        import contextlib
        import usb_updates as updater
        from urllib.error import HTTPError
        for error,invalidates in ((online.OfferUnavailable('withdrawn'),True),
                                  (HTTPError(online.LATEST,404,'health failed',{},None),False)):
            with self.subTest(error=type(error).__name__),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);(root/'data').mkdir()
                offer=online.release_offer(release(),CURRENT)
                @contextlib.contextmanager
                def prepared(*args,**kwargs):
                    if invalidates:raise error
                    yield root/'verified',{}
                with patch.object(updater,'WORK',root/'work'),patch.object(updater,'ROOT',root/'public'),patch.object(updater,'DATA',root/'data'),patch.object(updater,'installed',return_value=CURRENT),patch.object(updater,'firmware',return_value=FIRMWARE),patch.object(online,'prepare',prepared),patch.object(updater,'Installer') as installer:
                    monitor=updater.Monitor();monitor.online.remember(release())
                    monitor.candidates={offer['release_id']:(None,offer)}
                    (root/'data/usb-update-request').write_text(offer['release_id'])
                    installer.return_value.run.side_effect=error
                    monitor.request();monitor.worker.join(timeout=5)
                    self.assertFalse(monitor.worker.is_alive())
                    self.assertEqual(monitor.state['phase'],'failed')
                    self.assertEqual(monitor.online.candidate(CURRENT) is None,invalidates)
                    self.assertIn('no longer available' if invalidates else 'previous OpenTiVo installation',monitor.state['message'])

    def test_offline_online_checker_keeps_verified_usb_candidate_and_never_starts(self):
        import usb_updates as updater
        import desktop_updates
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); media = root/'usb/opente3'; media.mkdir(parents=True)
            (media/'update-release.json').write_text('{}')
            signed = {'version': '0.1.5+signed', 'release_sequence': 57, 'release_id': 'd'*64}
            with patch.object(updater, 'WORK', root/'work'), patch.object(updater, 'ROOT', root/'public'), patch.object(updater, 'installed', return_value=CURRENT), patch.object(updater, 'firmware', return_value=FIRMWARE), patch.object(desktop_updates, 'candidate_media', return_value=[]), patch.object(updater, 'read_release', return_value=signed):
                monitor = updater.Monitor()
                class Offline:
                    def poll(self):pass
                    def candidate(self, _):return None
                monitor.online = Offline()
                with patch.object(monitor, 'mounts', return_value=[media.parent]):monitor.scan()
                self.assertEqual(monitor.state['available']['release_id'], signed['release_id'])
                self.assertNotIn('source', monitor.state['available'])
                self.assertIsNone(monitor.worker)

    def test_online_offer_waits_for_matching_request_before_download_or_install(self):
        import usb_updates as updater
        import desktop_updates
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); offer = online.release_offer(release(), CURRENT)
            with patch.object(updater, 'WORK', root/'work'), patch.object(updater, 'ROOT', root/'public'), patch.object(updater, 'DATA', root/'data'), patch.object(updater, 'installed', return_value=CURRENT), patch.object(updater, 'firmware', return_value=FIRMWARE), patch.object(desktop_updates, 'candidate_media', return_value=[]), patch.object(online, 'prepare') as prepare, patch.object(updater, 'Installer') as installer:
                monitor = updater.Monitor()
                class Available:
                    def poll(self):pass
                    def candidate(self, _):return offer
                monitor.online = Available()
                with patch.object(monitor, 'mounts', return_value=[]):monitor.scan()
                self.assertEqual(monitor.state['available']['source'], 'wifi')
                monitor.request(); prepare.assert_not_called(); installer.assert_not_called()
                (root/'data').mkdir(); (root/'data/usb-update-request').write_text(offer['release_id'])
                verified = (root/'verified', {'version': '0.1.5+signed', 'release_sequence': 57, 'release_id': 'e'*64})
                prepare.return_value.__enter__.return_value = verified
                monitor.request(); monitor.worker.join(timeout=5)
                self.assertFalse(monitor.worker.is_alive())
                prepare.assert_called_once(); installer.return_value.run.assert_called_once_with(*verified)


class EmbeddedSoftware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.openssl = shutil.which('openssl')
        if not cls.openssl:raise unittest.SkipTest('openssl is required for real Ed25519 verification')
        cls.temporary = tempfile.TemporaryDirectory(); cls.root = Path(cls.temporary.name)
        cls.key = cls.root/'private.pem'; cls.public = cls.root/'public.pem'
        subprocess.run([cls.openssl, 'genpkey', '-algorithm', 'ED25519', '-out', str(cls.key)], check=True, capture_output=True)
        subprocess.run([cls.openssl, 'pkey', '-in', str(cls.key), '-pubout', '-out', str(cls.public)], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def software(self, sequence=57):
        version = {'version': '0.1.5+signed', 'release_sequence': sequence}
        files = {'application.tar.gz': b'software-only-fixture', 'version.json': json.dumps(version).encode(),
                 'firmware-manifest.json': json.dumps({'tivoapp_sha256': FIRMWARE}).encode()}
        metadata = {'schema': 1, 'architecture': 'x86_64', **version, 'firmware_sha256': FIRMWARE,
                    'files': [{'path': name, 'size': len(value), 'sha256': hashlib.sha256(value).hexdigest()}
                              for name, value in files.items()]}
        raw = json.dumps(metadata).encode(); manifest = self.root/'sign-input'; manifest.write_bytes(raw)
        signature = self.root/'signature'
        subprocess.run([self.openssl, 'pkeyutl', '-sign', '-inkey', str(self.key), '-rawin', '-in', str(manifest),
                        '-out', str(signature)], check=True, capture_output=True)
        files.update({'update-release.json': raw, 'update-release.sig': signature.read_bytes()})
        return {mct.PREFIX+name: value for name, value in files.items()}

    def test_actual_parser_extracts_only_signed_software_never_factory_resources(self):
        resources = self.software()
        resources.update({mct.PREFIX+'runtime.ext4': b'NEVER-EXTRACT-SEED', 'bundle/installer/run': b'NEVER-EXECUTE'})
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder)/'tool.exe'; exe.write_bytes(bundle(resources)); target = Path(folder)/'payload'
            result = mct.extract_software(exe, target, CURRENT, FIRMWARE, public_key=self.public,
                                          expected={'version': '0.1.5', 'release_sequence': 57})
            self.assertEqual(result['release_sequence'], 57)
            self.assertEqual({p.name for p in target.iterdir()}, {'update-release.json', 'update-release.sig',
                'application.tar.gz', 'version.json', 'firmware-manifest.json'})
            self.assertEqual(read_release(target, CURRENT, firmware=FIRMWARE, public_key=self.public)['release_id'], result['release_id'])

    def test_corrupt_signature_and_payload_and_signed_downgrade_are_rejected(self):
        for kind in ('signature', 'payload', 'downgrade', 'wrong-confirmed-version'):
            resources = self.software(55 if kind == 'downgrade' else 57)
            if kind == 'signature':resources[mct.PREFIX+'update-release.sig'] = bytes(64)
            if kind == 'payload':resources[mct.PREFIX+'application.tar.gz'] = b'corrupt'
            expected = {'version': '0.1.5', 'release_sequence': 58 if kind == 'wrong-confirmed-version' else 57}
            with tempfile.TemporaryDirectory() as folder:
                exe = Path(folder)/'tool.exe'; exe.write_bytes(bundle(resources))
                with self.assertRaises(InvalidRelease):
                    mct.extract_software(exe, Path(folder)/'payload', CURRENT, FIRMWARE,
                                         expected=expected, public_key=self.public)

    def test_invalid_bundle_offsets_are_checked_without_assertions(self):
        data = bytearray(bundle(self.software()))
        for offset, value in ((120, 2**63), (4096+0x3c, 2**31)):
            changed = bytearray(data)
            struct.pack_into('<Q' if offset == 120 else '<I', changed, offset, value)
            with self.assertRaises(InvalidRelease):mct.resource_index(changed)
        with self.assertRaises(InvalidRelease):mct.resource_index(b'bad executable')

    def test_confirmation_only_prepare_uses_signed_files_and_cleans_scratch(self):
        data = bundle(self.software())
        value = release(); value['assets'][0]['size'] = len(data)
        offer = online.release_offer(value, CURRENT)
        class Client:
            def latest(self, etag):return value,'"fresh"',False
            def download(self, _, destination, progress):
                destination.write_bytes(data); progress(len(data), len(data))
        with tempfile.TemporaryDirectory() as folder:
            messages = []
            with online.prepare(offer, CURRENT, FIRMWARE, lambda *a: messages.append(a),
                                work=Path(folder), client=Client(), public_key=self.public) as (media, signed):
                self.assertEqual(signed['release_sequence'], 57)
                self.assertTrue((media/'application.tar.gz').is_file())
                self.assertFalse((media.parent/'media-tool.exe').exists())
            self.assertEqual(list((Path(folder)/'online-downloads').iterdir()), [])
            self.assertEqual(messages[0][0], 'validating')


class FreshConsent(unittest.TestCase):
    def test_missing_metadata_or_download_is_typed_before_installation(self):
        from urllib.error import HTTPError
        for stage in ('metadata','download'):
            for status in (404,410):
                class Client:
                    def latest(self,etag):
                        if stage=='metadata':raise HTTPError(online.LATEST,status,'gone',{},None)
                        return release(),'"latest"',False
                    def download(self,*args):raise HTTPError(online.LATEST,status,'gone',{},None)
                with self.subTest(stage=stage,status=status),tempfile.TemporaryDirectory() as folder:
                    with self.assertRaises(online.OfferUnavailable):
                        with online.prepare(online.release_offer(release(),CURRENT),CURRENT,FIRMWARE,lambda *a:None,work=Path(folder),client=Client()):
                            self.fail('Unavailable software reached installation')
                    scratch=Path(folder)/'online-downloads'
                    self.assertFalse(scratch.exists() and any(scratch.iterdir()))

    def test_changed_or_withdrawn_offer_does_not_download_or_reuse_consent(self):
        original=release(58);offer=online.release_offer(original,CURRENT)
        replaced=release(58);replaced['assets'][0]['id']=999
        withdrawn=release(58);withdrawn['draft']=True
        for latest in (release(59),replaced,withdrawn):
            calls=[]
            class Client:
                def latest(self, etag):calls.append(('metadata',etag));return latest,'"new"',False
                def download(self,*args):raise AssertionError('Obsolete consent downloaded software')
            with tempfile.TemporaryDirectory() as folder:
                with self.assertRaises(online.OfferChanged) as error:
                    with online.prepare(offer,CURRENT,FIRMWARE,lambda *a:None,work=Path(folder),client=Client()):
                        self.fail('Obsolete consent reached installation')
                self.assertEqual(calls,[('metadata','')])
                self.assertEqual(error.exception.release['tag_name'],latest['tag_name'])
                self.assertEqual(list(Path(folder).iterdir()),[])

    def test_explicit_metadata_supersedes_older_background_response(self):
        with tempfile.TemporaryDirectory() as folder:
            class Client:
                def latest(self,etag):
                    checker.remember(release(59),'"new"')
                    return release(58),'"stale"',False
            checker=online.Checker(folder,Client(),clock=lambda:100000)
            checker.check()
            self.assertEqual(checker.candidate(CURRENT)['release_sequence'],59)
            restarted=online.Checker(folder,Client(),clock=lambda:100001)
            self.assertEqual(restarted.candidate(CURRENT)['release_sequence'],59)
            checker.invalidate()
            self.assertIsNone(checker.candidate(CURRENT));self.assertEqual(checker.next_check,0)
            self.assertIsNone(online.Checker(folder,Client()).candidate(CURRENT))


if __name__ == '__main__':
    unittest.main()
