"""Torrent playback branding never renames the local service or its assets."""
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
with patch.dict(sys.modules,{'jellyfin_artwork':SimpleNamespace(shared_artwork=None)}):
    import jellyfin_ondemand as _ondemand
    from jellyfin_ondemand import OnDemand,TORRENT_PLAYBACK_PARTNER_ID,DESTINATION_ID,NATIVE_VOD_URI
# Keep dynamic partner imports pointed at the same optional-artwork fixture.
sys.modules.setdefault('jellyfin_ondemand',_ondemand)
from jellyfin_titles import Titles
from jellyfin_torrents import Torrents,VERSION_PARTNER_BASE,VERSION_PARTNERS


def item(n,kind='Movie',path='/srv/ordinary/movie.mkv',**kw):
    return dict(Id=uuid.UUID(int=n).hex,Name='A title',Type=kind,Path=path,
                ProviderIds={'Tmdb':'42'},_server='jellyfin.local',**kw)


def catalog(case):
    local=SimpleNamespace(provider_section='jellyfin.local',provider_name='Local Channels')
    us=SimpleNamespace(provider_section='jellyfin.2',provider_name='Jellyfin (US)')
    rows={}
    source=SimpleNamespace(sources=[('jellyfin.local',local),('jellyfin.2',us)],client=object(),owner={},
        item=lambda identity:dict(rows[identity]),
        source_for=lambda identity:us if rows[identity].get('_server')=='jellyfin.2' else local,
        search_page=lambda *args,**kw:dict(Items=list(rows.values()),TotalRecordCount=len(rows)))
    demand=OnDemand.__new__(OnDemand)
    demand.source=source;demand.items={};demand.numbers={};demand.restore={};demand.artwork=None
    demand.identity_path=None;demand.bookmark_path=None;demand.bookmarks={};demand.lock=threading.Lock()
    demand.download_offers={};demand.titles=Titles(source);case.addCleanup(demand.titles.workers.shutdown)
    demand.publish_asset=lambda *args,**kw:None
    demand.download_offer=lambda n:dict(demand.offer(n),transportType='dodTransport',
        partnerId='tivo:pt.42',partnerInfo=dict(displayName='Download from Local Channels'))
    def remember(row):
        rows[row['Id']]=dict(row)
        return demand.remember(row)
    return demand,remember,rows,local


