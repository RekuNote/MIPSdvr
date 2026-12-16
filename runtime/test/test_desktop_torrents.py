"""Desktop torrent control never bypasses pairing or local media ownership."""
import hashlib
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from desktop_torrents import Torrents, image_url
from torrents_catalog import Catalog
from torrents_setup import TorrentsError


class TorrentDesktopTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.media = Mock()
        self.api = Torrents(self.media, self.client)
        self.row = dict(key='radarr:10378', type='Movie', title='Big Buck Bunny',
                        poster='https://image.tmdb.org/t/p/w500/fixture.jpg',
                        path='/private/movie.mkv', link='http://private/?apikey=secret', apiKey='secret')

    def test_metadata_is_allowlisted_and_artwork_is_an_opaque_proxy(self):
        self.client.return_value = [self.row]
        row = self.api.get('search', query='Bunny')['items'][0]
        self.assertEqual(row['title'], 'Big Buck Bunny')
        self.assertEqual(row['art_url'], '/v1/torrents/art?key=radarr%3A10378')
        self.assertNotIn('secret', json.dumps(row))
        self.assertNotIn('private', json.dumps(row))
        self.assertNotIn('poster', row)

    def test_indexer_keys_and_urls_are_not_exposed(self):
        self.client.return_value = [dict(id='example', name='My indexer', apikey='secret', site='private')]
        self.assertEqual(self.api.get('indexers'), {'items': [dict(id='example', name='My indexer')]})

    def test_releases_show_peers_size_and_quality_without_download_links(self):
        self.client.return_value = dict(self.row, versions=[dict(id=0, name='BBB', size=400,
            seeders=5, leechers=2, quality='1080p', link='private')])
        value = self.api.get('releases', key='radarr:10378')
        self.assertEqual(value['versions'][0]['seeders'], 5)
        self.assertEqual(value['versions'][0]['leechers'], 2)
        self.assertNotIn('link', value['versions'][0])
        self.assertEqual(len(value['versions'][0]['selection']),64)

    def test_only_known_catalog_actions_and_strict_ids_are_forwarded(self):
        self.client.return_value = {'ok': True, 'token': 'secret'}
        self.assertEqual(self.api.post('download', dict(key='radarr:10378', id=0, selection='a'*64)), {'ok': True})
        for action in ('pause', 'resume', 'cancel'):
            self.assertEqual(self.api.post(action, {'id': 'a'*40}), {'ok': True})
        self.api.post('remove', {'key': 'sonarr:123'})
        for action, body in [('download', {'key':'radarr:1','id':True}),
                             ('download', {'key':'radarr:1','id':60}),
                             ('download', {'key':'radarr:1','id':0,'url':'http://bad'}),
                             ('pause', {'id':'/private/file'}), ('enable', {'on':True}),
                             ('remove', {'key':'radarr:1/../../etc'})]:
            with self.assertRaises(ValueError): self.api.post(action, body)

    def test_art_host_protocol_and_redirects_are_restricted(self):
        for url in ('http://image.tmdb.org/a', 'https://127.0.0.1/a',
                    'https://image.tmdb.org:444/a', 'https://key@image.tmdb.org/a',
                    'https://image.tmdb.org:bad/a',
                    'https://image.tmdb.org.attacker.example/a'):
            self.assertFalse(image_url(url))
        self.assertTrue(image_url(self.row['poster']))
        with self.assertRaises(KeyError): self.api.art('radarr:1')

    def test_finished_files_require_current_local_provider_match(self):
        self.client.return_value = [self.row]
        self.media.source.return_value = SimpleNamespace(sources=[])
        with patch('jellyfin_torrents.Torrents.local_item', return_value=None):
            self.assertEqual(self.api.get('files', key='radarr:10378')['items'], [])
        self.media.remember.assert_not_called()
        self.client.return_value = []
        with self.assertRaises(KeyError): self.api.files('radarr:10378')

    def test_finished_movie_uses_existing_account_scoped_stream(self):
        self.client.return_value = [self.row]
        self.media.remember.return_value = {'id':'b'*32, 'stream_url':'/v1/media/'+'b'*32+'/stream'}
        with patch('jellyfin_torrents.Torrents.local_item', return_value={'Id':'a'*32, 'Type':'Movie'}):
            result = self.api.files('radarr:10378')['items'][0]
        self.assertEqual(result['provider'], 'From Downloads')
        self.assertEqual(self.media.remember.call_args.args[0]['_server'], 'jellyfin.local')

    def test_finished_series_pages_only_local_episodes_and_filters_denied_items(self):
        self.client.return_value = [dict(self.row,key='sonarr:123',type='Series')]
        client=Mock(user_id='local-owner')
        source=SimpleNamespace(sources=[('jellyfin.local',SimpleNamespace(client=client))])
        self.media.source.return_value=source
        page=[dict(Id=f'{n:032x}',Type='Episode',ParentIndexNumber=1,IndexNumber=n) for n in range(200)]
        page[0]['CanPlay']=False
        client.get.side_effect=[{'Items':page,'TotalRecordCount':201},
                                {'Items':[dict(Id='f'*32,Type='Episode',PlayAccess='Denied')],'TotalRecordCount':201}]
        self.media.remember.side_effect=lambda item,**kw:dict(id=item['Id'],provider='')
        with patch('jellyfin_torrents.Torrents.local_item',return_value=dict(Id='a'*32,Type='Series')):
            result=self.api.files('sonarr:123')['items']
        self.assertEqual(len(result),199)
        self.assertEqual(client.get.call_count,2)
        self.assertEqual(client.get.call_args.kwargs['startIndex'],200)
        self.assertEqual(client.get.call_args.kwargs['parentId'],'a'*32)
        self.assertEqual(client.get.call_args.kwargs['userId'],'local-owner')

    def test_release_selection_rejects_reordered_versions_before_any_download(self):
        with tempfile.TemporaryDirectory() as root:
            engine=Mock()
            catalog=Catalog(SimpleNamespace(state=Path(root),service=lambda name:engine),start=False)
            catalog.title=lambda key:('radarr',{})
            catalog.releases=lambda key:None
            catalog.found['radarr:1']=(0,[dict(name='different release',size=0,indexer='a')])
            with self.assertRaises(TorrentsError):catalog.download('radarr:1',0,expected='0'*64)
            engine.rpc.assert_not_called()

    def test_pausing_cannot_operate_on_untracked_or_finished_transfers(self):
        with tempfile.TemporaryDirectory() as root:
            engine = Mock()
            catalog = Catalog(SimpleNamespace(state=Path(root), service=lambda name:engine), start=False)
            catalog.jobs = {'a'*40: {'done':False}, 'b'*40: {'done':True}}
            catalog.pause('a'*40)
            engine.rpc.assert_called_with('torrent-stop', ids=['a'*40])
            self.assertTrue(catalog.jobs['a'*40]['paused'])
            catalog.resume('a'*40)
            engine.rpc.assert_called_with('torrent-start', ids=['a'*40])
            self.assertFalse(catalog.jobs['a'*40]['paused'])
            for identity in ('b'*40, 'c'*40):
                with self.assertRaises(TorrentsError): catalog.pause(identity)


