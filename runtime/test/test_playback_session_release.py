"""Jellyfin-compatible playback sessions are closed when transports end."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from jellyfin_media import report_playback_stopped


class FakeClient:
    def __init__(self):
        self.calls = []

    def post(self, path, payload):
        self.calls.append((path, payload))


class PlaybackSessionReleaseTests(unittest.TestCase):
    def test_stopped_report_contains_session_position_and_source(self):
        client = FakeClient()
        self.assertTrue(report_playback_stopped(client, 'item-id', 'session-id',
                                                'source-id', 1234, 'live-id'))
        self.assertEqual(client.calls, [(
            'Sessions/Playing/Stopped',
            {'ItemId': 'item-id', 'PlaySessionId': 'session-id',
             'MediaSourceId': 'source-id', 'LiveStreamId': 'live-id',
             'PositionTicks': 12340000, 'IsPaused': False, 'IsMuted': False})])

    def test_missing_session_or_failing_server_is_best_effort(self):
        client = FakeClient()
        self.assertFalse(report_playback_stopped(client, 'item-id', None))

        class Broken(FakeClient):
            def post(self, path, payload):
                raise OSError('server went away')

        self.assertFalse(report_playback_stopped(Broken(), 'item-id', 'session-id'))


if __name__ == '__main__':
    unittest.main()
