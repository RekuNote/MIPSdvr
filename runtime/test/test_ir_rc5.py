"""Sanitized passive eHome frames and strict RC5/raw fallback regressions."""
import types
import struct
import unittest
from unittest.mock import patch

import ir_input


# These are two actual LIRC mode2 pulse/space frames; no identifiers or secrets.
OBSERVED_SELECT = [(True,1900),(False,1650),(True,1900),(False,1650),
                   (True,1900),(False,1650),(True,1900),(False,800),
                   (True,950),(False,1700),(True,1850),(False,1700),
                   (True,950),(False,800),(True,950),(False,850),(True,950)]
OBSERVED_UP = [(True,1850),(False,800),(True,950),(False,850),(True,950),
               (False,1700),(True,1850),(False,1700),(True,1850),(False,800),
               (True,950),(False,1700),(True,1850),(False,850),(True,950),
               (False,850),(True,900),(False,850),(True,950)]


def encoded(scan, toggle):
    command, address = scan & 127, (scan >> 8) & 31
    bits = ((0 if command & 64 else 1) << 12) | (toggle << 11) | (address << 6) | (command & 63)
    halves = [True]
    for bit in range(12, -1, -1):
        halves.extend([False, True] if bits & (1 << bit) else [True, False])
    runs = []
    for pulse in halves:
        if runs and runs[-1][0] == pulse:
            runs[-1] = (pulse, runs[-1][1] + 889)
        else:
            runs.append((pulse, 889))
    if not runs[-1][0]:
        runs.pop()
    return runs


class Rc5DecodeTest(unittest.TestCase):
    def test_actual_select_frame(self):
        self.assertEqual(ir_input.rc5_frame(OBSERVED_SELECT), (2647, 1))

    def test_actual_up_frame_with_trailing_space_in_gap(self):
        self.assertEqual(ir_input.rc5_frame(OBSERVED_UP), (2640, 0))

    def test_both_toggles_keep_the_same_learned_scan(self):
        for scan in (0xA50, 0xA57, 0xA20, 0xA2F):
            for toggle in (0, 1):
                with self.subTest(scan=scan, toggle=toggle):
                    self.assertEqual(ir_input.rc5_frame(encoded(scan, toggle)), (scan, toggle))

    def test_bad_leader_and_unsupported_protocol_are_rejected(self):
        for frame in ([(False,889)] + OBSERVED_UP, [(True,9000)] + OBSERVED_UP[1:],
                      [(True,2667)] + OBSERVED_UP[1:], [], [(True,889)]):
            self.assertIsNone(ir_input.rc5_frame(frame))

    def test_truncation_and_invalid_manchester_are_rejected(self):
        self.assertIsNone(ir_input.rc5_frame(OBSERVED_SELECT[:-1]))
        self.assertIsNone(ir_input.rc5_frame(OBSERVED_UP[:-2]))
        malformed = encoded(2647, 1)
        malformed[2] = (malformed[1][0], malformed[2][1])
        self.assertIsNone(ir_input.rc5_frame(malformed))

    def test_raw_fingerprints_remain_compatible(self):
        self.assertEqual(ir_input.raw_fingerprint(OBSERVED_SELECT), 'raw:20be422968ca2cb9')
        self.assertEqual(ir_input.raw_fingerprint(OBSERVED_UP), 'raw:37a4e27432d1a179')


class Rc5FallbackTest(unittest.TestCase):
    def setUp(self):
        self.loop = ir_input.InputLoop(None)
        self.row = dict(path='/dev/input/synthetic-ir', id='synthetic receiver', kind='rc')
        self.sent = []
        self.loop.remote = types.SimpleNamespace(connection=None, press=self.sent.append)
        self.loop.profile = {self.row['id']: {'scan:2640': 'UP', 'scan:2647': 'SELECT'}}

    def raw(self, frame, when, decoded=None):
        fingerprint = ir_input.raw_fingerprint(frame)
        self.loop.raw_pending.append((when, when-.02, self.row, fingerprint, ir_input.rc5_frame(frame)))
        if decoded is not None:
            self.loop.decoded(self.row['path'], decoded)
        with patch.object(ir_input.time, 'monotonic', return_value=when+.16), \
                patch.object(ir_input, 'learning', return_value=None):
            self.loop.flush_raw(when+.16)

    def test_actual_unmatched_raw_frame_reuses_existing_scan(self):
        self.raw(OBSERVED_UP, 10)
        self.raw(OBSERVED_SELECT, 11)
        self.assertEqual(self.sent, ['UP', 'SELECT'])

    def test_opposite_toggle_is_a_new_press_without_a_quarter_second_gap(self):
        self.raw(encoded(2640, 0), 10)
        self.raw(encoded(2640, 1), 10.18)
        self.assertEqual(self.sent, ['UP', 'UP'])

    def test_same_toggle_repeats_only_after_hold_delay(self):
        for index in range(15):
            self.raw(encoded(2640, 0), 10+index*.1)
        # One press followed by bounded repeats, never one command per frame.
        self.assertGreaterEqual(len(self.sent), 3)
        self.assertLessEqual(len(self.sent), 5)
        self.assertEqual(set(self.sent), {'UP'})

    def test_existing_raw_binding_has_precedence(self):
        self.loop.profile[self.row['id']][ir_input.raw_fingerprint(OBSERVED_UP)] = 'LEFT'
        self.raw(OBSERVED_UP, 10)
        self.assertEqual(self.sent, ['LEFT'])

    def test_valid_but_unlearned_scan_sends_nothing(self):
        self.raw(encoded(0x1234, 0), 10)
        self.assertEqual(self.sent, [])

    def test_kernel_handled_frame_is_not_sent_again(self):
        self.raw(OBSERVED_UP, 10, decoded=10.01)
        self.assertEqual(self.sent, [])

    def test_actual_mode2_bytes_flow_through_the_receiver_and_fallback(self):
        for end in ((0,25000), (3,25000)):
            with self.subTest(end=end):
                wire = b''.join(struct.pack('I', (int(pulse)<<24)|duration)
                                for pulse,duration in OBSERVED_UP)
                wire += struct.pack('I', (end[0]<<24)|end[1])
                with patch.object(ir_input.os, 'read', return_value=wire):
                    self.loop.read_raw([91, self.row, [], 0], 10)
                with patch.object(ir_input.time, 'monotonic', return_value=10.16), \
                        patch.object(ir_input, 'learning', return_value=None):
                    self.loop.flush_raw(10.16)
                self.assertEqual(self.sent, ['UP'])
                self.loop.holds.clear()
                self.sent.clear()

    def test_non_rc5_legacy_raw_binding_still_works(self):
        frame = [(True,450),(False,650),(True,450),(False,650),
                 (True,450),(False,650),(True,450)]
        self.assertIsNone(ir_input.rc5_frame(frame))
        self.loop.profile[self.row['id']][ir_input.raw_fingerprint(frame)] = 'PLAY'
        self.raw(frame, 10)
        self.assertEqual(self.sent, ['PLAY'])

    def test_learning_uses_stable_scan_without_a_virtual_toggle_binding(self):
        learned = []
        self.loop.send_learning = lambda state,row,code: learned.append(code)
        self.loop.raw_pending.append((10,9.98,self.row,ir_input.raw_fingerprint(OBSERVED_UP),
                                      ir_input.rc5_frame(OBSERVED_UP)))
        with patch.object(ir_input.time, 'monotonic', return_value=10.16), \
                patch.object(ir_input, 'learning', return_value={'kind':'ir','nonce':'test'}):
            self.loop.flush_raw(10.16)
        self.assertEqual(learned, ['scan:2640'])
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
