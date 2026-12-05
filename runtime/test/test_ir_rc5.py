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


# Release52 passive capture (sanitized mode2 runs, no identifiers): Down with
# toggle 0, and the lost Down 3 press whose pulse at run 10 was clipped to
# 400us with the following space shortened to one half-bit.
CAPTURED_DOWN_T0 = [(True,1900),(False,800),(True,1000),(False,750),(True,1000),
                    (False,1650),(True,1900),(False,1650),(True,1850),(False,850),
                    (True,950),(False,1700),(True,1850),(False,800),(True,950),
                    (False,850),(True,950),(False,1700),(True,950)]
CAPTURED_DOWN_CLIPPED = [(True,1900),(False,750),(True,1000),(False,800),(True,950),
                         (False,1700),(True,1850),(False,1700),(True,1850),(False,800),
                         (True,400),(False,800),(True,1900),(False,800),(True,950),
                         (False,800),(True,950),(False,1700),(True,950)]


class ClippedRc5Test(unittest.TestCase):
    def test_actual_frames_decode_as_captured(self):
        self.assertEqual(ir_input.rc5_frame(CAPTURED_DOWN_T0), (2641, 0))
        self.assertIsNone(ir_input.rc5_frame(CAPTURED_DOWN_CLIPPED))
        self.assertEqual(ir_input.raw_fingerprint(CAPTURED_DOWN_CLIPPED), 'raw:a10c912126734bee')

    def test_actual_clipped_frame_recovers_the_one_candidate(self):
        self.assertEqual(ir_input.rc5_clipped_frame(CAPTURED_DOWN_CLIPPED), (2641, 0))

    def test_valid_frames_are_never_repaired(self):
        for frame in (CAPTURED_DOWN_T0, OBSERVED_UP, OBSERVED_SELECT):
            self.assertIsNone(ir_input.rc5_clipped_frame(frame))

    def test_rejected_shapes(self):
        two = list(CAPTURED_DOWN_CLIPPED); two[14] = (True,400)
        first = [(True,400)] + CAPTURED_DOWN_CLIPPED[1:]
        last = CAPTURED_DOWN_CLIPPED[:-1] + [(True,400)]
        long_space = list(CAPTURED_DOWN_CLIPPED); long_space[11] = (False,1700)
        glitch = list(CAPTURED_DOWN_CLIPPED); glitch[10] = (True,250)
        wide = list(CAPTURED_DOWN_CLIPPED); wide[10] = (True,700)
        for frame in (two, first, last, long_space, glitch, wide, [], [(True,400)],
                      CAPTURED_DOWN_CLIPPED[:-2]):
            with self.subTest(frame=frame[:3]):
                self.assertIsNone(ir_input.rc5_clipped_frame(frame))

    def test_every_valid_frame_with_one_clipped_pair_has_one_decode(self):
        # Observed shape: a one-half-bit pulse followed by a two-half space
        # loses most of the pulse and one space half. The repair restores
        # exactly that, so it can only reproduce the frame it was cut from.
        for scan in (2640, 2641, 2645, 2646, 2647):
            for toggle in (0, 1):
                frame = encoded(scan, toggle)
                for at in range(1, len(frame)-2):
                    pulse, us = frame[at]; space = frame[at+1]
                    if not pulse or us != 889 or space[0] or space[1] != 1778:
                        continue
                    clipped = list(frame)
                    clipped[at] = (True, 400); clipped[at+1] = (False, 889)
                    with self.subTest(scan=scan, toggle=toggle, at=at):
                        self.assertEqual(ir_input.rc5_clipped_frame(clipped), (scan, toggle))


