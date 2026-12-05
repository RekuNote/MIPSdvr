import json
import tempfile
import unittest
from pathlib import Path

from desktop_media import playing_channel, tune_live


class FakeTiVo:
    """Live TV restarts the last channel; number keys switch the stream."""
    def __init__(self, last='12', lose_first_digits=False, never=False):
        self.now = 0.0; self.channel = None; self.changed = 0.0; self.last = last
        self.presses = []; self.lose = lose_first_digits; self.never = never

    def sleep(self, seconds): self.now += seconds
    def clock(self): return self.now
    def wall(self): return 1000.0 + self.now
    def playing(self): return self.channel, self.changed

    def press(self, keys):
        self.presses.append(keys)
        if keys == ['LIVETV']:
            self.channel, self.changed = self.last, self.wall() + 2
        elif not self.never:
            if self.lose:
                self.lose = False
                return
            self.channel = ''.join(k[3:] for k in keys if k.startswith('NUM'))
            self.changed = self.wall() + 1

    def tune(self, channel):
        return tune_live(channel, press=self.press, playing=self.playing,
                         sleep=self.sleep, clock=self.clock, now=self.wall)


class TuneLiveTest(unittest.TestCase):
    def test_waits_for_live_tv_then_types_number(self):
        tivo = FakeTiVo()
        self.assertTrue(tivo.tune('16'))
        self.assertEqual(tivo.presses, [['LIVETV'], ['NUM1', 'NUM6', 'ENTER']])

    def test_already_on_channel(self):
        tivo = FakeTiVo(last='9')
        self.assertTrue(tivo.tune('9'))
        self.assertEqual(tivo.presses, [['LIVETV']])

    def test_retries_when_digits_are_lost(self):
        tivo = FakeTiVo(lose_first_digits=True)
        self.assertTrue(tivo.tune('16'))

    def test_reports_failure(self):
        with self.assertRaises(ValueError):
            FakeTiVo(never=True).tune('16')

    def test_rejects_subchannels_it_cannot_type(self):
        with self.assertRaises(ValueError):
            FakeTiVo().tune('9.2')


class PlayingChannelTest(unittest.TestCase):
    def test_reads_session_live_channel(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            (data / 'viewer-session.json').write_text(json.dumps({'session_id': 's1'}))
            run = data / 'linuxfs/sessions/s1/run'; run.mkdir(parents=True)
            (run / 'opente3-live-channel').write_text('16 0 ' + 'a' * 32 + '\n')
            self.assertEqual(playing_channel(data)[0], '16')


if __name__ == '__main__':
    unittest.main()
