"""Original resource preservation and staged native-settings editor checks."""
from pathlib import Path
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import channel_number_resources as resources
import channel_number_editor as editor
from parse_brf import parse
from test_channel_numbers import lineup, identity
import channel_number_menu as menus


class Editor(unittest.TestCase):
    def test_default_mode_can_save_a_custom_draft_without_activating_it(self):
        with tempfile.TemporaryDirectory() as folder:
            menu = editor.ChannelNumberEditor(folder, lineup())
            menu.set_number(identity(1), '601')
            result = menu.save()
            self.assertEqual(result['mode'], 'default')
            self.assertEqual(result['overrides'][identity(1)], (601, 0))
            self.assertEqual(menu.baseline.by_id[identity(1)].native_number, (33, 0))

    def test_custom_activation_remains_blocked_until_native_readiness_is_proven(self):
        with tempfile.TemporaryDirectory() as folder:
            menu = editor.ChannelNumberEditor(folder, lineup())
            with self.assertRaises(RuntimeError):menu.use_custom()
            menu.draft['mode'] = 'custom'
            with self.assertRaises(RuntimeError):menu.save()
            self.assertFalse(editor.numbers.settings_path(folder).exists())

    def test_editor_can_swap_two_numbers_without_rebinding_identities(self):
        with tempfile.TemporaryDirectory() as folder:
            menu = editor.ChannelNumberEditor(folder, lineup(), activation_ready=lambda: True)
            with self.assertRaises(ValueError):menu.set_number(identity(1), '42')
            menu.set_number(identity(1), '42', swap=True);menu.use_custom();menu.save()
            self.assertEqual(menu.custom().tune((42, 0)), (33, 0))
            self.assertEqual(menu.custom().tune((33, 0)), (42, 0))
            menu.use_default();menu.save()
            self.assertEqual(editor.numbers.read(folder)['mode'], 'default')


class OriginalResource(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = os.environ.get('OPENTE3_TEST_FIRMWARE')
        if not root:raise unittest.SkipTest('Set OPENTE3_TEST_FIRMWARE to the read-only original firmware root.')
        cls.original = (Path(root) / resources.MENU).read_bytes()
        cls.setup_original = (Path(root) / resources.SETUP_MENU).read_bytes()

    def test_channel_number_item_uses_original_screen_and_preserves_all_other_records(self):
        original = parse(self.original)['records'];updated = resources.build(self.original);rows = parse(updated)['records']
        self.assertEqual(len(rows), len(original) + 3)
        raw = lambda data, row: data[row['offset']:row['offset'] + row['size']]
        for n, row in enumerate(original):
            if n not in resources.SHIFTED:
                index = n if n < resources.INSERT_AT else n + 3
                self.assertEqual(raw(self.original, row), raw(updated, rows[index]))
        self.assertIn(b'Channel Numbers', updated)
        self.assertIn(resources.EVENT.encode(), updated)
        self.assertEqual(rows[resources.INSERT_AT + 2]['type_id'], 198)
        self.assertTrue(bytes.fromhex(rows[22]['value']['payload_hex']).endswith(bytes([3, 14, 17, 20])))

    def test_unrecognized_resource_is_rejected(self):
        with self.assertRaises(ValueError):resources.build(self.original + b'\0')

    def test_custom_heading_is_blank_and_real_wifi_resource_restored_on_departure(self):
        from library_list_resources import prepare, RESOURCE
        firmware = Path(os.environ['OPENTE3_TEST_FIRMWARE'])
        original = (firmware / RESOURCE).read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder);session = data / 'linuxfs/sessions/heading-fixture'
            session.mkdir(parents=True)
            (data / 'viewer-session.json').write_text(json.dumps(dict(session_id=session.name)))
            with patch.dict(os.environ, {'OPENTIVO_LIVE_INSTALLER':'0'}):copy = prepare(session, firmware)
            self.assertEqual(copy.read_bytes(), original)
            menu = menus.ChannelNumberMenu(data, firmware, lambda:None, entries=lineup())
            self.assertNotIn(b'Name (SSID)', copy.read_bytes())
            self.assertNotIn(b'Security', copy.read_bytes())
            self.assertEqual((firmware / RESOURCE).read_bytes(), original)
            menu.channels()
            self.assertEqual(menu.native_action(2, 0, -1, 'back'), 'stay')
            self.assertEqual(menu.title, 'Channel Numbers')
            self.assertEqual(copy.read_bytes(), original)
            menu.close();self.assertEqual(copy.read_bytes(), original)
        with self.assertRaises(ValueError):resources.build_setup(self.setup_original + b'\0')

    def test_actual_tuner_channel_settings_retains_conditional_rows_and_adds_its_own_action(self):
        original = parse(self.setup_original)['records']
        updated = resources.build_setup(self.setup_original);rows = parse(updated)['records']
        self.assertEqual(len(rows), len(original) + 3)
        raw = lambda data, row: data[row['offset']:row['offset'] + row['size']]
        for n, row in enumerate(original):
            if n not in resources.SETUP_SHIFTED:
                index = n if n < resources.SETUP_INSERT_AT else n + 3
                self.assertEqual(raw(self.setup_original, row), raw(updated, rows[index]))
        self.assertIn(b'Channel Scan', updated);self.assertIn(b'Add & Manage Apps', updated)
        self.assertIn(b'Channel Numbers', updated);self.assertIn(resources.SETUP_EVENT.encode(), updated)
        self.assertTrue(bytes.fromhex(rows[40]['value']['payload_hex']).endswith(bytes([9, 14, 17, 20, 23, 26, 29, 32, 35, 38])))


