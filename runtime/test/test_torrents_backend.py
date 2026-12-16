import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
from urllib.error import HTTPError

from settings_entry import SettingsEntry
from torrents_catalog import Catalog,describe
from torrents_setup import Manager,TorrentsError


class BackendTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);(self.root/'downloads').mkdir()
        self.movie=dict(title='Big Buck Bunny',year=2008,tmdbId=10378,id=1)
        self.api=Mock();self.manager=SimpleNamespace(state=self.root,values={},service=lambda name:self.api)
        self.catalog=Catalog(self.manager,start=False)

    def test_full_torrent_file_precedes_magnet(self):
        self.api.call.return_value={'Results':[dict(Title='Big Buck Bunny (2008)',Link='http://127.0.0.1/file',MagnetUri='magnet:?xt=test',Category=[2000])]}
        self.assertEqual(self.catalog.releases_for('bunny')[0]['link'],'http://127.0.0.1/file')

    def test_failed_indexer_file_uses_the_same_releases_magnet(self):
        from torrents_setup import PORTS
        magnet='magnet:?xt=urn:btih:'+'a'*40
        self.api.call.return_value={'Results':[dict(Title='Example (2008)',Link=f'http://127.0.0.1:{PORTS["jackett"]}/dl/file',MagnetUri=magnet,Category=[2000])]}
        release=self.catalog.releases_for('example')[0]
        opener=Mock();opener.open.side_effect=HTTPError('http://private/?apikey=secret',502,'failure',{},None)
        with patch('torrents_catalog.build_opener',return_value=opener):
            self.assertEqual(self.catalog.torrent(release['link'],release['magnet']),{'filename':magnet})
            with self.assertRaises(TorrentsError) as caught:self.catalog.torrent(release['link'],'https://private/file')
        self.assertNotIn('secret',str(caught.exception))

    def test_available_file_keeps_piece_hashes_and_web_seeds_before_magnet(self):
        import base64
        from torrents_setup import PORTS
        torrent=b'd4:infod4:name7:exampleee'
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False);response.read.return_value=torrent
        opener=Mock();opener.open.return_value=response
        with patch('torrents_catalog.build_opener',return_value=opener):
            result=self.catalog.torrent(f'http://127.0.0.1:{PORTS["jackett"]}/dl/file','magnet:?xt=urn:btih:'+'a'*40)
        self.assertEqual(base64.b64decode(result['metainfo']),torrent)

    def test_invalid_torrent_body_can_fall_back_but_invalid_magnets_cannot(self):
        from torrents_setup import PORTS
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False);response.read.return_value=b'<html>unavailable</html>'
        opener=Mock();opener.open.return_value=response
        magnet='magnet:?xt=urn:btih:'+'A'*32
        with patch('torrents_catalog.build_opener',return_value=opener):
            self.assertEqual(self.catalog.torrent(f'http://127.0.0.1:{PORTS["jackett"]}/dl/file',magnet),{'filename':magnet})
            for invalid in ('magnet:?xt=bad','magnet://private/?xt=urn:btih:'+'a'*40,magnet+'\n'):
                with self.subTest(invalid=invalid),self.assertRaises(TorrentsError):self.catalog.torrent(f'http://127.0.0.1:{PORTS["jackett"]}/dl/file',invalid)

    def test_prefix_search_resolves_release_title_and_reuses_snapshot(self):
        self.manager.indexers=lambda:[dict(id='personal')]
        self.catalog.releases_for=Mock(return_value=[dict(name='Big.Buck.Bunny.2008.1080p',show=False,seeders=10,size=123,indexer='Personal')])
        self.catalog.lookup=Mock(side_effect=lambda app,term:[self.movie] if (app,term)==('radarr','big buck bunny') else [])
        result=self.catalog.search('BU')
        self.assertEqual([r['title'] for r in result],['Big Buck Bunny'])
        calls=self.catalog.lookup.call_count
        self.assertEqual(self.catalog.search('bu'),result)
        self.assertEqual(self.catalog.lookup.call_count,calls)

    def test_temporary_empty_result_keeps_previous_good_snapshot(self):
        self.manager.indexers=lambda:[dict(id='personal')]
        self.catalog.clock=lambda:200
        self.catalog.search_cache['bunny']=(100,[dict(key='radarr:10378',title='Big Buck Bunny')])
        self.catalog.releases_for=Mock(return_value=[]);self.catalog.lookup=Mock(return_value=[])
        self.assertEqual(self.catalog.search('bunny')[0]['title'],'Big Buck Bunny')

    def test_native_partial_word_verifies_full_title_when_indexer_needs_whole_words(self):
        self.manager.indexers=lambda:[dict(id='personal')]
        release=dict(name='Big.Buck.Bunny.2008.1080p',show=False,seeders=10,size=123,indexer='Personal')
        self.catalog.releases_for=Mock(side_effect=lambda query,*a,**kw:[release] if query=='Big Buck Bunny' else [])
        self.catalog.lookup=Mock(side_effect=lambda app,term:[self.movie] if app=='radarr' else [])
        result=self.catalog.search('Big Buck Bun')
        self.assertEqual([r['title'] for r in result],['Big Buck Bunny'])
        self.assertIn(unittest.mock.call('Big Buck Bunny',2000,timeout=12),self.catalog.releases_for.call_args_list)

    def test_unrelated_indexer_hits_are_not_presented_as_title_matches(self):
        self.manager.indexers=lambda:[dict(id='personal')]
        self.catalog.releases_for=Mock(return_value=[dict(name='Big.Buck.Bunny.2008.1080p',show=False,seeders=10,size=123,indexer='Personal')])
        self.catalog.lookup=Mock(side_effect=lambda app,term:[self.movie] if app=='radarr' else [])
        self.assertEqual(self.catalog.search('BIKES'),[])

    def test_indexer_provider_id_resolves_nonstandard_release_title(self):
        release=dict(name='Bunny special edition 2008',show=False,tmdb='10378')
        self.assertEqual(self.catalog.match(release,[('radarr',self.movie,{'big buck bunny'})]),'radarr:10378')

    def test_mixed_movie_and_tv_categories_do_not_turn_film_into_series(self):
        release=dict(name='Big Buck Bunny (2008)',show=True,movie=True)
        self.assertEqual(self.catalog.match(release,[('radarr',self.movie,{'big buck bunny'})]),'radarr:10378')

    def test_four_active_jobs_block_before_torrent_fetch(self):
        self.catalog.jobs={str(i):dict(done=False) for i in range(4)}
        self.catalog.title=Mock(return_value=('radarr',self.movie));self.catalog.releases=Mock()
        self.catalog.found['radarr:10378']=(0,[{}]);self.catalog.torrent=Mock()
        with self.assertRaisesRegex(TorrentsError,'4 torrents'):self.catalog.download('radarr:10378',0)
        self.catalog.torrent.assert_not_called();self.api.rpc.assert_not_called()

    def test_ambiguous_movie_name_is_not_guessed(self):
        known=[('radarr',dict(title='Night of the Living Dead',tmdbId=n,year=y),{'night of living dead'}) for n,y in ((1,1968),(2,1990))]
        release=dict(name='Night.of.the.Living.Dead.1080p',show=False)
        self.assertIsNone(self.catalog.match(release,known))
        release['name']='Night.of.the.Living.Dead.1990.1080p'
        self.assertEqual(self.catalog.match(release,known),'radarr:2')

    def test_plain_movie_is_imported_via_metadata_named_hardlink(self):
        folder=self.root/'downloads'/'Big Buck Bunny';folder.mkdir();source=folder/'Big Buck Bunny.mp4';source.write_bytes(b'video')
        self.api.call.return_value=self.movie;seen=[]
        def import_file(job,stage):
            path=Path(stage)/'Big Buck Bunny (2008).mp4';seen.append(path)
            self.assertTrue(path.is_file());self.assertEqual(path.stat().st_ino,source.stat().st_ino)
            return ''
        self.catalog._file=import_file
        self.assertEqual(self.catalog.file(dict(app='radarr',entry=1),folder),'')
        self.assertTrue(source.exists());self.assertFalse(seen[0].exists())

    def test_import_never_reads_outside_download_root(self):
        self.catalog._file=Mock()
        result=self.catalog.file(dict(app='radarr',entry=1),self.root)
        self.assertIn('outside',result);self.catalog._file.assert_not_called()

    def test_arr_source_scan_has_neither_owner_nor_untracked_download_id(self):
        self.api.call.side_effect=[[],self.movie]
        self.assertIn('No playable video',self.catalog._file(dict(app='radarr',entry=1,download_id='test'),'/chosen/source'))
        args=self.api.call.call_args_list[0]
        self.assertEqual(args.args,('manualimport',));self.assertEqual(args.kwargs['folder'],'/chosen/source')
        self.assertNotIn('movieId',args.kwargs);self.assertNotIn('downloadId',args.kwargs)

    def test_failed_local_server_share_is_retried(self):
        with patch('local_channels.share_media',side_effect=[{'shared':False},{'shared':True}]):
            self.catalog.share();self.assertTrue(self.catalog.share_pending)
            self.catalog.share();self.assertFalse(self.catalog.share_pending)

    def test_finished_jobs_resume_sharing_after_helper_restart(self):
        (self.root/'jobs.json').write_text(json.dumps({'test':dict(done=True)}))
        self.assertTrue(Catalog(self.manager,start=False).share_pending)

    def test_profile_and_speed_preferences_validate_before_mutation(self):
        (self.root/'state').mkdir()
        manager=Manager(self.root/'state',self.root/'apps',self.root/'public',api=lambda *args:self.api)
        self.api.call.return_value=[dict(id=2,name='HD')]
        for value in (-1,True,'100'):
            with self.assertRaises(TorrentsError):manager.set_preferences(download_kib=value)
        with self.assertRaises(TorrentsError):manager.set_preferences(movie_profile=99)
        self.api.rpc.assert_not_called()
        result=manager.set_preferences(download_kib=512,movie_profile=2)
        self.assertEqual(result['download_kib'],512)
        self.assertEqual(self.api.rpc.call_args.kwargs,{'speed-limit-down-enabled':True,'speed-limit-down':512})

    def test_selected_profile_applies_to_an_existing_title(self):
        self.manager.values['movie_profile']=2
        self.api.call.side_effect=[[dict(self.movie,qualityProfileId=1)],[dict(id=1),dict(id=2)],{}]
        self.assertEqual(self.catalog.add_title('radarr',self.movie),1)
        call=self.api.call.call_args
        self.assertEqual(call.args[:2],('movie/1','PUT'))
        self.assertEqual(call.args[2]['qualityProfileId'],2)

    def test_local_server_install_is_not_requeued_while_busy(self):
        from local_channels_setup import Manager as LocalManager
        manager=object.__new__(LocalManager);manager.values={};manager.status=lambda:dict(busy=True)
        manager.request_install=Mock()
        self.assertEqual(manager.share_media(),dict(shared=False));manager.request_install.assert_not_called()

    def test_local_server_is_installed_automatically_when_needed(self):
        from local_channels_setup import Manager as LocalManager
        manager=object.__new__(LocalManager);manager.values={};manager.status=lambda:dict(busy=False)
        manager.request_install=Mock(return_value=dict(phase='queued'))
        self.assertFalse(manager.share_media()['shared']);manager.request_install.assert_called_once()


class EntryTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)

    def test_secret_is_masked_preserves_spaces_and_rejects_stale_submit(self):
        entry=SettingsEntry(self.root,[('password','Password','',100,True),('name','Name','',100)],Mock(),Mock());entry.field()
        marker=json.loads((self.root/'first-run-input.json').read_text())
        self.assertTrue(marker['password']);self.assertTrue(entry.state()['password'])
        self.assertFalse(entry.submit('ignored',entry.revision-1));self.assertEqual(entry.index,0)
        self.assertTrue(entry.submit('  secret  ',entry.revision));self.assertEqual(entry.values['password'],'  secret  ')
        self.assertNotIn('secret',json.dumps(entry.state()));self.assertFalse(entry.state()['password'])

    def test_optional_blank_and_existing_four_field_callers(self):
        entry=SettingsEntry(self.root,[('token','Token','',100,True,True),('name','Name','',100)],Mock(),Mock());entry.field()
        self.assertTrue(entry.submit(''));self.assertEqual(entry.values['token'],'')
        self.assertFalse(entry.submit(' '));self.assertEqual(entry.index,1)

    def test_invalid_non_string_input_does_not_crash(self):
        entry=SettingsEntry(self.root,[('password','Password','',100,True)],Mock(),Mock());entry.field()
        self.assertFalse(entry.submit(None));self.assertTrue(entry.state()['password'])


if __name__=='__main__':unittest.main()
