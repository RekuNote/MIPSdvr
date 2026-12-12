"""Partial provider outages cannot replace complete guide/empty evidence."""
from pathlib import Path
import sys,unittest,uuid
from types import SimpleNamespace
from unittest.mock import ANY,Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from guide_bridge import GuideData


def listing(identity,name='Actual programme'):
    from datetime import datetime,timedelta,timezone
    now=datetime.now(timezone.utc)
    return {'ChannelId':identity,'Name':name,'StartDate':(now-timedelta(hours=1)).isoformat(),
            'EndDate':(now+timedelta(hours=1)).isoformat()}


class Completeness(unittest.TestCase):
    def data(self,count=21):
        import threading
        data=object.__new__(GuideData)
        data.channels={(number,0):uuid.UUID(int=number).hex for number in range(1,count+1)}
        data.cache={};data.cache_lock=threading.Lock()
        data.refresh_channels=Mock()
        data.publish_unlisted=Mock()
        return data

    def test_incomplete_page_keeps_last_complete_programme_cache(self):
        data=self.data(1);identity=next(iter(data.channels.values()))
        old_key=((identity,),0,3600)
        data.cache[old_key]=(123,[{'Name':'Complete previous programme'}])
        before=dict(data.cache)
        data.source=SimpleNamespace(programs=Mock(return_value={'Items':[],'TotalRecordCount':0,'Incomplete':True}))
        with self.assertRaises(ValueError):data.programs([identity],0,3600,force=True)
        self.assertEqual(data.cache,before)

    def test_offline_first_batch_does_not_block_later_channel_refresh(self):
        data=self.data();calls=[]
        identities=list(data.channels.values())
        def programs(ids,*args,**kwargs):
            calls.append(tuple(ids))
            if identities[0] in ids:raise OSError('Synthetic provider offline')
            return [listing(identities[-1])]
        data.programs=programs
        data.prewarm()
        self.assertEqual(len(calls),8)
        self.assertEqual(sum(identities[-1] in batch for batch in calls),4)
        data.publish_unlisted.assert_not_called()

    def test_later_day_failure_does_not_discard_complete_current_coverage(self):
        data=self.data(1);identity=next(iter(data.channels.values()));calls=[]
        def programs(*args,**kwargs):
            calls.append(1)
            if len(calls)==3:raise ValueError('Incomplete provider window')
            return [listing(identity)]
        data.programs=programs
        data.prewarm()
        self.assertEqual(len(calls),4)
        data.publish_unlisted.assert_called_once_with([],listed={identity},checked_at=ANY)

    def test_complete_day_can_publish_only_genuinely_unlisted_channels(self):
        data=self.data(3);identities=list(data.channels.values())
        data.programs=Mock(return_value=[listing(identities[1])])
        data.prewarm()
        data.publish_unlisted.assert_called_once_with([identities[0],identities[2]],listed={identities[1]},checked_at=ANY)

    def test_complete_non_rebuilding_whole_guide_empty_publishes_unlisted_evidence(self):
        data=self.data(3);data.programs=Mock(return_value=[])
        data.prewarm()
        data.publish_unlisted.assert_called_once_with(list(data.channels.values()),listed=set(),checked_at=ANY)

    def test_minutely_current_window_publishes_current_coverage(self):
        data=self.data(1);identity=next(iter(data.channels.values()))
        data.programs=Mock(return_value=[listing(identity)])
        data.prewarm(windows=((0,8),))
        data.publish_unlisted.assert_called_once_with([],listed={identity},checked_at=ANY)

    def test_newer_overlapping_cache_replaces_old_empty_for_each_channel(self):
        data=self.data(2);first,second=data.channels.values()
        old={'ChannelId':second,'Id':'old-second'}
        new={'ChannelId':first,'Id':'new-first'}
        data.cache[((first,second),0,28800)]=(100,[old])
        data.cache[((first,),3600,32400)]=(200,[new])
        data.source=SimpleNamespace(programs=Mock(side_effect=AssertionError('Visible lookup must stay in RAM')))
        with patch('guide_bridge.time.monotonic',return_value=201):
            rows=data.programs([first,second],7200,10800)
        self.assertEqual({row['Id'] for row in rows},{'new-first','old-second'})

    def test_newest_authoritative_empty_does_not_resurrect_old_title(self):
        data=self.data(1);identity=next(iter(data.channels.values()))
        data.cache[((identity,),0,28800)]=(100,[{'ChannelId':identity,'Id':'old'}])
        data.cache[((identity,),3600,32400)]=(200,[])
        data.source=SimpleNamespace(programs=Mock(side_effect=AssertionError('No provider call')))
        with patch('guide_bridge.time.monotonic',return_value=201):
            self.assertEqual(data.programs([identity],7200,10800),[])

    def test_newer_narrow_window_cannot_hide_an_older_complete_window(self):
        data=self.data(1);identity=next(iter(data.channels.values()))
        data.cache[((identity,),0,28800)]=(100,[{'ChannelId':identity,'Id':'complete'}])
        data.cache[((identity,),7200,7500)]=(200,[])
        data.source=SimpleNamespace(programs=Mock(side_effect=AssertionError('No provider call')))
        with patch('guide_bridge.time.monotonic',return_value=201):
            self.assertEqual(data.programs([identity],7200,10800)[0]['Id'],'complete')


if __name__=='__main__':unittest.main(verbosity=2)
