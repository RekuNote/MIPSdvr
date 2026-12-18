import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch,Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from discord_metadata import LOGOS,LogoManifest,PublicPresence,cached_channels,local_channel_identifier,public_art
from export_channel_logos import manifest


class LogoTests(unittest.TestCase):
    def test_cache_suffix_requires_independent_current_playlist_confirmation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);playlist=root/'source.m3u';sources=root/'sources.json';cache=root/'abc_channels'
            playlist.write_text('#EXTM3U\n#EXTINF:-1 tvg-id="BBCNews.uk",News\nhttps://example.invalid/stream\n')
            sources.write_text(json.dumps(dict(streams=[dict(backend_id='abc',url=str(playlist))])))
            row=dict(Id='opaque-id',TunerChannelId='BBCNews.uk',Path='https://example.invalid/stream')
            cache.write_text(json.dumps([row])+'old cache suffix')
            self.assertEqual(cached_channels(cache,sources),[row])
            playlist.write_text(playlist.read_text().replace('BBCNews.uk','DifferentChannel.uk'))
            self.assertEqual(cached_channels(cache,sources),[])
    def test_identifier_variants_are_exact_and_conflicting_art_is_not_selected(self):
        rows=[dict(id='BBCOne.uk@SD',name='BBC One',file='logos/'+'a'*64+'.png'),
              dict(id='BBCOne.uk@HD',name='BBC One HD',file='logos/'+'b'*64+'.png'),
              dict(id='ambiguous',name='Station A',file='logos/'+'c'*64+'.png'),
              dict(id='ambiguous',name='Station B',file='logos/'+'d'*64+'.png')]
        value=LogoManifest.validate(manifest(rows))
        self.assertEqual(value['BBCOne.uk@SD'],LOGOS+'logos/'+'a'*64+'.png')
        for key in ('BBCOne.uk','bbcone.uk@sd','ambiguous'):self.assertNotIn(key,value)
    def test_manifest_cannot_inject_urls_paths_or_credentials(self):
        base=dict(schema=1,match='exact-xmltv-id',case_sensitive=True,channels={
            'bad':{'file':'https://private.invalid/?api_key=private'},'traversal':{'file':'logos/../../private.png'},
            'placeholder':{'file':'logos/a7fc015d9ba1c6e9348890bd5ba1160afc6430300e856ddd04c063c8cbfe36a5.png'},
            'good':{'file':'logos/'+'a'*64+'.png'}})
        self.assertEqual(list(LogoManifest.validate(base)),['good'])
    def test_public_programme_artwork_rejects_private_or_authenticated_urls(self):
        self.assertTrue(public_art('https://image.tmdb.org/t/p/w500/image.jpg'))
        for value in ('http://image.tmdb.org/x','https://127.0.0.1/x','https://image.tmdb.org/x?api_key=secret','https://token@image.tmdb.org/x','https://image.tmdb.org.attacker.invalid/x'):
            self.assertFalse(public_art(value))
    def test_verified_jellyfin_item_is_an_artwork_fallback(self):
        class Client:
            user_id='user';url='https://jellyfin.example'
            def get(self,path,**kwargs):
                if path.startswith('LiveTv/Channels/'):
                    return {'Name':'BBC One','ProviderIds':{'tvg-id':'BBCOne.uk'}}
                if path=='LiveTv/Programs':return Source().programs()
                if path.startswith('Items/') and path.endswith('/RemoteImages'):
                    return {'Images':[{'Url':'https://image.tmdb.org/t/p/w500/shetland.jpg'}]} if 'c'*8 in path else {'Images':[]}
                raise AssertionError(path)
        client=Client();now=datetime.now(timezone.utc)
        class Source:
            def client_for(self,identity):return client
            def programs(self,*args):return {'Items':[{'Id':'b'*32,'Name':'Shetland',
                'StartDate':(now-timedelta(minutes=5)).isoformat(),
                'EndDate':(now+timedelta(minutes=55)).isoformat(),
                '_verified_art_item':{'Id':'c'*32}}]}
        class Media:
            def source(self):return Source()
        class Logos:
            def get(self,key):return ''
        with tempfile.TemporaryDirectory() as temporary:
            presence=PublicPresence(Media(),Path(temporary),Logos())
            result=presence.resolve(('lease','live','a'*32,'owner','Shetland',''))
        self.assertEqual(result.get('programme_art_url'),'https://image.tmdb.org/t/p/w500/shetland.jpg')

    def test_local_metadata_uses_broadcast_synopsis_to_disambiguate_and_caches(self):
        image='https://image.tmdb.org/t/p/w500/film.jpg'
        client=Mock(url='http://127.0.0.1:8097',user_id='local')
        rows=[dict(Name='The Departed',ProviderIds={'Tmdb':'1'},ImageUrl=image,
                   Overview='An undercover cop infiltrates the Irish mafia in South Boston'),
              dict(Name='The Departed',ProviderIds={'Tmdb':'2'},ImageUrl=image.replace('film','other'),
                   Overview='An expat revives a tradition in Prague')]
        client._json_request.side_effect=lambda path,*a,**kw:rows if path.endswith('/Movie') else []
        presence=PublicPresence(Mock(),Path('.'))
        programme=dict(Name='The Departed',Overview='An undercover cop and police infiltrate the Irish gang in South Boston')
        self.assertEqual(presence.metadata_image(client,programme),image)
        self.assertEqual(presence.metadata_image(client,programme),image)
        self.assertEqual(client._json_request.call_count,2)
        programme['Overview']=''
        self.assertEqual(presence.metadata_image(client,programme),'')

    def test_local_metadata_precedes_network_provider(self):
        image='https://image.tmdb.org/t/p/w500/film.jpg';now=datetime.now(timezone.utc)
        client=Mock(url='http://127.0.0.1:8097',user_id='local')
        row=dict(Name='Film',Id='b'*32,IsMovie=True,StartDate=(now-timedelta(minutes=2)).isoformat(),EndDate=(now+timedelta(hours=1)).isoformat())
        client.get.side_effect=lambda path,**kw:{'Items':[row]} if path=='LiveTv/Programs' else {'Images':[]}
        client._json_request.return_value=[dict(Name='Film',ProviderIds={'Tmdb':'1'},ImageUrl=image)]
        local=Mock(client=client);source=Mock(sources=[('jellyfin.local',local)])
        presence=PublicPresence(Mock(source=lambda:source),Path('.'))
        with patch('discord_metadata.local_channel_identifier',return_value='BBCOne.uk'),patch.object(presence,'channel_logo',return_value={'channel_logo_url':'logo'}):
            result=presence.resolve(('lease','live','a'*32,'owner','Film',''))
        self.assertEqual(result['programme_art_url'],image)
        source.client_for.assert_not_called()
    def test_local_crosswalk_uses_external_tuner_id_and_never_name_or_number(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);database=root/'jellyfin.db';cache=root/'cache';cache.mkdir()
            db=sqlite3.connect(database)
            try:
                with db:
                    db.execute('CREATE TABLE BaseItems (Id TEXT PRIMARY KEY,ExternalId TEXT,Type TEXT,Name TEXT)')
                    db.execute('INSERT INTO BaseItems VALUES (?,?,?,?)',('AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA','source:exact','MediaBrowser.Controller.LiveTv.LiveTvChannel','Misleading name'))
            finally:
                db.close()
            (cache/'fixture_channels').write_text(json.dumps([dict(Id='wrong',Name='Misleading name',TunerChannelId='wrong'),dict(Id='source:exact',Name='Different label',TunerChannelId='BBCOne.uk@SD')]))
            before=database.read_bytes()
            self.assertEqual(local_channel_identifier('a'*32,database,cache),'BBCOne.uk@SD')
            self.assertEqual(database.read_bytes(),before)
            (cache/'conflict_channels').write_text(json.dumps([dict(Id='source:exact',TunerChannelId='BBCOneScotland.uk')]))
            self.assertEqual(local_channel_identifier('a'*32,database,cache),'')
    def test_live_art_uses_confirmed_native_channel_with_stale_vod_marker(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);folder=root/'linuxfs/sessions/lease/run';folder.mkdir(parents=True)
            (root/'viewer-session.json').write_text(json.dumps(dict(session_id='lease',running=True)))
            (folder/'opente3-live-channel').write_text('1 0 '+'a'*32)
            (root/'jellyfin').mkdir();(root/'jellyfin/current-media.json').write_text(json.dumps(dict(session='old',kind='vod',id='b'*32)))
            activity=dict(watching=dict(active=True,kind='LIVE_TV',channel_number='1',title='News'))
            with patch('live_selection.snapshot',return_value=([(1,0,'a'*32)],[],[])):
                presence=PublicPresence(Mock(),root)
                self.assertEqual(presence.key(activity)[:3],('lease','live','a'*32))
                activity['watching']['channel_number']='2';self.assertIsNone(presence.key(activity))


if __name__=='__main__':unittest.main()
