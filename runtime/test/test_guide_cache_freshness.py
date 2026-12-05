"""Resolve overlapping guide cache windows by newest complete channel facts."""
from pathlib import Path
import sys,threading,unittest,uuid
from types import SimpleNamespace
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import guide_bridge as guide

A,B=[uuid.UUID(int=n).hex for n in (1,2)]


def item(channel,name,identity=100):
    return {'Id':uuid.UUID(int=identity).hex,'ChannelId':channel,'Name':name,
            'StartDate':'2026-12-04T12:00:00Z','EndDate':'2026-12-04T13:00:00Z'}


class Freshness(unittest.TestCase):
    def data(self,entries):
        data=object.__new__(guide.GuideData)
        data.cache_lock=threading.Lock();data.cache=dict(entries)
        data.source=SimpleNamespace(programs=Mock(return_value={'Items':[],'TotalRecordCount':0}))
        return data

    def read(self,data,channels=(A,)):
        with patch.object(guide.time,'monotonic',return_value=1000):
            result=data.programs(list(channels),7200,18000)
        data.source.programs.assert_not_called()
        return result

    def test_newer_shifted_window_supersedes_old_empty_cache(self):
        fresh=item(A,'Fresh programme')
        data=self.data([(((A,),0,28800),(100,[])),(((A,),3600,32400),(900,[fresh]))])
        self.assertEqual(self.read(data),[fresh])

    def test_newer_authoritative_empty_supersedes_old_positive_cache(self):
        data=self.data([(((A,),0,28800),(100,[item(A,'Obsolete programme')])),
                        (((A,),3600,32400),(900,[]))])
        self.assertEqual(self.read(data),[])

    def test_newest_response_is_selected_per_channel_across_different_batches(self):
        old_a,old_b=item(A,'Old A'),item(B,'Only B',101)
        fresh_a=item(A,'Fresh A')
        data=self.data([(((A,B),0,28800),(100,[old_a,old_b])),
                        (((A,),3600,32400),(900,[fresh_a]))])
        self.assertEqual({row['Name'] for row in self.read(data,(A,B))},{'Fresh A','Only B'})

    def test_insertion_order_cannot_override_refresh_timestamp(self):
        fresh=item(A,'Fresh programme')
        data=self.data([(((A,),3600,32400),(900,[fresh])),(((A,),0,28800),(100,[]))])
        self.assertEqual(self.read(data),[fresh])

    def test_newer_narrow_window_does_not_claim_a_longer_requested_window(self):
        old=item(A,'Valid broad window')
        data=self.data([(((A,),0,28800),(100,[old])),
                        (((A,),10800,14400),(900,[item(A,'Only later narrow window')]))])
        self.assertEqual(self.read(data),[old])

    def test_updated_programme_with_same_id_does_not_revert_to_old_name(self):
        fresh=item(A,'Corrected provider title')
        data=self.data([(((A,),0,28800),(100,[item(A,'Old title')])),
                        (((A,),3600,32400),(900,[fresh]))])
        self.assertEqual(self.read(data)[0]['Name'],'Corrected provider title')

    def test_expired_cache_is_not_revived_by_sorting(self):
        expired=1000-guide.GuideData.STALE_SECONDS
        data=self.data([(((A,),0,28800),(expired,[item(A,'Expired programme')]))])
        with patch.object(guide.time,'monotonic',return_value=1000):
            self.assertEqual(data.programs([A],7200,18000),[])
        data.source.programs.assert_called_once()


if __name__=='__main__':unittest.main(verbosity=2)
