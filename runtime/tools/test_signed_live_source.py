import base64
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

import signed_live_source as subject


def stream(identity='0123456789abcdef01234567', *, expiry=None, host='ipv4.pluto.tv'):
    payload = base64.urlsafe_b64encode(json.dumps({'exp': expiry or int(time.time()) - 100}).encode()).decode().rstrip('=')
    return f'https://{host}/v1/stitch/embed/hls/channel/{identity}/master.m3u8?jwt=head.{payload}.signature'


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.data = Path(self.temporary.name)
        self.server = 'https://owner.example/jellyfin'
        (self.data / 'live-source-feeds.private.json').write_text(json.dumps({'feeds': [
            {'server': self.server, 'playlist': 'https://configured.example/feed.m3u'}]}))
        subject._CACHE.clear()

    def tearDown(self):
        self.temporary.cleanup()

    def resolve(self, path, body, *, server=None):
        response = io.BytesIO(body.encode())
        with patch.object(subject, 'urlopen', return_value=response) as request, redirect_stdout(io.StringIO()):
            result = subject.refresh_source(path, server or self.server, data=self.data)
        return result, request.call_count

    def test_expired_stream_matches_channel_not_name(self):
        old = stream()
        fresh = stream(expiry=int(time.time()) + 3600)
        other = stream('fedcba9876543210fedcba98', expiry=int(time.time()) + 3600)
        result, requests = self.resolve(old, f'#EXTM3U\n#EXTINF:-1,A different label\n{fresh}\n{other}\n')
        self.assertEqual((result, requests), (fresh, 1))
        self.assertEqual(subject.channel_id(old), subject.channel_id(result))

    def test_short_link_supplies_the_same_channel(self):
        old = stream()
        link = 'https://links.example/plu-0123456789abcdef01234567.m3u8'
        fresh = stream(expiry=int(time.time()) + 3600)
        with patch.object(subject, 'follow_link', return_value=fresh) as follow:
            self.assertEqual(self.resolve(old, '#EXTM3U\n' + link + '\n'), (fresh, 1))
        self.assertEqual(follow.call_args.args[0], link)
        for wrong in (None, stream('fedcba9876543210fedcba98', expiry=int(time.time()) + 3600),
                      stream(expiry=int(time.time()) + 3600, host='attacker.example'), stream()):
            subject._CACHE.clear()
            with patch.object(subject, 'follow_link', return_value=wrong):
                self.assertEqual(self.resolve(old, link)[0], old)

    def test_unconfigured_server_does_not_fetch(self):
        old = stream()
        self.assertEqual(self.resolve(old, '', server='https://unrelated.example'), (old, 0))

    def test_fresh_stream_does_not_fetch(self):
        fresh = stream(expiry=int(time.time()) + 3600)
        self.assertEqual(self.resolve(fresh, ''), (fresh, 0))

    def test_rejects_wrong_channel_host_and_expiring_signature(self):
        old = stream()
        for invalid in (stream('fedcba9876543210fedcba98', expiry=int(time.time()) + 3600),
                        stream(expiry=int(time.time()) + 3600, host='attacker.example'),
                        stream(expiry=int(time.time()) + 60)):
            subject._CACHE.clear()
            self.assertEqual(self.resolve(old, invalid)[0], old)

    def test_ambiguous_channel_is_rejected(self):
        old = stream()
        a = stream(expiry=int(time.time()) + 3600)
        b = stream(expiry=int(time.time()) + 7200)
        self.assertEqual(self.resolve(old, a + '\n' + b)[0], old)

    def test_feed_download_is_shared(self):
        old = stream()
        fresh = stream(expiry=int(time.time()) + 3600)
        self.assertEqual(self.resolve(old, fresh)[0], fresh)
        self.assertEqual(self.resolve(old, 'not downloaded'), (fresh, 0))

    def test_curator_registers_only_its_server_and_preserves_other_servers(self):
        subject.remember_feeds('https://second.example', ['https://second-feed.example/list.m3u'], data=self.data)
        subject.remember_feeds(self.server, ['https://new-feed.example/list.m3u'], data=self.data)
        feeds=json.loads((self.data/'live-source-feeds.private.json').read_text())['feeds']
        self.assertEqual(len(feeds), 2)
        self.assertIn({'server':'https://second.example','playlist':'https://second-feed.example/list.m3u'}, feeds)
        self.assertIn({'server':self.server,'playlist':'https://new-feed.example/list.m3u'}, feeds)


class RegistrationTests(unittest.TestCase):
    def test_existing_sources_require_exact_configured_tuner_file(self):
        from curate_live_tv import register_sources
        with tempfile.TemporaryDirectory() as directory:
            folder=Path(directory)
            (folder/'sources.private.json').write_text(json.dumps({'sources':{
                'a':'https://first.example/list.m3u','b':'https://second.example/list.m3u'}}))
            client=Mock(url='https://owner.example')
            client.get.return_value={'TunerHosts':[
                {'Id':'a','Type':'m3u','Url':str((folder/'a.m3u').resolve())},
                {'Id':'b','Type':'m3u','Url':'https://changed.example/list.m3u'}]}
            with patch.object(subject,'remember_feeds') as register:
                self.assertEqual(register_sources(client,folder),1)
                register.assert_called_once_with(client.url,['https://first.example/list.m3u'])

    def test_missing_curator_state_does_not_query_server(self):
        from curate_live_tv import register_sources
        with tempfile.TemporaryDirectory() as directory:
            client=Mock(url='https://owner.example')
            self.assertEqual(register_sources(client,Path(directory)),0)
            client.get.assert_not_called()


if __name__ == '__main__':
    unittest.main()
