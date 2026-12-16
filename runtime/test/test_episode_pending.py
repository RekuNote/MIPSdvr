"""Slow episode providers retain real cache rows and never publish false empty lists."""
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from jellyfin_library_cache import LibraryCache
from jellyfin_source import ApiSource,MultiSource
with patch.dict(sys.modules,{'jellyfin_artwork':SimpleNamespace(shared_artwork=None)}):
    from jellyfin_ondemand import OnDemand


SERIES=uuid.UUID(int=1).hex
EPISODE=uuid.UUID(int=2).hex
LIBRARY=uuid.UUID(int=100).hex
SERIES_ROW=dict(Id=SERIES,Name='A real series',Type='Series',RecursiveItemCount=1)
EPISODE_ROW=dict(Id=EPISODE,Name='A real episode',Type='Episode',SeriesId=SERIES,
                 ParentIndexNumber=4,IndexNumber=2)


class Client:
    url='https://episode-fixture.invalid'
    user_id='one'
    authorization='private-test-credential'
    def __init__(self):
        self.gate=threading.Event();self.started=threading.Event();self.calls=[]
        self.result={'Items':[EPISODE_ROW],'TotalRecordCount':1};self.failure=None
    def get(self,path,**params):
        if path=='LiveTv/Recordings':return {'Items':[],'TotalRecordCount':0}
        self.calls.append(params);self.started.set()
        if not self.gate.wait(2):raise TimeoutError('fixture blocked')
        if self.failure:raise self.failure
        return self.result


