"""A playable series keeps its offer group through transient episode fetch failures (Release52)."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
with patch.dict(sys.modules,{'jellyfin_artwork':SimpleNamespace(shared_artwork=None)}):
    from jellyfin_ondemand import OnDemand


SERIES=dict(Id='a'*32,Name='One Day at a Time',Type='Series',ProductionYear=2017,RecursiveItemCount=7)
EPISODE=dict(Id='b'*32,Name='Pilot',Type='Episode',ParentIndexNumber=1,IndexNumber=1)
PENDING=dict(Items=[],TotalRecordCount=7,StartIndex=0,Pending=True)
LOADED=dict(Items=[EPISODE],TotalRecordCount=7,StartIndex=0)


def catalog(pages):
    """OnDemand with only the collaborators collection() uses."""
    demand=object.__new__(OnDemand)
    demand.items={1:SERIES};demand.artwork=None
    demand.ensure_item=lambda n:None
    demand.title_variants=lambda n:[1]
    demand.known_episode_count=lambda item:7
    remembered={}
    def remember(item):
        remembered[2]=item;return 2
    demand.remember=remember
    demand.offer=lambda n,**kw:{'type':'offer','offerId':f'tivo:of.{n}'}
    script=list(pages)
    demand.episode_page=lambda item,offset,count:script.pop(0) if script else PENDING
    return demand


class SeriesOfferAvailabilityTest(unittest.TestCase):
    def setUp(self):
        sleeper=patch('jellyfin_ondemand.time.sleep');sleeper.start();self.addCleanup(sleeper.stop)

    def groups(self,demand):
        result=demand.collection(1)
        return result['hasBroadbandOffers'],result.get('broadbandOfferGroupForCollectionId')

    def test_loaded_episode_gives_an_offer_group(self):
        available,groups=self.groups(catalog([LOADED]))
        self.assertTrue(available);self.assertEqual(len(groups),1)

    def test_pending_then_loaded_retry_still_gives_an_offer_group(self):
        available,groups=self.groups(catalog([PENDING,LOADED]))
        self.assertTrue(available);self.assertEqual(len(groups),1)

    def test_known_series_keeps_its_offer_group_when_fetch_fails_later(self):
        demand=catalog([LOADED,PENDING,PENDING])
        self.groups(demand)
        available,groups=self.groups(demand)
        self.assertTrue(available)
        self.assertEqual(len(groups),1,'a previously playable series must not lose its offer group')

    def test_discovery_flyout_fast_path_gives_a_series_offer_group(self):
        demand=catalog([LOADED]);demand.source=SimpleNamespace(client=object())
        result=demand.collection(1,offers=False)
        self.assertTrue(result['hasBroadbandOffers'])
        self.assertEqual(len(result['broadbandOfferGroupForCollectionId']),1)

    def test_discovery_flyout_reuses_the_cached_episode_without_a_fetch(self):
        demand=catalog([LOADED]);demand.source=SimpleNamespace(client=object())
        demand.collection(1)
        demand.episode_page=lambda *args:self.fail('fast path must reuse the cached episode')
        result=demand.collection(1,offers=False)
        self.assertEqual(len(result['broadbandOfferGroupForCollectionId']),1)

    def test_discovery_flyout_without_any_episode_adds_no_offer(self):
        demand=catalog([PENDING]);demand.source=SimpleNamespace(client=object())
        result=demand.collection(1,offers=False)
        self.assertNotIn('broadbandOfferGroupForCollectionId',result)

    def test_never_loaded_series_reports_pending_without_inventing_an_offer(self):
        available,groups=self.groups(catalog([PENDING,PENDING]))
        self.assertTrue(available)
        self.assertEqual(groups,[])


if __name__ == '__main__':
    unittest.main()