class PairedTorrentHttpTests(unittest.TestCase):
    def test_all_torrent_routes_require_pairing_and_cache_mutations_are_fresh(self):
        import desktop_api
        with tempfile.TemporaryDirectory() as root:
            service = desktop_api.Service(state=Path(root)/'state', data=Path(root)/'data', media=Mock(),
                version=lambda: {'version':'fixture'}, activity=Mock(), pc_libraries=Mock(), display=Mock())
            service.torrents = Mock()
            service.torrents.get.return_value = {'items':[]}
            service.torrents.post.return_value = {'ok':True}
            server = desktop_api.Server(('127.0.0.1',0), service.handler())
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            def request(method, path, token=False, body=None):
                headers = {'Content-Type':'application/json'}
                if token: headers['Authorization']='Bearer fixture'
                conn = http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
                try:
                    conn.request(method,path,None if body is None else json.dumps(body),headers)
                    response=conn.getresponse()
                    return response.status,json.loads(response.read())
                finally: conn.close()
            try:
                for route in ('status','search?q=Bunny','releases?key=radarr%3A10378','progress','finished','files?key=radarr%3A10378','art?key=radarr%3A10378'):
                    self.assertEqual(request('GET','/v1/torrents/'+route)[0],401)
                for action in ('download','pause','resume','cancel','remove'):
                    self.assertEqual(request('POST','/v1/torrents/'+action,body={})[0],401)
                service.torrents.get.assert_not_called()
                service.torrents.post.assert_not_called()
                service.pairing.clients[hashlib.sha256(b'fixture').hexdigest()]={}
                self.assertEqual(request('GET','/v1/torrents/progress',True)[0],200)
                self.assertEqual(request('POST','/v1/torrents/pause',True,{'id':'a'*40})[0],200)
                service.torrents.post.assert_called_once_with('pause',{'id':'a'*40})
                from torrents import TorrentsRequestError
                service.torrents.post.side_effect=TorrentsRequestError('The release list changed. Refresh and choose a version again.')
                code,value=request('POST','/v1/torrents/download',True,dict(key='radarr:10378',id=0,selection='a'*64))
                self.assertEqual(code,409)
                self.assertEqual(value['error'],'The release list changed. Refresh and choose a version again.')
                service.torrents.post.side_effect=ValueError('private backend details')
                code,value=request('POST','/v1/torrents/download',True,{})
                self.assertEqual(code,400);self.assertNotIn('private',value['error'])
            finally:
                server.shutdown();server.server_close();thread.join();service.pool.shutdown(wait=True)


if __name__ == '__main__': unittest.main()
