"""Saved-series counts progress off the UI thread through existing cached pages."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import json,os,sys,tempfile,threading,time,unittest,uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from native_preview_counts import available_episodes
from native_preview_scan import Service,request,saved_number

SERIES=uuid.UUID(int=1).hex;NUMBER=0x20000001
def rows(start,count):
    return [dict(Id=uuid.UUID(int=n+2).hex,Type='Episode',SeriesId=SERIES,
        MediaSources=[dict(MediaStreams=[dict(Type='Video',Width=1920,Height=1080)])]) for n in range(start,start+count)]

def eventually(predicate):
    until=time.monotonic()+2
    while not predicate():
        if time.monotonic()>until:raise AssertionError('Count worker fixture did not finish')
        time.sleep(.002)

class BackgroundCounts(unittest.TestCase):
    def setUp(self):
        self.item=dict(Id=SERIES,Type='Series',Name='Fixture',_server='jellyfin')
        self.provider=SimpleNamespace(provider_section='jellyfin',client=SimpleNamespace(url='https://fixture.invalid',user_id='fixture',authorization='Token="fixture"'))
        self.catalog=SimpleNamespace(source=self.provider,items={NUMBER:self.item},bookmarks={str(NUMBER):dict(collectionId=f'tivo:cl.{NUMBER}')},
            episode_guide_availability=lambda row:[True] if row.get('MediaSources') and row.get('CanPlay') is not False else [],
            series_episodes=Mock(side_effect=AssertionError('No UI series scan')))
        self.published=[]

    def service(self,**options):
        service=Service(publish=lambda *args:self.published.append(args),pause=.001,**options)
        self.addCleanup(lambda:(service.close(),service.thread.join(2) if service.thread else None));return service

    def test_pending_first_page_progresses_to_verified_685_without_ui_wait(self):
        calls=[];pending=set()
        def page(series,offset,limit):
            self.assertEqual(series,SERIES);self.assertLessEqual(limit,200);calls.append(offset)
            if offset not in pending:
                pending.add(offset);return dict(Items=[],TotalRecordCount=1,Pending=True)
            return dict(Items=rows(offset,min(limit,685-offset)),TotalRecordCount=685,Pending=False)
        self.provider.episode_page=page;service=self.service()
        with patch('native_preview_scan._service',service):
            start=time.monotonic();self.assertEqual(available_episodes(self.catalog,self.item),(-1,-1));self.assertLess(time.monotonic()-start,.1)
            eventually(lambda:bool(self.published))
            self.assertEqual(available_episodes(self.catalog,self.item),(685,685))
        self.assertEqual(calls,[0,0,200,200,400,400,600,600]);self.assertEqual(self.published[0][1:],((685,685),'complete',685,685,4))
        self.catalog.series_episodes.assert_not_called()

    def test_requests_deduplicate_and_negative_results_back_off(self):
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        def page(*args):entered.set();release.wait(1);return dict(Items=[],TotalRecordCount=10,Pending=False)
        self.provider.episode_page=Mock(side_effect=page);service=self.service(retry=60)
        for _ in range(20):service.get(('key',),self.catalog,self.item,NUMBER,self.provider,'jellyfin')
        self.assertTrue(entered.wait(1));self.assertEqual(self.provider.episode_page.call_count,1);release.set()
        eventually(lambda:bool(self.published))
        for _ in range(20):service.get(('key',),self.catalog,self.item,NUMBER,self.provider,'jellyfin')
        self.assertEqual(self.provider.episode_page.call_count,1);self.assertEqual(self.published[0][2],'incomplete')

    def test_single_worker_and_queue_are_bounded(self):
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        self.provider.episode_page=lambda *args:(entered.set(),release.wait(1),dict(Items=[],TotalRecordCount=0,Pending=False))[-1]
        service=self.service();service.get(('first',),self.catalog,self.item,NUMBER,self.provider,'jellyfin');self.assertTrue(entered.wait(1))
        for n in range(30):service.get((n,),self.catalog,self.item,NUMBER,self.provider,'jellyfin')
        self.assertEqual(len(service.pending),8);release.set()

    def test_pending_deadline_and_count_bound_never_publish_available(self):
        self.provider.episode_page=lambda *args:dict(Items=[],TotalRecordCount=685,Pending=True)
        service=self.service(deadline=.01)
        result,reason,*_=service.scan(self.catalog,self.item,NUMBER,self.provider,'jellyfin')
        self.assertIsNone(result);self.assertEqual(reason,'deadline')
        self.provider.episode_page=lambda *args:dict(Items=[],TotalRecordCount=2001,Pending=False)
        self.assertEqual(service.scan(self.catalog,self.item,NUMBER,self.provider,'jellyfin')[1],'count_bound')

    def test_repeated_pages_wrong_parent_and_unknown_media_reject_final_count(self):
        service=self.service()
        self.provider.episode_page=lambda series,offset,limit:dict(Items=rows(0,2),TotalRecordCount=4,Pending=False)
        self.assertEqual(service.scan(self.catalog,self.item,NUMBER,self.provider,'jellyfin')[1],'repeated_page')
        self.provider.episode_page=lambda *args:dict(Items=[dict(rows(0,1)[0],SeriesId=uuid.UUID(int=9).hex)],TotalRecordCount=1)
        self.assertEqual(service.scan(self.catalog,self.item,NUMBER,self.provider,'jellyfin')[1],'wrong_parent')
        self.provider.episode_page=lambda *args:dict(Items=[dict(rows(0,1)[0],MediaSources=[])],TotalRecordCount=1)
        self.assertEqual(service.scan(self.catalog,self.item,NUMBER,self.provider,'jellyfin')[1],'media_unknown')

    def test_removed_bookmark_cancels_and_cannot_write_counts(self):
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        def page(*args):entered.set();release.wait(1);return dict(Items=rows(0,1),TotalRecordCount=1)
        self.provider.episode_page=page;service=self.service()
        service.get(('key',),self.catalog,self.item,NUMBER,self.provider,'jellyfin');self.assertTrue(entered.wait(1))
        self.catalog.bookmarks.clear();release.set();eventually(lambda:bool(service.states))
        self.assertEqual(self.published,[]);self.assertIsNone(service.states[('key',)]['result'])

    def test_cache_expiry_starts_one_refresh_and_keeps_prior_fact_on_partial(self):
        now=[0];service=self.service(clock=lambda:now[0],ttl=120,retry=60)
        self.provider.episode_page=Mock(return_value=dict(Items=rows(0,1),TotalRecordCount=1))
        key=('key',);job=(self.catalog,self.item,NUMBER,self.provider,'jellyfin')
        service.get(key,*job);eventually(lambda:bool(service.states))
        self.assertEqual(service.get(key,*job),(1,1));self.assertEqual(self.provider.episode_page.call_count,1)
        now[0]=121;self.provider.episode_page.return_value=dict(Items=[],TotalRecordCount=1)
        self.assertEqual(service.get(key,*job),(-1,-1));eventually(lambda:self.provider.episode_page.call_count==2 and service.active is None)
        self.assertEqual(service.states[key]['result'],(1,1));self.assertIsNone(self.published[-1][1])

    def test_unknown_owner_pending_library_or_unsaved_series_never_starts(self):
        self.provider.episode_page=Mock(side_effect=AssertionError('No unowned query'))
        self.catalog.source=SimpleNamespace(sources=[('jellyfin',self.provider)],owner={})
        with patch('native_preview_scan.Service',side_effect=AssertionError('No worker')):
            self.assertIsNone(request(self.catalog,self.item))
            self.catalog.source.owner[SERIES]=self.provider;self.provider.library_signature=lambda:('pending',)
            self.assertEqual(request(self.catalog,self.item),(-1,-1))
            self.catalog.bookmarks.clear();self.assertIsNone(request(self.catalog,self.item))

    def test_final_fact_is_published_to_existing_native_sidecar_without_next_preview(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,OPENTE3_TRANSLATION_DATA=folder):
            self.provider.episode_page=lambda *args:dict(Items=rows(0,2),TotalRecordCount=2)
            service=Service(pause=.001)
            self.addCleanup(lambda:(service.close(),service.thread.join(2) if service.thread else None))
            with patch('native_preview_scan._service',service):
                self.assertEqual(available_episodes(self.catalog,self.item),(-1,-1))
                target=Path(folder)/f'jellyfin/native-myshows-previews/{NUMBER}.counts'
                eventually(target.exists)
                self.assertEqual(target.read_text().split()[:3],['0','2','2'])
                status=target.with_suffix('.count-state.json');eventually(status.exists)
                self.assertEqual(json.loads(status.read_text())['reason'],'complete')
            service.close();service.thread.join(2)

    def test_deadline_retry_resumes_verified600_without_rechecking_prefix(self):
        now=[0];calls=[];slow=[True];service=self.service(clock=lambda:now[0],deadline=30)
        def page(series,offset,limit):
            calls.append(offset)
            if offset==600 and slow[0]:now[0]+=31;return dict(Items=[],TotalRecordCount=685,Pending=True)
            return dict(Items=rows(offset,min(limit,685-offset)),TotalRecordCount=685,Pending=False)
        self.provider.episode_page=page;job=(self.catalog,self.item,NUMBER,self.provider,'jellyfin');key=('same-account-series-library',)
        self.assertEqual(service.scan(*job,key=key),(None,'deadline',600,685,3))
        self.assertEqual(len(service.progress[key]['facts']),600)
        self.assertTrue(all(isinstance(value,tuple) and len(value)==2 for value in service.progress[key]['facts'].values()))
        now[0]+=60;slow[0]=False
        self.assertEqual(service.scan(*job,key=key),((685,685),'complete',685,685,4))
        self.assertEqual(calls,[0,200,400,600,600]);self.assertNotIn(key,service.progress)

    def test_progress_expires_and_changed_total_discards_verified_prefix(self):
        now=[0];calls=[];service=self.service(clock=lambda:now[0],deadline=30)
        def page(series,offset,limit):
            calls.append(offset)
            if offset==200:now[0]+=31;return dict(Items=[],TotalRecordCount=685,Pending=True)
            return dict(Items=rows(0,200),TotalRecordCount=685,Pending=False)
        self.provider.episode_page=page;job=(self.catalog,self.item,NUMBER,self.provider,'jellyfin');key=('key',)
        self.assertEqual(service.scan(*job,key=key)[1],'deadline');now[0]+=301
        self.assertEqual(service.scan(*job,key=key)[1],'deadline');self.assertEqual(calls,[0,200,0,200])
        self.provider.episode_page=lambda *args:dict(Items=[],TotalRecordCount=686,Pending=False)
        self.assertEqual(service.scan(*job,key=key)[1],'total_changed');self.assertNotIn(key,service.progress)

    def test_focused_request_auto_retries_retained_prefix_without_another_ui_request(self):
        now=[0];slow=[True];calls=[];service=self.service(clock=lambda:now[0],deadline=30,retry=60)
        def page(series,offset,limit):
            calls.append(offset)
            if offset==600 and slow[0]:now[0]+=31;return dict(Items=[],TotalRecordCount=685,Pending=True)
            return dict(Items=rows(offset,min(limit,685-offset)),TotalRecordCount=685)
        self.provider.episode_page=page;key=('key',);job=(self.catalog,self.item,NUMBER,self.provider,'jellyfin')
        service.get(key,*job);eventually(lambda:len(self.published)==1 and service.active is None)
        self.assertEqual(self.published[0][2],'deadline');slow[0]=False;now[0]=91;service.wake.set()
        eventually(lambda:len(self.published)==2 and service.active is None)
        self.assertEqual(self.published[1][1],(685,685));self.assertEqual(calls,[0,200,400,600,600])
        self.assertEqual(service.states[key]['attempts'],2)

    def test_auto_retry_attempt_limit_and_latest_request_lease_are_finite(self):
        now=[0];service=self.service(clock=lambda:now[0],deadline=30,retry=60,attempts=3,lease=240)
        def page(*args):now[0]+=31;return dict(Items=[],TotalRecordCount=685,Pending=True)
        self.provider.episode_page=Mock(side_effect=page);key=('key',);job=(self.catalog,self.item,NUMBER,self.provider,'jellyfin')
        service.get(key,*job);eventually(lambda:len(self.published)==1 and service.active is None)
        for expected in (2,3):
            now[0]=service.states[key]['retry'];service.wake.set()
            eventually(lambda:len(self.published)==expected and service.active is None)
        now[0]=service.states[key]['retry'];service.wake.set();time.sleep(.03)
        self.assertEqual(self.provider.episode_page.call_count,3);self.assertIsNone(service.states[key]['again'])
        service2=self.service(clock=lambda:now[0],deadline=30,retry=60,lease=10)
        service2.get(key,*job);eventually(lambda:service2.active is None and bool(service2.states))
        now[0]=service2.states[key]['retry'];service2.wake.set();time.sleep(.03)
        self.assertEqual(service2.states[key]['attempts'],1);self.assertIsNone(service2.states[key]['again'])

if __name__=='__main__':unittest.main()
