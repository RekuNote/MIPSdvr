import json
import tempfile
import time
import unittest
from pathlib import Path

from unavailable_hides import unavailable_numbers

IDS = ['a' * 32, 'b' * 32, 'c' * 32]


class UnavailableNumbersTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.data = Path(self.folder.name)
        (self.data / 'jellyfin').mkdir()
        (self.data / 'jellyfin/jellyfin-channel-map.tsv').write_text(
            ''.join(f'{n} x {identity}\n' for n, identity in enumerate(IDS, 101)))

    def tearDown(self):
        self.folder.cleanup()

    def write(self, health=(), empty=()):
        (self.data / 'live-channel-health.json').write_text(json.dumps(
            {i: {'available': False, 'checked_at': time.time(), 'reason': 'probe'} for i in health}))
        (self.data / 'live-guide-empty.json').write_text(json.dumps(
            {'checked_at': time.time(), 'identities': list(empty)}))

    def test_some_dimmed_channels_are_hidden(self):
        self.write(health=[IDS[0]], empty=[IDS[1]])
        self.assertEqual(unavailable_numbers(self.data), {101, 102})

    def test_jellyfin_outage_never_hides_every_channel(self):
        # Jellyfin stopped: every channel unlisted -> the TiVo showed "No TV Channels (W15)".
        self.write(empty=IDS)
        self.assertEqual(unavailable_numbers(self.data), set())
        self.write(health=IDS[:2], empty=IDS[2:])
        self.assertEqual(unavailable_numbers(self.data), set())


if __name__ == '__main__':
    unittest.main()
