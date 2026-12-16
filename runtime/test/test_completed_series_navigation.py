"""Completed seasons use the original VOD guide without provisioning a library."""
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import sys,unittest,uuid,zlib,threading

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_native_download_inventory import Provider,native,downloaded
from test_native_torrent_inventory import torrent
from test_saved_vod_metadata import methods,TOOLS
from test_torrent_playback_branding import catalog,item
from jellyfin_ondemand import OnDemand


class CompletedSeries(unittest.TestCase):
    def setUp(self):
        self.demand,self.remember,self.rows,self.owner=catalog(self)
        self.parent=uuid.UUID(int=1000).hex
        self.episodes=[torrent(n+1,'Episode',SeriesId=self.parent,SeriesName='Completed series',
            ParentIndexNumber=n//20+1,IndexNumber=n%20+1,
            MediaSources=[dict(MediaStreams=[dict(Type='Video')])]) for n in range(100)]
        self.p=Provider([native(5,'Native recordings',True)],self.episodes)
        self.p.on_demand=self.demand;self.p.source=self.demand.source
        self.rows.update({episode['Id']:episode for episode in self.episodes})
        preview=patch('native_download_inventory.write_bookmark_previews')
        preview.start();self.addCleanup(preview.stop)
        self.p.remember_inventory=self.p.remember
        env={'uuid':uuid,'recording_item':lambda source,owner:source,
             'tivo_time':lambda value:value,'title_year':lambda source,**kw:(source['Name'],None)}
        cls=methods(TOOLS/'jellyfin_mind.py','JellyfinMind',('item','_dvr_ids','_numbers'),env)
        original=self.p.item
        self.p.item=lambda n,body:cls.item(self.p,n,body) if self.p.records[n].get('_torrent_series') else original(n,body)
        self.is_dvr=lambda request:cls._dvr_ids(self.p,request,('collectionId','contentId'))
        self.p._numbers=cls._numbers
        def publish(n,source,*,rating_wait=.75):
            if rating_wait is not None:raise AssertionError('My Shows previews must use cached identity only')
        self.demand.publish_asset=Mock(side_effect=publish)
        self.demand.source.library_page=Mock(side_effect=AssertionError('Completed episodes are already verified locally'))
        self.demand.source.provider_section='jellyfin.local'

    def inventory(self):
        self.p.helper.refresh()
        return self.p.helper._view().local_rows(dict(type='myShowsItemSearch'),'-')

    def test_completed_100_episode_series_opens_catalogue_not_recording_group(self):
        rows=self.inventory();self.assertEqual(len(rows),1)
        row=rows[0];n=int(row['collectionId'].split('.')[-1])
        self.assertTrue(0x20000000<=n<0x40000000)
        self.assertEqual(row['myShowsItemId'],row['collectionId'])
        self.assertTrue(self.p.helper.owns(row['myShowsItemId'],'myShowsItemId'))
        self.assertTrue(self.p.helper.owns(str((17<<32)|n),'objectIdAndType'))
        self.assertFalse(self.p.helper.owns(str((12<<32)|n),'objectIdAndType'))
        self.assertFalse(row['isFolder']);self.assertEqual(row['count'],100)
        self.assertNotIn('contentId',row);self.assertNotIn('myShowsItemExampleForMyShowsItemId',row)
        self.assertFalse(self.is_dvr(dict(collectionId=[row['collectionId']])))
        self.assertTrue(self.demand.episode_guide_handles(dict(type='episodeGuide1InfoGet',collectionId=[row['collectionId']])))
        summary=self.demand.episode_guide_reply(dict(type='episodeGuide1InfoGet',collectionId=[row['collectionId']]))
        self.assertEqual(summary['availableSeasonOrYear'],[1,2,3,4,5])
        self.assertEqual(summary['availableEpisodeCount'],100)
        season=self.demand.episode_guide_reply(dict(type='episodeGuide1ContentSearch',collectionId=[row['collectionId']],seasonOrYear=[2]))
        self.assertEqual([e['episodeNumber'] for e in season['episodeGuide1Content']],list(range(1,21)))
        self.assertTrue(all(e['seasonOrYear']==2 and e['onDemandAvailability'] for e in season['episodeGuide1Content']))
        self.assertEqual(row['onDemandAvailability'],[dict(type='onDemandAvailability',deviceType='stb',
            brandingPartnerId=[self.demand.torrent_playback_partner()['partnerId']])])
        self.demand.publish_asset.assert_not_called()

    def test_one_completed_episode_still_gets_season_view_and_recordings_stay_folders(self):
        self.p.downloaded=self.episodes[:1]+[downloaded(800,'Recorded series',Type='Episode',SeriesId=uuid.UUID(int=801).hex,
            SeriesName='Recorded series'),downloaded(802,'Recorded series',Type='Episode',SeriesId=uuid.UUID(int=801).hex,
            SeriesName='Recorded series')]
        rows=self.inventory()
        self.assertFalse(next(r for r in rows if r['title']=='Completed series')['isFolder'])
        self.assertTrue(next(r for r in rows if r['title']=='Recorded series')['isFolder'])

    def test_season_content_pages_and_group_examples_do_not_publish_offscreen_assets(self):
        row=self.inventory()[0];identity=row['collectionId'];self.demand.publish_asset.reset_mock()
        groups=self.demand.content_reply(dict(collectionId=[identity],groupBy=['seasonNumber']),0,10)
        self.assertEqual([g['example']['seasonNumber'] for g in groups['contentGroup']],[1,2,3,4,5])
        page=self.demand.content_reply(dict(collectionId=[identity],seasonNumber=[3]),0,10)
        self.assertEqual([e['episodeNum'] for e in page['content']],[[n] for n in range(1,11)])
        self.assertFalse(page['isBottom'])
        self.demand.publish_asset.assert_not_called()

    def test_explicit_episode_offer_prepares_only_selected_asset_once(self):
        self.inventory();n=self.demand.numbers[self.episodes[6]['Id']]
        self.demand.publish_asset=Mock()
        self.demand.offer(n)
        self.demand.publish_asset.assert_called_once_with(n,self.demand.items[n],rating_wait=.75)

    def test_cold_reply_includes_completed_series_while_remote_bookmarks_are_still_loading(self):
        gate=threading.Event();started=threading.Event();finished=threading.Event()
        def bookmarks(*args):
            started.set();gate.wait(2);finished.set();return {},{},set()
        self.p.helper._resolve_bookmarks=bookmarks;self.p.helper.reply_wait=.05
        try:
            self.p.helper._request_refresh();self.assertTrue(started.wait(2))
            reply=self.p.reply(dict(type='myShowsItemSearch',orderBy=['title'],count=50))
            self.assertTrue(started.is_set());self.assertFalse(finished.is_set())
            row=next(r for r in reply['myShowsItem'] if r['title']=='Completed series')
            self.assertFalse(row['isFolder']);self.assertEqual(row['count'],100)
        finally:
            gate.set();self.assertTrue(finished.wait(2))


class InventoryRegistration(unittest.TestCase):
    def test_registering_many_inventory_items_never_publishes_playback_metadata(self):
        cls=methods(TOOLS/'jellyfin_mind.py','JellyfinMind',('remember','remember_inventory'),{'uuid':uuid,'zlib':zlib})
        provider=cls();provider.source=SimpleNamespace();provider.ids={};provider.records={}
        provider.publish_recording_map=Mock()
        episodes=[torrent(n+1) for n in range(100)]
        for episode in episodes:provider.remember_inventory(episode)
        provider.publish_recording_map.assert_not_called()
        n=provider.remember(episodes[9])
        provider.publish_recording_map.assert_called_once_with(rating_numbers=(n,))


if __name__=='__main__':unittest.main()
