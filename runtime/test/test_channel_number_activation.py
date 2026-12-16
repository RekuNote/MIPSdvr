"""Validation requests never become ordinary user activation approvals."""
import hashlib
import json
import errno
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import channel_number_activation as activation
import channel_numbers as numbers
from test_channel_numbers import lineup, custom


class Activation(unittest.TestCase):
    def test_packaged_adapter_stages_saved_custom_numbers_without_owner_receipt(self):
        supplied=os.environ.get('OPENTE3_TEST_ADAPTERS')
        if not supplied:self.skipTest('Set OPENTE3_TEST_ADAPTERS to the release adapter directory.')
        binary=Path(supplied)/'libopente3-linux-user.so'
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);adapter=activation.adapter_path(root);adapter.parent.mkdir()
            adapter.write_bytes(binary.read_bytes())
            numbers.save(root,custom(),lineup());saved=numbers.settings_path(root).read_bytes()
            session=root/'linuxfs/sessions/new-session'
            result=activation.session_configuration(session,root,lineup())
            self.assertTrue(result['enabled'],'Packaged adapter disables saved custom channel numbers')
            self.assertEqual(result['environment'],{'OPENTE3_CHANNEL_NUMBER_ADAPTER':'1'})
            self.assertEqual(result['binds'][0][0].read_bytes(),numbers.Crosswalk(lineup(),custom()).wire())
            self.assertEqual(numbers.settings_path(root).read_bytes(),saved)
            self.assertFalse(activation.receipt_path(root).exists())
            self.assertFalse((root/'viewer-session.json').exists())

    def test_release_adapter_does_not_need_a_personal_receipt_or_previous_index(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder)
            digest=activation.sha256(adapter)
            index.unlink()
            with patch.object(activation,'SUPPORTED_ADAPTERS',frozenset((digest,))):
                self.assertTrue(activation.ready(root,lineup()))
                self.assertFalse(activation.ready(root,[]))
                numbers.save(root,custom(),lineup())
                result=activation.session_configuration(root/'session',root,lineup())
                self.assertTrue(result['enabled'])
                self.assertEqual(result['binds'][0][0].read_bytes(),numbers.Crosswalk(lineup(),custom()).wire())
                self.assertFalse(activation.receipt_path(root).exists())
                adapter.write_bytes(b'changed build')
                self.assertFalse(activation.ready(root,lineup()))

    def setup_files(self, root):
        root = Path(root);adapter = activation.adapter_path(root);adapter.parent.mkdir()
        adapter.write_bytes(b'fixture adapter ' + activation.FEATURE_SIGNATURE)
        index = root / 'original-index.tsv'
        index.write_text('101 33 0 258\n102 42 0 258\n103 17 0 258\n', encoding='ascii')
        return root, adapter, index

    def receipt(self, root, adapter, index):
        value = dict(version=1, checks={key: True for key in activation.REQUIRED_CHECKS},
            adapter_sha256=activation.sha256(adapter), identity_digest=numbers.Crosswalk(lineup()).identity_digest,
            native_identity_digest=activation.native_identity_digest(lineup(), index),
            identity_snapshot_before_sha256='a' * 64, identity_snapshot_after_sha256='a' * 64)
        path = activation.receipt_path(root);path.parent.mkdir(exist_ok=True);path.write_text(json.dumps(value))
        return value

    def pending_intent(self, root, adapter, index):
        current = root / 'linuxfs/sessions/completed-session/run/opente3-channel-index.tsv'
        current.parent.mkdir(parents=True);current.write_bytes(index.read_bytes())
        (root / 'viewer-session.json').write_text(json.dumps(dict(running=True, session_id='completed-session')))
        candidate = numbers.Crosswalk(lineup(), custom())
        intent = dict(version=1, value=custom(), index_path=str(current.resolve()), host_tests_passed=True,
            adapter_sha256=activation.sha256(adapter), identity_digest=candidate.identity_digest,
            native_identity_digest=activation.native_identity_digest(lineup(), current),
            table_sha256=hashlib.sha256(candidate.wire()).hexdigest(), identity_snapshot_before_sha256='a' * 64)
        path = root / 'jellyfin/channel-number-validation-pending.json';path.parent.mkdir()
        path.write_text(json.dumps(intent));path.chmod(0o600);return path, intent

    def test_missing_or_incomplete_receipt_keeps_default_and_cannot_publish_custom(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder)
            self.assertFalse(activation.ready(root, lineup(), index=index))
            with self.assertRaises(RuntimeError):activation.publish(root, lineup(), custom(), index=index)
            self.assertEqual(activation.session_configuration(root / 'session', root, lineup(), index=index)['environment'], {})
            value = self.receipt(root, adapter, index);value['checks']['bookmarks'] = False
            activation.receipt_path(root).write_text(json.dumps(value))
            self.assertFalse(activation.ready(root, lineup(), index=index))

    def test_approval_requires_exact_adapter_original_lineup_and_original_native_ids(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder);self.receipt(root, adapter, index)
            self.assertTrue(activation.ready(root, lineup(), index=index))
            adapter.write_bytes(adapter.read_bytes() + b'changed')
            self.assertFalse(activation.ready(root, lineup(), index=index))
            self.receipt(root, adapter, index)
            changed = lineup();changed[0]['number'] = (99, 0)
            self.assertFalse(activation.ready(root, changed, index=index))
            index.write_text(index.read_text().replace('101 33', '999 33'))
            self.assertFalse(activation.ready(root, lineup(), index=index))

    def test_identity_snapshot_change_and_core_build_without_hooks_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder);value = self.receipt(root, adapter, index)
            value['identity_snapshot_after_sha256'] = 'b' * 64
            activation.receipt_path(root).write_text(json.dumps(value));self.assertFalse(activation.ready(root, lineup(), index=index))
            adapter.write_bytes(b'core without the dormant feature');self.receipt(root, adapter, index)
            self.assertFalse(activation.ready(root, lineup(), index=index))

    def test_approved_publication_is_separate_from_rf_map_and_snapshots_the_session(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder);self.receipt(root, adapter, index)
            transport = root / 'jellyfin/jellyfin-channel-map.tsv';transport.write_bytes(b'original transport map')
            numbers.save(root, custom(), lineup());path = activation.publish(root, lineup(), index=index)
            session = root / 'linuxfs/sessions/new-session'
            settings = activation.session_configuration(session, root, lineup(), index=index)
            self.assertTrue(settings['enabled']);self.assertEqual(settings['environment'], {'OPENTE3_CHANNEL_NUMBER_ADAPTER': '1'})
            snapshot = settings['binds'][0][0].read_bytes()
            self.assertEqual(snapshot, path.read_bytes());self.assertEqual(settings['binds'][0][1], activation.GUEST_TABLE)
            activation.publish(root, lineup(), numbers.preferences(), index=index)
            self.assertEqual(settings['binds'][0][0].read_bytes(), snapshot)
            self.assertEqual(transport.read_bytes(), b'original transport map')

    def test_one_validation_session_writes_no_ready_receipt_or_saved_preferences(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder);session = root / 'linuxfs/sessions/validation-1'
            candidate = numbers.Crosswalk(lineup(), custom())
            request = root / 'request.json';value = dict(version=1, session_id=session.name, host_tests_passed=True,
                adapter_sha256=activation.sha256(adapter), identity_digest=candidate.identity_digest,
                native_identity_digest=activation.native_identity_digest(lineup(), index),
                table_sha256=hashlib.sha256(candidate.wire()).hexdigest(), identity_snapshot_before_sha256='a' * 64)
            request.write_text(json.dumps(value))
            result = activation.validation_session_configuration(session, root, lineup(), custom(), request=request, index=index)
            self.assertTrue(result['validation_only']);self.assertEqual(result['binds'][0][0].read_bytes(), candidate.wire())
            self.assertFalse(activation.receipt_path(root).exists());self.assertFalse(numbers.settings_path(root).exists())
            self.assertFalse(activation.ready(root, lineup(), index=index))
            with self.assertRaises(ValueError):activation.validation_session_configuration(root / 'linuxfs/sessions/other', root, lineup(), custom(), request=request, index=index)
            (root / 'viewer-session.json').write_text(json.dumps(dict(running=True, session_id=session.name)))
            with self.assertRaises(ValueError):activation.validation_session_configuration(session, root, lineup(), custom(), request=request, index=index)

    def test_default_publication_needs_no_custom_approval(self):
        with tempfile.TemporaryDirectory() as folder:
            path = activation.publish(folder, lineup())
            self.assertEqual(path.read_bytes(), b'OPENTE3_CHANNEL_NUMBERS\t1\tdefault\n')

    def test_pending_validation_is_consumed_once_without_ordinary_approval(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder);pending, _ = self.pending_intent(root, adapter, index)
            session = root / 'linuxfs/sessions/prepared';session.mkdir()
            result = activation.consume_validation_request(session, root, lineup())
            self.assertTrue(result['consumed']);self.assertTrue(result['validation_only'])
            self.assertEqual(result['environment'], {'OPENTE3_CHANNEL_NUMBER_ADAPTER': '1'})
            self.assertEqual(result['binds'][0][1], activation.GUEST_TABLE)
            self.assertEqual(result['binds'][0][0].read_bytes(), numbers.Crosswalk(lineup(), custom()).wire())
            self.assertFalse(pending.exists())
            self.assertTrue((session / 'run/opente3-channel-number-validation-consumed.json').is_file())
            self.assertFalse(activation.receipt_path(root).exists());self.assertFalse(numbers.settings_path(root).exists())
            next_session = session.with_name('next-session');next_session.mkdir()
            self.assertIsNone(activation.consume_validation_request(next_session, root, lineup()))
            self.assertFalse((next_session / 'etc/opente3-channel-numbers.tsv').exists())

    def test_rejected_pending_validation_cannot_recur_on_the_next_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder);pending, _ = self.pending_intent(root, adapter, index)
            session = root / 'linuxfs/sessions/prepared';session.mkdir()
            adapter.write_bytes(adapter.read_bytes() + b'changed')
            with self.assertRaises(ValueError):activation.consume_validation_request(session, root, lineup())
            self.assertFalse(pending.exists())
            self.assertTrue((session / 'run/opente3-channel-number-validation-consumed.json').exists())
            self.assertFalse((session / 'etc/opente3-channel-numbers.tsv').exists())
            self.assertFalse(activation.receipt_path(root).exists());self.assertFalse(numbers.settings_path(root).exists())
            next_session = session.with_name('next-session');next_session.mkdir()
            self.assertIsNone(activation.consume_validation_request(next_session, root, lineup()))

    def test_pending_validation_requires_current_export_and_cannot_restage_same_session(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder);pending, intent = self.pending_intent(root, adapter, index)
            session = root / 'linuxfs/sessions/prepared';session.mkdir()
            # Byte-identical old/copied exports are not the current owned export.
            intent['index_path'] = str(index.resolve());pending.write_text(json.dumps(intent))
            with self.assertRaises(ValueError):activation.consume_validation_request(session, root, lineup())
            self.assertFalse(pending.exists())
            pending.write_text(json.dumps(intent))
            with self.assertRaises(ValueError):activation.consume_validation_request(session, root, lineup())
            self.assertTrue(pending.exists())

    def test_pending_validation_rejects_unowned_or_running_session(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder);pending, _ = self.pending_intent(root, adapter, index)
            with self.assertRaises(ValueError):activation.consume_validation_request(root, root, lineup())
            self.assertTrue(pending.exists())
            current = root / 'linuxfs/sessions/completed-session'
            with self.assertRaises(ValueError):activation.consume_validation_request(current, root, lineup())
            self.assertFalse(pending.exists())
            self.assertFalse((current / 'etc/opente3-channel-numbers.tsv').exists())

    def test_pending_claim_never_renames_across_the_session_filesystem(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder);pending, _ = self.pending_intent(root, adapter, index)
            session = root / 'linuxfs/sessions/prepared';session.mkdir()
            owner = pending.stat();renames = [];original = Path.rename
            def same_filesystem_only(source, target):
                if source.parent != Path(target).parent:raise OSError(errno.EXDEV, 'Cross-device rename')
                renames.append((source, Path(target)));return original(source, target)
            with patch.object(Path, 'rename', same_filesystem_only):
                result = activation.consume_validation_request(session, root, lineup())
            self.assertTrue(result['consumed']);self.assertEqual(len(renames), 1)
            claim = pending.with_name('channel-number-validation-consumed-prepared.json')
            self.assertEqual(renames[0], (pending, claim));self.assertTrue(claim.is_file())
            evidence = session / 'run/opente3-channel-number-validation-consumed.json'
            self.assertEqual(evidence.read_bytes(), claim.read_bytes())
            self.assertEqual(evidence.stat().st_mode & 0o777, owner.st_mode & 0o777)
            if hasattr(os, 'getuid'):
                self.assertEqual((evidence.stat().st_uid, evidence.stat().st_gid), (owner.st_uid, owner.st_gid))

    def test_session_copy_failure_still_consumes_the_private_intent(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder);pending, _ = self.pending_intent(root, adapter, index)
            session = root / 'linuxfs/sessions/prepared';session.mkdir()
            with patch.object(activation, '_private_validation_evidence', side_effect=OSError(errno.ENOSPC, 'Copy failed')):
                with self.assertRaises(OSError):activation.consume_validation_request(session, root, lineup())
            self.assertFalse(pending.exists())
            self.assertTrue(pending.with_name('channel-number-validation-consumed-prepared.json').exists())
            self.assertFalse((session / 'etc/opente3-channel-numbers.tsv').exists())
            self.assertFalse(activation.receipt_path(root).exists());self.assertFalse(numbers.settings_path(root).exists())
            next_session = session.with_name('next-session');next_session.mkdir()
            self.assertIsNone(activation.consume_validation_request(next_session, root, lineup()))

    def test_oversized_intents_are_claimed_without_acceptance(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder);pending, _ = self.pending_intent(root, adapter, index)
            session = root / 'linuxfs/sessions/prepared';session.mkdir()
            pending.write_bytes(b'x' * (2 * 1024 * 1024 + 1))
            with self.assertRaises(ValueError):activation.consume_validation_request(session, root, lineup())
            self.assertFalse(pending.exists())
            self.assertTrue(pending.with_name('channel-number-validation-consumed-prepared.json').exists())
            self.assertFalse((session / 'run/opente3-channel-number-validation-consumed.json').exists())

    def test_symlink_intent_is_claimed_without_reading_its_target(self):
        with tempfile.TemporaryDirectory() as folder:
            root, adapter, index = self.setup_files(folder);pending, _ = self.pending_intent(root, adapter, index)
            session = root / 'linuxfs/sessions/prepared';session.mkdir()
            pending.unlink()
            try:pending.symlink_to(index)
            except (OSError, NotImplementedError):self.skipTest('Symlinks are unavailable on this host.')
            if not pending.is_symlink():self.skipTest('This host emulates symlinks as ordinary files.')
            with self.assertRaises(ValueError):activation.consume_validation_request(session, root, lineup())
            self.assertFalse(pending.is_symlink())
            self.assertTrue(pending.with_name('channel-number-validation-consumed-prepared.json').is_symlink())
            self.assertFalse((session / 'run/opente3-channel-number-validation-consumed.json').exists())


if __name__ == '__main__':unittest.main()
