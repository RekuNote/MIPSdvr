"""Synthetic receiver packets; no input devices or firmware sockets are used."""
import types
import unittest
from unittest.mock import patch

import ir_input


class ReceiverFallbackTest(unittest.TestCase):
    def receive(self, events, mappings, decoded=()):
        loop = ir_input.InputLoop(None)
        row = dict(path='/dev/input/synthetic-ir', id='synthetic receiver', kind='rc')
        clock = [10.0]
        sent = []
        loop.remote = types.SimpleNamespace(connection=None, press=sent.append)
        loop.last_scan = clock[0]
        loop.devices = {row['path']: [91, row, set(), None, False, False]}
        loop.profile = {row['id']: mappings}
        loop.raw_pending = [(10.0, 9.99, row, 'raw:known-frame')]
        for seen in decoded:
            loop.decoded(row['path'], seen)
        packet = b''.join(ir_input.EVENT.pack(0, 0, *event) for event in events)
        rounds = [0]

        def selected(*args):
            rounds[0] += 1
            if rounds[0] == 1:
                return [91], [], []
            if rounds[0] == 2:
                clock[0] = 10.2
                return [], [], []
            raise StopIteration

        with patch.object(ir_input.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(ir_input.select, 'select', side_effect=selected), \
                patch.object(ir_input.os, 'read', return_value=packet), \
                patch.object(ir_input, 'learning', return_value=None):
            with self.assertRaises(StopIteration):
                loop.run()
        return sent

    def test_unbound_scan_does_not_swallow_bound_raw_frame(self):
        self.assertEqual(self.receive([(4, 4, 777), (0, 0, 0)],
                                     {'raw:known-frame': 'UP'}), ['UP'])

    def test_unbound_key_does_not_swallow_bound_raw_frame(self):
        self.assertEqual(self.receive([(4, 4, 777), (1, 600, 1), (0, 0, 0)],
                                     {'raw:known-frame': 'UP'}), ['UP'])

    def test_prior_key_release_does_not_swallow_bound_raw_frame(self):
        self.assertEqual(self.receive([(1, 103, 0), (0, 0, 0)],
                                     {'raw:known-frame': 'UP'}), ['UP'])

    def test_bound_scan_and_raw_frame_send_one_command(self):
        self.assertEqual(self.receive([(4, 4, 777), (0, 0, 0)],
                                     {'scan:777': 'UP', 'raw:known-frame': 'UP'}), ['UP'])

    def test_default_key_and_raw_frame_send_one_command(self):
        self.assertEqual(self.receive([(4, 4, 777), (1, 103, 1), (0, 0, 0)],
                                     {'raw:known-frame': 'UP'}), ['UP'])

    def test_later_unrelated_decode_does_not_consume_pending_frame(self):
        self.assertEqual(self.receive([(0, 0, 0)], {'raw:known-frame': 'UP'},
                                     decoded=[10.1]), ['UP'])

    def test_matching_decode_remains_correlated_after_a_later_decode(self):
        self.assertEqual(self.receive([(0, 0, 0)], {'raw:known-frame': 'UP'},
                                     decoded=[10.01, 10.1]), [])

    def test_unbound_decoder_noise_does_not_break_raw_hold(self):
        loop = ir_input.InputLoop(None)
        row = dict(path='/dev/input/synthetic-ir', id='synthetic receiver', kind='rc')
        sent = []
        loop.remote = types.SimpleNamespace(press=sent.append)
        loop.profile = {row['id']: {'raw:known-frame': 'UP'}}
        with patch.object(ir_input.time, 'monotonic', side_effect=[10, 10.1, 10.15, 10.2]), \
                patch.object(ir_input, 'learning', return_value=None):
            self.assertTrue(loop.key(row, set(), None, 0, 1, 'raw:known-frame'))
            self.assertFalse(loop.key(row, set(), 777, 600, 1))
            self.assertTrue(loop.key(row, set(), None, 0, 1, 'raw:known-frame'))
        self.assertEqual(sent, ['UP'])

    def test_decode_history_is_bounded_during_a_long_hold(self):
        loop = ir_input.InputLoop(None)
        for index in range(1000):
            loop.decoded('receiver', index / 1000)
        self.assertLessEqual(len(loop.last_decoded['receiver']), 32)


if __name__ == '__main__':
    unittest.main()
