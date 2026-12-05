import unittest

from ir_input import every_decoder


class EveryDecoderTest(unittest.TestCase):
    def test_lists_each_decoder_with_plus_and_skips_lirc(self):
        # Linux 6.12 rejects "all"; RC-6 only (the eHome default) ignored TiVo/NEC remotes while binding.
        listing = 'rc-5 nec [rc-6] jvc sony rc-5-sz sanyo sharp mce_kbd xmp imon [lirc]\n'
        self.assertEqual(every_decoder(listing),
                         '+rc-5 +nec +rc-6 +jvc +sony +rc-5-sz +sanyo +sharp +mce_kbd +xmp +imon')

    def test_receiver_without_decoders(self):
        self.assertEqual(every_decoder('[lirc]'), '')


class HoldStateTest(unittest.TestCase):
    def frames(self, times, code='scan:1'):
        from types import SimpleNamespace
        from ir_input import InputLoop
        loop = SimpleNamespace(holds={})
        return [InputLoop.hold_state(loop, '/dev/input/event1', code, t) for t in times]

    def test_spamming_remote_tap_is_one_press(self):
        # A ~0.4 s tap on a remote resending its code every 45 ms.
        actions = self.frames([i * 0.045 for i in range(9)])
        self.assertEqual([a for a in actions if a], ['press'])

    def test_long_hold_repeats_after_delay_at_bounded_rate(self):
        actions = self.frames([i * 0.05 for i in range(41)])  # held 2 s
        self.assertEqual(actions[0], 'press')
        repeats = [i * 0.05 for i, a in enumerate(actions) if a == 'repeat']
        self.assertGreaterEqual(repeats[0], 0.6)
        self.assertTrue(all(b - a >= 0.2 - 1e-9 for a, b in zip(repeats, repeats[1:])))
        self.assertLessEqual(len(repeats), 8)

    def test_separate_presses_and_different_buttons(self):
        self.assertEqual(self.frames([0, 0.05, 0.5]), ['press', None, 'press'])
        from types import SimpleNamespace
        from ir_input import InputLoop
        loop = SimpleNamespace(holds={})
        self.assertEqual(InputLoop.hold_state(loop, 'p', 'scan:1', 0), 'press')
        self.assertEqual(InputLoop.hold_state(loop, 'p', 'scan:2', 0.05), 'press')


if __name__ == '__main__':
    unittest.main()
