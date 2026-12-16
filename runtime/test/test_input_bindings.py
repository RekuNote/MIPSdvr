import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import input_bindings


class InputBindingsTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.old = os.environ.get('OPENTE3_TRANSLATION_DATA')
        os.environ['OPENTE3_TRANSLATION_DATA'] = self.folder.name
        self.path = Path(self.folder.name) / 'input-bindings.json'

    def tearDown(self):
        if self.old is None:
            os.environ.pop('OPENTE3_TRANSLATION_DATA', None)
        else:
            os.environ['OPENTE3_TRANSLATION_DATA'] = self.old
        self.folder.cleanup()

    def finish(self, kind, draft, receiver=None):
        # Same merge as HostMenu.finish(save=True).
        current = input_bindings.read(strict=True)
        if kind == 'keyboard':
            current['keyboard'] = draft
        else:
            current.setdefault('ir', {})[receiver] = draft
        input_bindings.save(current)

    def test_ir_setup_keeps_keyboard_and_back(self):
        self.finish('keyboard', {'113': 'UP'})
        self.finish('ir', {'scan:1': 'SELECT'}, receiver='0471:0815:eHome')
        self.assertEqual(input_bindings.read(), {
            'keyboard': {'113': 'UP'}, 'ir': {'0471:0815:eHome': {'scan:1': 'SELECT'}}})
        self.finish('keyboard', {'119': 'DOWN'})
        self.assertEqual(input_bindings.read()['ir'], {'0471:0815:eHome': {'scan:1': 'SELECT'}})

    def test_unreadable_file_is_not_treated_as_empty(self):
        self.path.write_text('{not json')
        with self.assertRaises(ValueError):
            input_bindings.read(strict=True)
        self.assertEqual(input_bindings.read(), {})  # lenient readers still fall back

    def learning_state(self, expires=102, age=0):
        path = Path(self.folder.name) / 'input-learning.json'
        state = {'kind': 'ir', 'nonce': 'test', 'expires': expires}
        path.write_text(json.dumps(state))
        os.utime(path, (10000 - age, 10000 - age))
        return state

    @patch('input_bindings.time.time', return_value=10000)
    @patch('input_bindings.time.monotonic', return_value=100)
    def test_current_learning_lease_is_active(self, *_):
        state = self.learning_state(age=1)
        self.assertEqual(input_bindings.learning(), state)

    @patch('input_bindings.time.time', return_value=10000)
    @patch('input_bindings.time.monotonic', return_value=100)
    def test_learning_from_previous_boot_is_inactive(self, *_):
        # The previous boot's monotonic deadline is in this boot's future.
        self.learning_state(expires=5900, age=1000)
        self.assertIsNone(input_bindings.learning())

    @patch('input_bindings.time.time', return_value=10000)
    @patch('input_bindings.time.monotonic', return_value=100)
    def test_expired_learning_lease_is_inactive(self, *_):
        self.learning_state(expires=99)
        self.assertIsNone(input_bindings.learning())

    @patch('input_bindings.time.time', return_value=10000)
    @patch('input_bindings.time.monotonic', return_value=100)
    def test_future_file_timestamp_is_inactive(self, *_):
        self.learning_state(age=-1000)
        self.assertIsNone(input_bindings.learning())

    def test_invalid_learning_state_is_inactive(self):
        path = Path(self.folder.name) / 'input-learning.json'
        for value in ('[]', '{invalid', '{"expires":"bad"}'):
            with self.subTest(value=value):
                path.write_text(value)
                self.assertIsNone(input_bindings.learning())

    @unittest.skipIf(sys.platform == 'win32', 'POSIX permissions')
    def test_save_keeps_existing_mode(self):
        self.path.write_text(json.dumps({'keyboard': {}}))
        self.path.chmod(0o644)
        input_bindings.save({'keyboard': {'1': 'UP'}})
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o644)


if __name__ == '__main__':
    unittest.main()
