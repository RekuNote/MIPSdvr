"""The original VOD menu receives only real saved Jellyfin progress."""
from pathlib import Path
import json
import tempfile
import sys
import uuid
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_torrent_playback_branding import catalog,item
import vod_resume
from jellyfin_ondemand import OnDemand,resume_position
from jellyfin_source import ApiSource


class VodResumeMetadata(unittest.TestCase):
    def test_movie_and_episode_content_use_saved_milliseconds_without_changing_media(self):
        demand,remember,_,_=catalog(self)
        parent=item(10,'Series');remember(parent)
        for row in [item(1,RunTimeTicks=6000000000,UserData={'PlaybackPositionTicks':123456789}),
                    item(2,'Episode',SeriesId=parent['Id'],RunTimeTicks=6000000000,
                         UserData={'PlaybackPositionTicks':123456789})]:
            n=remember(row);content=demand.content(n,offers=False)
            self.assertEqual(content['bookmarkPosition'],12345)
            self.assertEqual(content['duration'],600)
            offer=demand.offer(n)
            self.assertEqual(offer['transport'][0]['savedPosition'],'12345')
            self.assertNotIn('bookmarkPosition',offer)
            self.assertEqual(offer['assetForAssetId']['url'],f'http://10.0.2.2:11408/vod/{row["Id"]}.ts')
    def test_native_transport_and_session_map_share_bounded_saved_milliseconds(self):
        demand,remember,_,_=catalog(self)
        number=remember(item(1,RunTimeTicks=6000000000,UserData={'PlaybackPositionTicks':123456789}))
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);etc=root/'linuxfs/sessions/fixture/etc';etc.mkdir(parents=True)
            (root/'viewer-session.json').write_text(json.dumps(dict(session_id='fixture')))
            demand._vod_codec=SimpleNamespace(encode=lambda value:b'original-metadata-fixture')
            demand.publish_asset=OnDemand.publish_asset.__get__(demand)
            with patch.dict(sys.modules,{'setup_linux_translation':SimpleNamespace(data_root=lambda:root)}):
                offer=demand.offer(number)
                fields=(etc/'opente3-jellyfin-vod-map.tsv').read_text().split()
                self.assertEqual(fields,[str(number),uuid.UUID(int=1).hex,'600','12345'])
                self.assertEqual(offer['transport'][0]['savedPosition'],fields[3])
                for user in ({'Played':True,'PlaybackPositionTicks':123456789},{}):
                    demand.items[number]['UserData']=user
                    self.assertNotIn('savedPosition',demand.offer(number)['transport'][0])
                    self.assertEqual((etc/'opente3-jellyfin-vod-map.tsv').read_text().split()[3],'0')
    def test_native_saved_position_requires_seekable_duration_and_signed_long_range(self):
        demand,remember,_,_=catalog(self)
        for row in [item(1,UserData={'PlaybackPositionTicks':123450000}),
                    item(2,RunTimeTicks=30_000_000_000_000,UserData={'PlaybackPositionTicks':21_474_836_480_000})]:
            number=remember(row)
            self.assertIn('bookmarkPosition',demand.content(number,offers=False))
            self.assertNotIn('savedPosition',demand.offer(number)['transport'][0])
    def test_absent_invalid_completed_or_metadata_progress_never_enables_resume(self):
        for position in (None,False,True,-1,0,9999,'12345',float('nan'),float('inf'),10**500):
            self.assertIsNone(resume_position(item(1,UserData={'PlaybackPositionTicks':position})))
        for changes in ({'UserData':{'PlaybackPositionTicks':20000000,'Played':True}},
                        {'RunTimeTicks':20000000,'UserData':{'PlaybackPositionTicks':20000000}},
                        {'RunTimeTicks':10000000,'UserData':{'PlaybackPositionTicks':20000000}},
                        {'RunTimeTicks':True,'UserData':{'PlaybackPositionTicks':20000000}},
                        {'UserData':'malformed'},
                        {'_metadata_only':True,'UserData':{'PlaybackPositionTicks':20000000}}):
            self.assertIsNone(resume_position(item(1,**changes)))
    def test_native_content_overlays_only_the_exact_catalog_accounts_visible_position(self):
        demand,remember,_,local=catalog(self)
        row=item(1,RunTimeTicks=6000000000,UserData={'PlaybackPositionTicks':120000000})
        number=remember(row)
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        data=Path(directory.name);demand.identity_path=data/'jellyfin/on-demand-identities.json'
        local.client=SimpleNamespace(url='http://local.invalid:8096',user_id='local-user')
        secondary=demand.source.sources[1][1]
        secondary.client=SimpleNamespace(url='http://secondary.invalid:8096',user_id='other-user')
        folder=data/'linuxfs/sessions/fixture/run';folder.mkdir(parents=True)
        (data/'jellyfin').mkdir()
        (data/'viewer-session.json').write_text(json.dumps(dict(running=True,session_id='fixture')))
        owner=uuid.UUID(int=100).hex
        (folder/'opente3-vod-active').write_text(row['Id'])
        (data/'jellyfin/current-media.json').write_text(json.dumps(dict(session='fixture',kind='vod',id=row['Id'],owner=owner)))
        self.assertIsNotNone(vod_resume.begin(data,row['Id'],owner,local.client,600000))
        self.assertTrue(vod_resume.DecoderWitness(data).presented(42.4))
        self.assertEqual(demand.content(number,offers=False)['bookmarkPosition'],41000)
        demand.items[number]['_server']='jellyfin.2'
        self.assertEqual(demand.content(number,offers=False)['bookmarkPosition'],12000)
        demand.items[number].pop('_server')
        self.assertEqual(demand.content(number,offers=False)['bookmarkPosition'],12000)
        demand.source.owner[row['Id']]=local
        self.assertEqual(demand.content(number,offers=False)['bookmarkPosition'],41000)
        demand.items[number]['_local_download']=True
        self.assertEqual(demand.content(number,offers=False)['bookmarkPosition'],12000)
        self.assertEqual(demand.items[number]['UserData'],row['UserData'])

    def test_offline_copy_uses_its_own_identity_and_recorded_provider_account(self):
        from jellyfin_downloads import Downloads
        demand,remember,_,local=catalog(self)
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        data=Path(directory.name);local.client=SimpleNamespace(url='http://local.invalid:8096',user_id='local-user')
        original=uuid.UUID(int=15).hex;section='jellyfin.local'
        identity=uuid.uuid5(uuid.NAMESPACE_URL,'opentivo:download:'+section+':'+original).hex
        downloads=Downloads(demand.source,root=data/'downloads')
        downloads.save(dict(id=identity,source_id=original,section=section,state='completed',bytes=4,
            completed='2026-12-10 04:00:00',item=dict(Name='Offline film',Type='Movie',RunTimeTicks=6000000000),
            resume_account=vod_resume.account(local.client)))
        (downloads.folder(identity)/'media').write_bytes(b'film')
        row=downloads.item(identity);number=remember(row)
        demand.identity_path=data/'jellyfin/on-demand-identities.json'
        folder=data/'linuxfs/sessions/fixture/run';folder.mkdir(parents=True)
        etc=folder.parent/'etc';etc.mkdir()
        demand._vod_codec=SimpleNamespace(encode=lambda value:b'original-metadata-fixture')
        demand.publish_asset=OnDemand.publish_asset.__get__(demand)
        publisher=patch.dict(sys.modules,{'setup_linux_translation':SimpleNamespace(data_root=lambda:data)})
        publisher.start();self.addCleanup(publisher.stop)
        (data/'jellyfin').mkdir()
        (data/'viewer-session.json').write_text(json.dumps(dict(running=True,session_id='fixture')))
        owner=uuid.UUID(int=100).hex
        (folder/'opente3-vod-active').write_text(identity)
        (data/'jellyfin/current-media.json').write_text(json.dumps(dict(session='fixture',kind='vod',id=identity,owner=owner)))
        self.assertIs(downloads.resume_client(identity),local.client)
        self.assertIsNotNone(vod_resume.begin(data,identity,owner,downloads.resume_client(identity),600000))
        self.assertTrue(vod_resume.DecoderWitness(data).presented(61.4))
        self.assertEqual(demand.content(number,offers=False)['bookmarkPosition'],60000)
        self.assertEqual(demand.offer(number)['transport'][0]['savedPosition'],'60000')
        self.assertEqual((etc/'opente3-jellyfin-vod-map.tsv').read_text().split()[3],'60000')
        self.assertIsNone(vod_resume.position(data,dict(row,Id=original),local.client))
        local.client.user_id='other-account'
        self.assertNotIn('bookmarkPosition',demand.content(number,offers=False))
        self.assertNotIn('savedPosition',demand.offer(number)['transport'][0])
        self.assertEqual((etc/'opente3-jellyfin-vod-map.tsv').read_text().split()[3],'0')
        self.assertEqual((downloads.folder(identity)/'media').read_bytes(),b'film')

    def test_authenticated_search_requests_user_progress(self):
        calls=[]
        def get(path,**params):
            calls.append((path,params));return dict(Items=[],TotalRecordCount=0)
        source=ApiSource(SimpleNamespace(user_id='fixture-user',get=get))
        source.search_page('A title')
        params=next(params for path,params in calls if path=='Items')
        self.assertEqual(params['enableUserData'],'true')
        self.assertEqual(params['userId'],'fixture-user')


if __name__=='__main__':unittest.main(verbosity=2)