class EpisodePending(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.client=Client();self.source=ApiSource(self.client)
        self.addCleanup(self.source.close_catalog);self.addCleanup(self.client.gate.set)
        self.cache=LibraryCache(self.client,root=self.temp.name);self.source.library_cache=self.cache
        self.cache.seed_page([SERIES_ROW],['Series'],0,1)
    def finish(self):
        self.client.gate.set()
        future=next(iter(self.source._episode_states.values()))['future']
        if future:
            try:future.result(timeout=1)
            except (OSError,ValueError):pass
        return self.source.library_page(0,25,series_id=SERIES)
    def seed_episode(self):
        self.cache.seed_page([EPISODE_ROW],None,0,1,series_id=SERIES)
        with self.cache.connect() as db:db.execute("UPDATE scans SET finished=0 WHERE scope LIKE '%Episode:%'")
    def test_cold_slow_fetch_is_bounded_single_flight_and_becomes_real_episode(self):
        began=time.monotonic();first=self.source.library_page(0,25,series_id=SERIES)
        self.assertLess(time.monotonic()-began,.7)
        self.assertEqual(first['Items'],[]);self.assertTrue(first['Pending'])
        self.assertGreater(first['TotalRecordCount'],0)
        for _ in range(3):self.assertTrue(self.source.library_page(0,25,series_id=SERIES)['Pending'])
        self.assertEqual(len(self.client.calls),1);self.assertEqual(self.client.calls[0]['_timeout'],15)
        complete=self.finish()
        self.assertEqual(complete['Items'],[EPISODE_ROW]);self.assertFalse(complete['Pending'])
    def test_timeout_keeps_previous_positive_episodes_and_retries_in_background(self):
        self.seed_episode();self.client.failure=TimeoutError('slow server')
        began=time.monotonic();pending=self.source.library_page(0,25,series_id=SERIES)
        self.assertLess(time.monotonic()-began,.15);self.assertEqual(pending['Items'],[EPISODE_ROW])
        failed=self.finish();self.assertTrue(failed['Pending']);self.assertEqual(failed['Items'],[EPISODE_ROW])
        self.assertEqual(self.cache.page(0,25,series_id=SERIES)['Items'],[EPISODE_ROW])
    def test_false_empty_and_malformed_success_cannot_erase_known_positive_cache(self):
        self.seed_episode();self.client.result={'Items':[],'TotalRecordCount':0}
        self.source.library_page(0,25,series_id=SERIES)
        self.assertEqual(self.finish()['Items'],[EPISODE_ROW])
        self.assertTrue(self.cache.page(0,25,series_id=SERIES)['Pending'])
        self.client.result={'Items':None,'TotalRecordCount':0}
        with self.assertRaises(ValueError):self.source.library_page(0,25,series_id=SERIES,_timeout=15)
        self.assertEqual(self.cache.page(0,25,series_id=SERIES)['Items'],[EPISODE_ROW])
    def test_legacy_negative_cache_with_positive_parent_is_pending_not_authoritative(self):
        with self.cache.connect() as db:
            db.execute('INSERT INTO scans VALUES (?,?,?,?,?,?)',('Episode:'+SERIES,'',0,0,1,time.time()))
        page=self.cache.page(0,25,series_id=SERIES)
        self.assertTrue(page['Pending']);self.assertEqual(page['TotalRecordCount'],1)
        self.source.library_page(0,25,series_id=SERIES)
        self.assertEqual(self.finish()['Items'],[EPISODE_ROW])
    def test_confirmed_empty_series_can_remove_stale_episode_and_complete(self):
        self.seed_episode();self.cache.remember([{**SERIES_ROW,'RecursiveItemCount':0}])
        self.client.result={'Items':[],'TotalRecordCount':0};self.client.gate.set()
        page=self.source.library_page(0,25,series_id=SERIES,_timeout=15)
        self.assertEqual(page['Items'],[])
        cached=self.cache.page(0,25,series_id=SERIES)
        self.assertEqual(cached['Items'],[]);self.assertFalse(cached['Pending'])
    def test_episode_cache_scope_is_account_and_selected_library_specific(self):
        self.cache.seed_page([SERIES_ROW],['Series'],0,1,library_id=LIBRARY)
        self.cache.seed_page([EPISODE_ROW],None,0,1,series_id=SERIES,library_id=LIBRARY)
        self.cache.selection=[{'Id':uuid.UUID(int=101).hex,'CollectionType':'tvshows'}]
        page=self.cache.page(0,25,series_id=SERIES)
        self.assertFalse(page and page['Items']);self.assertIsNone(self.cache.series_episode_count(SERIES))
        other=LibraryCache(SimpleNamespace(url=self.client.url,user_id='two',authorization='another'),root=self.temp.name)
        self.assertIsNone(other.page(0,25,series_id=SERIES));self.assertNotEqual(other.path,self.cache.path)
    def test_multi_provider_uses_positive_disk_rows_immediately_during_slow_refresh(self):
        self.seed_episode();combined=MultiSource([('one',self.source)])
        self.addCleanup(combined.close_catalog);self.addCleanup(self.client.gate.set)
        combined.owner[SERIES]=self.source
        began=time.monotonic();page=combined.library_page(0,25,series_id=SERIES)
        self.assertLess(time.monotonic()-began,.15)
        self.assertEqual([row['Id'] for row in page['Items']],[EPISODE]);self.assertTrue(page['Pending'])
        self.assertTrue(self.client.started.wait(.5));self.assertEqual(self.client.calls[0]['_timeout'],15)


class NativeEpisodeReplies(unittest.TestCase):
    def setUp(self):
        self.number=0x20000001;self.mode='pending'
        def library(*args,**kwargs):
            if self.mode=='failure':raise TimeoutError('slow provider')
            return dict(Items=[] if self.mode!='ready' else [EPISODE_ROW],
                        TotalRecordCount=1 if self.mode!='empty' else 0,Pending=self.mode=='pending')
        self.source=SimpleNamespace(library_page=library)
        self.demand=OnDemand.__new__(OnDemand)
        self.demand.source=self.source;self.demand.items={self.number:dict(SERIES_ROW)}
        self.demand.numbers={SERIES:self.number}
        self.demand.ensure_item=lambda number:None;self.demand.title_variants=lambda number:[number]
        self.demand.images=lambda *a,**kw:{};self.demand.offer=lambda n,**kw:dict(type='offer',offerId='tivo:of.'+str(n))
        self.demand.content=lambda n,**kw:dict(type='content',contentId='tivo:ct.'+str(n))
        def remember(item):
            number=int(item['Id'],16);self.demand.items[number]=dict(item);return number
        self.demand.remember=remember
        self.demand.lock=threading.Lock();self.demand.handles=lambda request:True
    def request(self,**values):return dict(collectionId=['tivo:cl.'+str(self.number)],**values)
    def test_direct_and_season_lists_stay_open_until_pending_request_finishes(self):
        for season in (None,[4]):
            request=self.request()
            if season:request['seasonNumber']=season
            pending=self.demand.content_reply(request,0,25)
            self.assertEqual(pending['content'],[]);self.assertFalse(pending['isBottom'])
            self.mode='ready';ready=self.demand.content_reply(request,0,25)
            self.assertEqual(len(ready['content']),1);self.assertTrue(ready['isBottom']);self.mode='pending'
    def test_grouped_seasons_preserve_pending_instead_of_false_no_episodes(self):
        request=self.request(groupBy=['seasonNumber'])
        self.assertFalse(self.demand.grouped_reply(request,0,25)['isBottom'])
        self.mode='failure';self.assertFalse(self.demand.grouped_reply(request,0,25)['isBottom'])
        self.mode='ready';ready=self.demand.grouped_reply(request,0,25)
        self.assertTrue(ready['isBottom']);self.assertEqual(ready['contentGroup'][0]['count'],1)
    def test_pending_offer_query_does_not_finalize_an_empty_result(self):
        reply=self.demand.reply(self.request(type='offerSearch'))
        self.assertEqual(reply['offer'],[]);self.assertFalse(reply['isBottom'])
    def test_series_availability_survives_slow_refresh_without_inventing_offers(self):
        reply=self.demand.collection(self.number)
        self.assertTrue(reply['hasBroadbandOffers']);self.assertEqual(reply['broadbandOfferGroupForCollectionId'],[])
        self.mode='failure';self.assertTrue(self.demand.collection(self.number)['hasBroadbandOffers'])
        self.mode='empty';self.demand.items[self.number]['RecursiveItemCount']=0
        self.assertFalse(self.demand.collection(self.number)['hasBroadbandOffers'])
        self.demand.items[self.number]['_metadata_only']=True;self.mode='pending'
        self.assertFalse(self.demand.collection(self.number)['hasBroadbandOffers'])
    def test_collection_preview_without_offer_network_requires_positive_available_episodes(self):
        self.assertTrue(self.demand.collection(self.number,offers=False)['hasBroadbandOffers'])
        for changes in ({'RecursiveItemCount':0},{'RecursiveItemCount':None},{'IsMissing':True},
                        {'CanPlay':False},{'PlayAccess':'None'},{'_metadata_only':True}):
            self.demand.items[self.number]={**SERIES_ROW,**changes}
            self.assertFalse(self.demand.collection(self.number,offers=False)['hasBroadbandOffers'])


if __name__=='__main__':unittest.main(verbosity=2)
