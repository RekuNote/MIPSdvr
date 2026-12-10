"""A placeholder programme row is not evidence of a usable channel guide."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import sys,threading,unittest,uuid
from unittest.mock import ANY,Mock,patch
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from guide_bridge import GuideData,usable_programme

NOW=int(datetime(2026,12,5,4,30,tzinfo=timezone.utc).timestamp())
IDS=[uuid.UUID(int=index).hex for index in range(1,4)]

def programme(identity,name='Actual programme',begin=-1800,end=1800):
    return {'ChannelId':identity,'Name':name,
            'StartDate':datetime.fromtimestamp(NOW+begin,timezone.utc).isoformat(),
            'EndDate':datetime.fromtimestamp(NOW+end,timezone.utc).isoformat()}

class UsableListings(unittest.TestCase):
    def data(self,items):
        value=object.__new__(GuideData)
        value.channels={(index,0):identity for index,identity in enumerate(IDS,1)}
        value.cache={};value.cache_lock=threading.Lock();value.refresh_channels=Mock()
        value.publish_unlisted=Mock();value.programs=Mock(return_value=items)
        return value

    def prewarm(self,data,**kwargs):
        with patch('guide_bridge.time.time',return_value=NOW):data.prewarm(**kwargs)

    def test_placeholder_rows_do_not_keep_an_unlisted_channel_visible(self):
        data=self.data([programme(IDS[0],'To be announced'),programme(IDS[1])])
        self.prewarm(data)
        data.publish_unlisted.assert_called_once_with([IDS[0],IDS[2]],listed={IDS[1]},checked_at=NOW)

    def test_blank_and_punctuation_variations_are_not_positive_listings(self):
        for title in ('','  ','---','To be announced',' TO BE ANNOUNCED. ','TBA','T.B.A.',
                      'No title available','No programme information available'):
            with self.subTest(title=title):
                self.assertFalse(usable_programme(programme(IDS[0],title),NOW,NOW+86400))

    def test_real_titles_containing_the_words_are_retained(self):
        for title in ('TBA: Behind the Scenes','The Announced Winner','No Information: A Documentary','24'):
            with self.subTest(title=title):
                self.assertTrue(usable_programme(programme(IDS[0],title),NOW,NOW+86400))

    def test_expired_outside_and_invalid_airings_are_not_recovery_evidence(self):
        for row in (programme(IDS[0],begin=-7200,end=-3600),
                    programme(IDS[0],begin=86400,end=90000),
                    programme(IDS[0],begin=1800,end=-1800),
                    {**programme(IDS[0]),'StartDate':None},
                    {**programme(IDS[0]),'EndDate':'not-a-date'}):
            with self.subTest(row=row):self.assertFalse(usable_programme(row,NOW,NOW+86400))

    def test_successful_whole_provider_of_placeholders_is_empty_guide_evidence(self):
        data=self.data([programme(identity,'To be announced') for identity in IDS])
        self.prewarm(data)
        data.publish_unlisted.assert_called_once_with(IDS,listed=set(),checked_at=NOW)

    def test_successful_empty_programme_response_is_empty_guide_evidence(self):
        data=self.data([])
        self.prewarm(data)
        data.publish_unlisted.assert_called_once_with(IDS,listed=set(),checked_at=NOW)

    def test_current_placeholder_is_hidden_despite_a_later_real_listing(self):
        data=self.data([programme(IDS[0],'To be announced'),
                        programme(IDS[0],begin=3600,end=7200),programme(IDS[1])])
        self.prewarm(data)
        data.publish_unlisted.assert_called_once_with([IDS[0],IDS[2]],listed={IDS[1]},checked_at=NOW)

    def test_partial_or_failed_refresh_does_not_replace_confirmed_state(self):
        data=self.data([]);data.programs.side_effect=[
            ValueError('Synthetic current provider window incomplete'),[programme(IDS[1])],[],[]]
        self.prewarm(data)
        data.publish_unlisted.assert_not_called()

    def test_incomplete_empty_api_page_cannot_become_complete_empty_guide_evidence(self):
        data=self.data([]);data.programs=GuideData.programs.__get__(data)
        data.source=SimpleNamespace(programs=Mock(return_value={'Items':[],'TotalRecordCount':1}))
        self.prewarm(data,windows=((0,8),))
        data.publish_unlisted.assert_not_called()

    def test_offline_current_api_window_never_publishes_empty_evidence(self):
        data=self.data([]);data.programs=GuideData.programs.__get__(data)
        data.source=SimpleNamespace(programs=Mock(side_effect=TimeoutError('fixture offline')))
        self.prewarm(data,windows=((0,8),))
        data.publish_unlisted.assert_not_called()

    def test_short_prewarm_updates_current_coverage_without_a_full_day_fetch(self):
        data=self.data([programme(IDS[1])])
        self.prewarm(data,windows=((0,8),))
        data.publish_unlisted.assert_called_once_with([IDS[0],IDS[2]],listed={IDS[1]},checked_at=NOW)

    def test_current_programme_recovery_releases_the_missing_guide_status(self):
        data=self.data([programme(IDS[0],'To be announced'),
                        programme(IDS[0],begin=3600,end=7200),programme(IDS[1])])
        self.prewarm(data,windows=((0,8),))
        self.assertIn(IDS[0],data.publish_unlisted.call_args.args[0])
        data.publish_unlisted.reset_mock()
        with patch('guide_bridge.time.time',return_value=NOW+3600):data.prewarm(windows=((0,8),))
        data.publish_unlisted.assert_called_once_with([IDS[1],IDS[2]],listed={IDS[0]},checked_at=NOW+3600)

    def test_programme_boundary_grace_is_bounded_to_one_minute(self):
        for begin,end,wanted in ((-3600,-30,True),(30,3600,True),(-3600,-90,False),(90,3600,False)):
            with self.subTest(begin=begin,end=end):
                self.assertEqual(usable_programme(programme(IDS[0],begin=begin,end=end),NOW-60,NOW+60),wanted)

    def test_active_backend_guide_refresh_keeps_previous_visibility(self):
        data=self.data([programme(IDS[1])]);data.guide_refresh_running=Mock(return_value=True)
        self.prewarm(data)
        data.publish_unlisted.assert_not_called()

    def test_guide_refresh_starting_during_fetch_keeps_previous_visibility(self):
        data=self.data([programme(IDS[1])]);data.guide_refresh_running=Mock(side_effect=[False,True])
        self.prewarm(data,windows=((0,8),))
        data.publish_unlisted.assert_not_called()

if __name__=='__main__':unittest.main(verbosity=2)
