"""Desktop Now Playing follows native playback across provider/session changes."""
import hashlib
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
from desktop_media import Media


class NowPlayingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='desktop-now-playing-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / 'jellyfin').mkdir()
        (self.root / 'viewer-session.json').write_text(json.dumps({
            'session_id': 'current-session', 'running': True,
        }))
        self.media = Media(self.root / 'metadata.json')
        self.media.source = Mock(side_effect=AssertionError('Unexpected provider query'))
        self.activity = {'watching': {
            'available': True, 'active': True, 'kind': 'LIVE_TV',
            'title': 'Native programme', 'channel': 'BBC News', 'channel_number': '33',
        }}

    def marker(self, session='current-session', kind='vod'):
        (self.root / 'jellyfin/current-media.json').write_text(json.dumps({
            'session': session, 'kind': kind, 'id': 'a' * 32,
        }))

    def test_live_tv_uses_native_channel_after_reboot_with_old_vod_marker(self):
        self.marker(session='previous-session')
        result = self.media.now_playing(self.root, self.activity)
        self.assertEqual(result['kind'], 'live')
        self.assertEqual(result['item']['title'], 'BBC News')
        self.assertEqual(result['item']['channel_number'], '33')
        self.assertEqual(result['item']['id'], '')
        self.media.source.assert_not_called()

    def test_native_live_playback_does_not_require_a_provider_marker(self):
        result = self.media.now_playing(self.root, self.activity)
        self.assertEqual(result['item']['channel'], 'BBC News')
        self.media.source.assert_not_called()

    def test_live_tv_replaces_a_same_session_vod_marker(self):
        self.marker()
        result = self.media.now_playing(self.root, self.activity)
        self.assertEqual(result['item']['title'], 'BBC News')
        self.assertEqual(result['kind'], 'live')

    def test_native_recording_does_not_reuse_an_unrelated_vod_identity(self):
        self.marker()
        self.activity['watching'].update(kind='RECORDING', title='Recorded programme')
        result = self.media.now_playing(self.root, self.activity)
        self.assertEqual(result['item']['title'], 'Recorded programme')
        self.assertEqual(result['item']['id'], '')
        self.media.source.assert_not_called()

    def test_inactive_or_unavailable_native_output_clears_a_provider_marker(self):
        self.marker(kind='live')
        for field in ('active', 'available'):
            with self.subTest(field=field):
                watching = {**self.activity['watching'], field: False}
                result = self.media.now_playing(self.root, {'watching': watching})
                self.assertIsNone(result['item'])
        self.assertIsNone(self.media.now_playing(self.root, {'pending': True})['item'])

    def test_current_vod_keeps_its_provider_metadata_and_actions(self):
        self.marker()
        self.activity['watching'].update(kind='IP_STREAM')
        client = SimpleNamespace(get=Mock(return_value={
            'Id': 'a' * 32, 'Name': 'Current film', 'Type': 'Movie', 'Container': 'mp4',
        }), user_id='fixture')
        source = SimpleNamespace(client_for=lambda identity: client, sources=[])
        self.media.source = Mock(return_value=source)
        result = self.media.now_playing(self.root, self.activity)
        self.assertEqual(result['item']['title'], 'Current film')
        self.assertTrue(result['item']['stream_url'])
        self.assertEqual(result['kind'], 'vod')
        client.get.assert_called_once_with('Users/fixture/Items/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa')

    def test_callers_without_native_activity_keep_the_session_guard(self):
        self.marker(session='previous-session')
        self.assertIsNone(self.media.now_playing(self.root)['item'])
        self.media.source.assert_not_called()

    def test_paired_api_passes_the_current_native_snapshot_and_data_root(self):
        from desktop_api import Service
        status = SimpleNamespace(status=Mock(return_value=self.activity))
        service = Service(self.root / 'state', self.root, media=self.media,
                          pc_libraries=object(), activity=status)
        bearer = 'now-playing-test-bearer'
        service.pairing.clients[hashlib.sha256(bearer.encode()).hexdigest()] = {}
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
            connection.request('GET', '/v1/now-playing')
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 401)
            status.status.assert_not_called()
            connection.request('GET', '/v1/now-playing', headers={'Authorization': 'Bearer ' + bearer})
            response = connection.getresponse()
            value = json.loads(response.read())
            connection.close()
            self.assertEqual(response.status, 200)
            self.assertEqual(value['item']['title'], 'BBC News')
            self.assertEqual(value['item']['channel_number'], '33')
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
            service.pool.shutdown(wait=False, cancel_futures=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