class ClippedRecoveryDispatchTest(unittest.TestCase):
    def setUp(self):
        self.loop = ir_input.InputLoop(None)
        self.row = dict(path='/dev/input/synthetic-ir', id='synthetic receiver', kind='rc')
        self.sent = []
        self.learned = []
        self.loop.remote = types.SimpleNamespace(connection=None, press=self.sent.append)
        self.loop.send_learning = lambda state,row,code: self.learned.append(code)
        self.loop.profile = {self.row['id']: {'scan:2640': 'UP', 'scan:2641': 'DOWN'}}
        self.state = None

    def raw(self, frame, when, decoded=None):
        fingerprint = ir_input.raw_fingerprint(frame)
        rc5 = ir_input.rc5_frame(frame)
        clipped = ir_input.rc5_clipped_frame(frame) if rc5 is None else None
        self.loop.raw_pending.append((when, when-.02, self.row, fingerprint, rc5, clipped))
        if decoded is not None:
            self.loop.decoded(self.row['path'], decoded)
        with patch.object(ir_input.time, 'monotonic', return_value=when+.16), \
                patch.object(ir_input, 'learning', return_value=self.state):
            self.loop.flush_raw(when+.16)

    def test_actual_lost_press_two_frames_send_one_down(self):
        self.raw(CAPTURED_DOWN_CLIPPED, 22.6643)
        self.raw(CAPTURED_DOWN_CLIPPED, 22.7771)
        self.assertEqual(self.sent, ['DOWN'])

    def test_held_clipped_frames_do_not_spam(self):
        for index in range(4):
            self.raw(CAPTURED_DOWN_CLIPPED, 10+index*.114)
        self.assertEqual(self.sent, ['DOWN'])

    def test_single_clipped_frame_sends_nothing(self):
        self.raw(CAPTURED_DOWN_CLIPPED, 10)
        self.assertEqual(self.sent, [])

    def test_frames_too_far_apart_send_nothing(self):
        self.raw(CAPTURED_DOWN_CLIPPED, 10)
        self.raw(CAPTURED_DOWN_CLIPPED, 10.3)
        self.assertEqual(self.sent, [])

    def test_frames_too_close_send_nothing(self):
        self.raw(CAPTURED_DOWN_CLIPPED, 10)
        self.raw(CAPTURED_DOWN_CLIPPED, 10.02)
        self.assertEqual(self.sent, [])

    def test_unlearned_scan_sends_nothing(self):
        del self.loop.profile[self.row['id']]['scan:2641']
        self.raw(CAPTURED_DOWN_CLIPPED, 10)
        self.raw(CAPTURED_DOWN_CLIPPED, 10.114)
        self.assertEqual(self.sent, [])

    def test_learning_never_accepts_a_repaired_frame(self):
        self.state = {'kind':'ir','nonce':'test'}
        self.raw(CAPTURED_DOWN_CLIPPED, 10)
        self.raw(CAPTURED_DOWN_CLIPPED, 10.114)
        self.assertEqual(self.sent, [])
        self.assertNotIn('scan:2641', self.learned)

    def test_learned_raw_binding_keeps_precedence(self):
        self.loop.profile[self.row['id']]['raw:a10c912126734bee'] = 'LEFT'
        self.raw(CAPTURED_DOWN_CLIPPED, 10)
        self.assertEqual(self.sent, ['LEFT'])

    def test_intervening_frame_resets_the_candidate(self):
        self.raw(CAPTURED_DOWN_CLIPPED, 10)
        self.raw(OBSERVED_UP, 10.114)
        self.raw(CAPTURED_DOWN_CLIPPED, 10.228)
        self.assertEqual(self.sent, ['UP'])

    def test_kernel_handled_frame_clears_the_candidate(self):
        self.raw(CAPTURED_DOWN_CLIPPED, 10)
        self.raw(CAPTURED_DOWN_CLIPPED, 10.114, decoded=10.12)
        self.assertEqual(self.sent, [])
        self.assertNotIn(self.row['path'], self.loop.clipped_frames)

    def test_receiver_discard_clears_the_candidate(self):
        self.raw(CAPTURED_DOWN_CLIPPED, 10)
        self.loop.devices[self.row['path']] = [91, self.row, set(), None, False, False]
        with patch.object(ir_input.fcntl, 'ioctl'), patch.object(ir_input.os, 'close'):
            self.loop.discard(self.row['path'])
        self.raw(CAPTURED_DOWN_CLIPPED, 10.114)
        self.assertEqual(self.sent, [])

    def test_kernel_press_then_recovered_repeats_is_one_press(self):
        with patch.object(ir_input.time, 'monotonic', return_value=10.0), \
                patch.object(ir_input, 'learning', return_value=None):
            self.assertTrue(self.loop.key(self.row, set(), 2641, 108, 1))
        self.raw(CAPTURED_DOWN_CLIPPED, 9.95)
        self.raw(CAPTURED_DOWN_CLIPPED, 10.064)
        self.assertEqual(self.sent, ['DOWN'])

    def test_strict_then_recovered_same_press_is_one_press(self):
        self.raw(CAPTURED_DOWN_T0, 10)
        self.raw(CAPTURED_DOWN_CLIPPED, 10.114)
        self.raw(CAPTURED_DOWN_CLIPPED, 10.228)
        self.assertEqual(self.sent, ['DOWN'])

    def test_recovered_press_then_opposite_toggle_press_is_two_presses(self):
        self.raw(CAPTURED_DOWN_CLIPPED, 10)
        self.raw(CAPTURED_DOWN_CLIPPED, 10.114)
        self.raw(encoded(2641, 1), 10.3)
        self.assertEqual(self.sent, ['DOWN', 'DOWN'])

    def test_actual_mode2_bytes_flow_through_recovery(self):
        wire = b''.join(struct.pack('I', (int(pulse)<<24)|duration)
                        for pulse,duration in CAPTURED_DOWN_CLIPPED) + struct.pack('I', (3<<24)|25000)
        for when in (22.6643, 22.7771):
            with patch.object(ir_input.os, 'read', return_value=wire):
                self.loop.read_raw([91, self.row, [], when-.02], when)
            with patch.object(ir_input.time, 'monotonic', return_value=when+.16), \
                    patch.object(ir_input, 'learning', return_value=None):
                self.loop.flush_raw(when+.16)
        self.assertEqual(self.sent, ['DOWN'])


class HoldIdentityTest(unittest.TestCase):
    def test_scan_and_rc5_are_one_button(self):
        self.assertTrue(ir_input.same_button('scan:2641', 'rc5:2641:0'))
        self.assertTrue(ir_input.same_button('rc5:2641:1', 'scan:2641'))
        self.assertFalse(ir_input.same_button('rc5:2641:0', 'rc5:2641:1'))
        self.assertFalse(ir_input.same_button('scan:2641', 'rc5:2640:0'))
        self.assertFalse(ir_input.same_button('raw:a10c912126734bee', 'rc5:2641:0'))
        self.assertFalse(ir_input.same_button('key:108', 'scan:108'))


if __name__ == '__main__':
    unittest.main()