class NativeMenu(unittest.TestCase):
    def make(self, folder):
        return menus.ChannelNumberMenu(folder, folder, lambda: None, entries=lineup())

    def select(self, menu, text):
        revision, _, _, rows = menu.native_snapshot()
        index = next(index for index, row in enumerate(rows) if row['text'] == text)
        return menu.native_action(2, revision, index, 'select')

    def test_all_editor_subpages_stay_on_the_original_native_list(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(menus.ServerMenu, 'reopen', side_effect=AssertionError('No navigation replay')):
            menu = self.make(folder)
            self.assertEqual(self.select(menu, 'Edit Custom Channel List'), 'stay')
            self.assertEqual(self.select(menu, '33  BBC News'), 'stay')
            self.assertEqual(self.select(menu, 'Edit Main Number'), 'stay')
            self.assertEqual(self.select(menu, 'Hundreds: 0'), 'stay')
            self.assertEqual(self.select(menu, '6'), 'stay')
            self.assertEqual(self.select(menu, 'Done: 633'), 'stay')
            self.assertEqual(self.select(menu, 'Use This Number'), 'stay')
            self.assertEqual(menu.editor.custom().by_id[identity(1)].display_number, (633, 0))
            self.assertEqual(menu.editor.baseline.by_id[identity(1)].native_number, (33, 0))
            self.assertEqual(self.select(menu, 'Back to Channel Numbers'), 'stay')
            self.assertEqual(self.select(menu, 'Save Changes'), 'stay')
            self.assertEqual(menus.numbers.read(folder)['mode'], 'default')
            self.assertEqual(self.select(menu, 'Done'), 'back')

    def test_custom_choice_does_not_enable_an_unvalidated_adapter(self):
        with tempfile.TemporaryDirectory() as folder:
            menu = self.make(folder)
            self.assertEqual(self.select(menu, 'Custom Channel Numbers'), 'stay')
            self.assertEqual(menu.editor.draft['mode'], 'default')
            self.assertIn('not ready', menu.message)

    def test_custom_save_requests_one_normal_restart_and_preserves_original_lineup(self):
        with tempfile.TemporaryDirectory() as folder, patch('channel_number_activation.ready', return_value=True):
            restarts = []
            entries = lineup()
            menu = menus.ChannelNumberMenu(folder, folder, lambda: restarts.append('restart'),
                entries=entries, activation_ready=lambda: True)
            menu.editor.set_number(identity(1), '601')
            self.assertEqual(self.select(menu, 'Custom Channel Numbers'), 'stay')
            self.assertEqual(self.select(menu, 'Save Changes'), 'stay')
            self.assertEqual(restarts, ['restart'])
            self.assertEqual(menu.title, 'Applying Channel Numbers')
            self.assertEqual(menus.numbers.read(folder)['mode'], 'custom')
            self.assertEqual(entries, lineup())
            wire = (Path(folder) / 'jellyfin/custom-channel-numbers.tsv').read_bytes()
            self.assertIn(b'33\t0\t601\t0\t', wire)
            self.assertFalse((Path(folder) / 'jellyfin/jellyfin-channel-map.tsv').exists())

    def test_stale_page_selection_cannot_edit_a_different_channel(self):
        with tempfile.TemporaryDirectory() as folder:
            menu = self.make(folder);revision = menu.native_snapshot()[0]
            menu.channels();menu.native_snapshot()
            self.assertEqual(menu.native_action(2, revision, 0, 'select'), 'stay')
            self.assertIsNone(menu.edit_id)

    def test_back_from_a_subpage_stays_and_back_from_root_uses_native_back(self):
        with tempfile.TemporaryDirectory() as folder:
            menu = self.make(folder);menu.channels()
            self.assertEqual(menu.native_action(2, 0, -1, 'back'), 'stay')
            self.assertEqual(menu.title, 'Channel Numbers')
            self.assertEqual(menu.native_action(2, 0, -1, 'back'), 'back')


if __name__ == '__main__':unittest.main()
