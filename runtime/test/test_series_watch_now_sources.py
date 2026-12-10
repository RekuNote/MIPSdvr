"""Series previews expose playable episodes from every already-known edition."""
from pathlib import Path
import sys
import unittest
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_torrent_playback_branding import catalog,item


class SeriesWatchNowSources(unittest.TestCase):
    def series(self,demand,remember,n,section,count=None):
        row=item(n,'Series',path='/srv/ordinary/series',ProductionYear=2006)
        row['_server']=section
        if count is not None:row['RecursiveItemCount']=count
        number=remember(row);demand.titles.add(row)
        return number,row
    def test_empty_primary_copy_cannot_hide_playable_us_copy_in_get_this_show(self):
        demand,remember,rows,_=catalog(self)
        primary,_=self.series(demand,remember,1,'jellyfin.local',0)
        _,us=self.series(demand,remember,2,'jellyfin.2',8)
        episode=item(3,'Episode',SeriesId=us['Id']);episode['_server']='jellyfin.2'
        rows[episode['Id']]=episode
        calls=[]
        def episodes(series_id,offset,count):
            calls.append(series_id);return dict(Items=[episode],TotalRecordCount=8)
        demand.episode_page=lambda row,offset,count:episodes(row['Id'],offset,count)
        preview=demand.collection(primary,offers=False)
        self.assertTrue(preview['hasBroadbandOffers'])
        example=preview['broadbandOfferGroupForCollectionId'][0]['example']
        self.assertEqual(example['partnerInfo']['displayName'],'Jellyfin (US)')
        self.assertEqual(example['assetForAssetId']['url'],f'http://10.0.2.2:11408/vod/{episode["Id"]}.ts')
        self.assertEqual(calls,[us['Id']])
    def test_unknown_parent_count_uses_actual_episode_evidence(self):
        demand,remember,rows,_=catalog(self)
        n,parent=self.series(demand,remember,1,'jellyfin.local')
        episode=item(2,'Episode',SeriesId=parent['Id'])
        rows[episode['Id']]=episode
        demand.episode_page=lambda *a:dict(Items=[episode],TotalRecordCount=1)
        preview=demand.collection(n,offers=False)
        self.assertTrue(preview['hasBroadbandOffers'])
        self.assertEqual(len(preview['broadbandOfferGroupForCollectionId']),1)
    def test_unknown_count_and_pending_empty_page_never_invent_a_watch_offer(self):
        demand,remember,_,_=catalog(self)
        n,_=self.series(demand,remember,1,'jellyfin.local')
        demand.episode_page=lambda *a:dict(Items=[],TotalRecordCount=1,Pending=True)
        preview=demand.collection(n,offers=False)
        self.assertFalse(preview['hasBroadbandOffers'])
        self.assertNotIn('broadbandOfferGroupForCollectionId',preview)


if __name__=='__main__':unittest.main(verbosity=2)