class TorrentPlaybackBranding(unittest.TestCase):
    def test_hidden_partner_is_registered_with_original_native_playback_destination(self):
        demand,remember,_,local=catalog(self);n=remember(item(1))
        partners={p['partnerId']:p for p in demand.partners()}
        hidden=partners[TORRENT_PLAYBACK_PARTNER_ID]
        self.assertEqual(hidden['displayName'],'From Downloads');self.assertEqual(hidden['partnerType'],[])
        self.assertLess(hidden['displayRank'],demand.partner('jellyfin.local')['displayRank'])
        self.assertLess(hidden['displayRank'],demand.partner('jellyfin.2')['displayRank'])
        self.assertEqual(hidden['uiDestinationId'],DESTINATION_ID)
        self.assertEqual(hidden['uiDestinationInstanceForUiDestinationId'][0]['uri'],NATIVE_VOD_URI)
        self.assertFalse(VERSION_PARTNER_BASE<=int(TORRENT_PLAYBACK_PARTNER_ID.split('.')[-1])<VERSION_PARTNER_BASE+VERSION_PARTNERS)
        self.assertEqual(demand.offer(n)['partnerInfo']['displayName'],'Local Channels')
        self.assertEqual(local.provider_name,'Local Channels')
    def test_downloaded_movie_and_episode_keep_exact_asset_ids_urls_and_owner(self):
        demand,remember,_,local=catalog(self)
        parent=item(10,'Series',path='/var/lib/opentivo-torrents/media/shows/A title');remember(parent)
        for row in [item(1,path='/var/lib/opentivo-torrents/media/movies/A title/movie.mkv'),
                    item(2,'Episode',path='/var/lib/opentivo-torrents/media/shows/A title/ep.mkv',SeriesId=parent['Id'])]:
            n=remember(row);offer=demand.offer(n)
            self.assertEqual(offer['partnerId'],TORRENT_PLAYBACK_PARTNER_ID)
            self.assertEqual(offer['partnerInfo']['displayName'],'From Downloads')
            asset=offer['assetForAssetId']
            self.assertEqual(asset['assetId'],f'tivo:as.{n}')
            self.assertEqual(asset['url'],f'http://10.0.2.2:11408/vod/{row["Id"]}.ts')
            self.assertEqual(offer['transport'][0]['assetForAssetId'],asset)
            self.assertIs(demand.source.source_for(row['Id']),local)
    def test_managed_path_is_recognized_after_restore_and_marker_survives_edition_lookup(self):
        demand,remember,rows,_=catalog(self)
        row=item(1,path='/var/lib/opentivo-torrents/media/movies/A title/movie.mkv')
        n=remember(row);demand.items.clear();rows[row['Id']].pop('_server')
        self.assertEqual(demand.offer(n)['partnerId'],TORRENT_PLAYBACK_PARTNER_ID)
        n=remember(item(2,_torrent_download=True))
        remember(item(2))
        self.assertEqual(demand.offer(n)['partnerId'],TORRENT_PLAYBACK_PARTNER_ID)
    def test_similar_paths_and_other_servers_keep_their_real_provider(self):
        demand,remember,_,_=catalog(self)
        for path in ['/var/lib/opentivo-torrents/media/movies-other/movie.mkv',
                     '/var/lib/opentivo-torrents/media/movies/../../ordinary/movie.mkv']:
            self.assertEqual(demand.offer(remember(item(1,path=path)))['partnerInfo']['displayName'],'Local Channels')
        row=item(2,path='/var/lib/opentivo-torrents/media/movies/A/movie.mkv');row['_server']='jellyfin.2'
        self.assertEqual(demand.offer(remember(row))['partnerInfo']['displayName'],'Jellyfin (US)')
    def test_all_title_versions_and_bookmark_collection_keep_download_playback_label(self):
        demand,remember,_,_=catalog(self)
        n=remember(item(1,path='/var/lib/opentivo-torrents/media/movies/A/movie.mkv'))
        other=item(2);other['_server']='jellyfin.2';remember(other)
        result=demand.reply(dict(type='offerSearch',collectionId=[f'tivo:cl.{n}']))
        streams=[o for o in result['offer'] if o['transportType']=='ipVod']
        download=next(o for o in streams if o['partnerId']==TORRENT_PLAYBACK_PARTNER_ID)
        self.assertIn('From Downloads',download['subtitle'])
        self.assertEqual({o['partnerInfo']['displayName'] for o in streams},{'From Downloads','Jellyfin (US)'})
        demand.bookmark_reply(dict(type='contentLocatorStore',collectionId=f'tivo:cl.{n}'))
        row=demand.bookmark_item(n,'-')
        groups=row['collectionForCollectionId']['broadbandOfferGroupForCollectionId']
        self.assertEqual(groups[0]['example']['partnerInfo']['displayName'],'From Downloads')
    def test_managed_download_leads_watch_now_without_reordering_other_versions(self):
        demand,remember,_,_=catalog(self)
        # The cloud's full-size edition wins normal quality ranking. The
        # completed managed file must still be the quick Watch now choice.
        cloud=item(1,RunTimeTicks=60_000_000_000,Size=9_000_000_000);cloud['_server']='jellyfin.2'
        ordinary=item(2,RunTimeTicks=60_000_000_000,Size=8_000_000_000)
        managed=item(3,path='/var/lib/opentivo-torrents/media/movies/A/movie.mkv',
                     RunTimeTicks=60_000_000_000,Size=2_000_000_000)
        clip=item(4,RunTimeTicks=60_000_000,Size=90_000_000);clip['_server']='jellyfin.2'
        numbers=[remember(row) for row in (clip,ordinary,cloud,managed)]
        variants=demand.title_variants(numbers[0])
        self.assertEqual([demand.items[n]['Id'] for n in variants],
                         [managed['Id'],cloud['Id'],ordinary['Id'],clip['Id']])
        for field,prefix in [('collectionId','tivo:cl.'),('contentId','tivo:ct.')]:
            result=demand.reply(dict(type='offerSearch',**{field:[prefix+str(numbers[0])]}))
            streams=[offer for offer in result['offer'] if offer['transportType']=='ipVod']
            self.assertEqual([offer['offerId'] for offer in streams],[f'tivo:of.{n}' for n in variants])
            self.assertEqual(streams[0]['partnerId'],TORRENT_PLAYBACK_PARTNER_ID)
        groups=demand.offer_groups(numbers)
        self.assertEqual(groups[0]['example']['partnerId'],TORRENT_PLAYBACK_PARTNER_ID)
        self.assertEqual([g['example']['partnerInfo']['displayName'] for g in groups
                          if g['example']['transportType']=='ipVod'],
                         ['From Downloads','Jellyfin (US)','Local Channels'])
    def test_direct_offer_lists_promote_only_verified_local_managed_files(self):
        demand,remember,_,_=catalog(self)
        cloud=item(1,path='/var/lib/opentivo-torrents/media/movies/A/movie.mkv',_torrent_download=True)
        cloud['_server']='jellyfin.2'
        ordinary=item(2)
        similar=item(3,path='/var/lib/opentivo-torrents/media/movies-other/movie.mkv')
        traversal=item(4,path='/var/lib/opentivo-torrents/media/movies/../../ordinary/movie.mkv')
        managed=item(5,MediaSources=[dict(Path='/var/lib/opentivo-torrents/media/movies/A/movie.mkv')])
        verified=item(6,_torrent_download=True)
        numbers=[remember(row) for row in (cloud,ordinary,similar,traversal,managed,verified)]
        result=demand.reply(dict(type='offerSearch',offerId=[f'tivo:of.{n}' for n in numbers]))
        self.assertEqual([offer['offerId'] for offer in result['offer']],
                         [f'tivo:of.{n}' for n in numbers[-2:]+numbers[:-2]])
        self.assertEqual([offer['partnerId']==TORRENT_PLAYBACK_PARTNER_ID for offer in result['offer']],
                         [True,True,False,False,False,False])
        page=demand.reply(dict(type='offerSearch',offerId=[f'tivo:of.{n}' for n in numbers],count=1))
        self.assertEqual(page['offer'][0]['offerId'],f'tivo:of.{numbers[-2]}')
    def test_managed_episode_leads_series_groups_and_watch_now(self):
        demand,remember,rows,_=catalog(self)
        cloud=item(1,'Series',RecursiveItemCount=1);cloud['_server']='jellyfin.2'
        local=item(2,'Series',RecursiveItemCount=1)
        parents=[remember(row) for row in (cloud,local)]
        for row in (cloud,local):demand.titles.add(row)
        remote=item(3,'Episode',SeriesId=cloud['Id']);remote['_server']='jellyfin.2'
        managed=item(4,'Episode',path='/var/lib/opentivo-torrents/media/shows/A/ep.mkv',SeriesId=local['Id'])
        for row in (remote,managed):rows[row['Id']]=row
        demand.episode_page=lambda series,*a:dict(Items=[remote if series['Id']==cloud['Id'] else managed],TotalRecordCount=1)
        for offers in (False,True):
            result=demand.collection(parents[0],offers=offers)
            groups=result['broadbandOfferGroupForCollectionId']
            self.assertEqual([group['example']['partnerInfo']['displayName'] for group in groups],
                             ['From Downloads','Jellyfin (US)'])
        result=demand.reply(dict(type='offerSearch',collectionId=[f'tivo:cl.{parents[0]}']))
        streams=[offer for offer in result['offer'] if offer['transportType']=='ipVod']
        self.assertEqual([offer['partnerInfo']['displayName'] for offer in streams],
                         ['From Downloads','Jellyfin (US)'])
    def test_finished_resolver_stamps_only_verified_provider_match(self):
        demand,_,_,local=catalog(self)
        local.client=SimpleNamespace(user_id='fixture',get=lambda *a,**kw:dict(Items=[item(1)]))
        provider=Torrents(demand,lambda *a,**kw:[])
        row=provider.local_item(dict(key='radarr:42',type='Movie',title='A title'))
        self.assertTrue(row['_torrent_download']);self.assertEqual(row['_server'],'jellyfin.local')
        self.assertIsNone(provider.local_item(dict(key='radarr:43',type='Movie',title='A title')))


if __name__=='__main__':unittest.main(verbosity=2)
