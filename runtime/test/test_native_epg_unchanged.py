"""The guide updater rests when nothing changed."""
from pathlib import Path
import sqlite3,sys,tempfile,threading,time,types,unittest
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import local_channels_setup as local
import native_epg_refresher as epg

NOW=1_800_000_000
SHOWS=[(NOW-600,NOW+3000,'one'),(NOW+3000,NOW+9000,'two')]


class Unchanged(unittest.TestCase):
    def setUp(self):epg.imported_rows.clear();epg.repaired.clear()
    def test_first_import_then_rest(self):
        ends={7:NOW+9000};self.assertFalse(epg.unchanged(7,SHOWS,ends,NOW));epg.remember({7:SHOWS},NOW);self.assertTrue(epg.unchanged(7,SHOWS,ends,NOW))
    def test_changed_or_new_listing_is_imported(self):
        epg.remember({7:SHOWS},NOW);ends={7:NOW+9000}
        self.assertFalse(epg.unchanged(7,[SHOWS[0],(NOW+3300,NOW+9000,'two, later')],ends,NOW));self.assertFalse(epg.unchanged(7,SHOWS+[(NOW+9000,NOW+9900,'three')],ends,NOW))
    def test_lost_native_listings_are_repaired_but_not_forever(self):
        epg.remember({7:SHOWS},NOW);self.assertFalse(epg.unchanged(7,SHOWS,{},NOW));self.assertTrue(epg.unchanged(7,SHOWS,{},NOW+600));self.assertFalse(epg.unchanged(7,SHOWS,{},NOW+epg.REPAIR_AGE))
    def test_a_gap_in_the_provider_is_not_a_fault(self):
        gap=[SHOWS[0],(NOW+6000,NOW+9000,'after a gap')];epg.remember({7:gap},NOW);self.assertTrue(epg.unchanged(7,gap,{7:NOW+3000},NOW))
    def test_old_lines_are_forgotten(self):
        epg.remember({7:SHOWS},NOW);epg.remember({7:[(NOW+90000,NOW+93600,'new')]},NOW+90000);self.assertEqual(list(epg.imported_rows[7]),['new'])

    def test_second_cycle_runs_no_import(self):
        runs=[];now=int(time.time());shows={n:[(now-600,now+20*3600,f'show {n}')] for n in range(1,15)}
        entries=[{'number':(n,0)} for n in shows];page={'Items':entries,'TotalRecordCount':len(entries)}
        def prepare(source,script,hours,channel_numbers,start=None,skip=None):
            found={n:shows[n] for n in channel_numbers if not (skip and skip(n,shows[n]))}
            return dict(channels=len(found),programmes=len(found),numbers=list(found),records=found)
        def cycle():
            runs.clear()
            with mock.patch.object(epg,'coverage',return_value={n:now+20*3600 for n in shows}),mock.patch.object(epg,'run_batch',lambda e,s:runs.append(1) or True),\
                    mock.patch.object(epg,'PAUSE',0),mock.patch.object(epg,'HORIZON',0),mock.patch.dict(sys.modules,live_selection=types.SimpleNamespace(snapshot=lambda d:([(n,0,'x') for n in shows],set(),set()))):
                return epg.cycle(types.SimpleNamespace(channels=lambda a,b:page),Path('.'),None,prepare,lambda items:items)
        self.assertEqual(cycle(),(14,14,14));self.assertEqual(len(runs),3);self.assertEqual(cycle(),(14,0,0));self.assertEqual(runs,[])
        shows[5]=[(now-600,now+20*3600,'renamed')];self.assertEqual(cycle(),(14,1,1));self.assertEqual(len(runs),1)


class LocalGuide(unittest.TestCase):
    def manager(self,state='Idle',age=9*3600,installed=True):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);root=Path(folder.name);self.calls=[];self.done=threading.Event()
        ended=time.strftime('%Y-%m-%dT%H:%M:%S.0000000Z',time.gmtime(time.time()-age))
        class Api:
            def __init__(api,token):self.assertEqual(token,'owned')
            def call(api,path,method='GET',**_):
                self.calls.append((method,path));return [dict(Key='RefreshGuide',Id='g',State=state,LastExecutionResult=dict(EndTimeUtc=ended))]
        manager=local.Manager(root/'state',root/'public',root/'cache',api_factory=Api,start_worker=False);manager.values['installed']=installed
        (root/'state/credentials.json').write_text('{"admin_token":"owned"}');return manager
    def ask(self,manager):
        result=manager.dispatch({'action':'refresh_guide'})
        for thread in threading.enumerate():
            if thread.name=='Local guide refresh':thread.join(5)
        return result
    def test_old_guide_is_refreshed_once_without_a_restart(self):
        manager=self.manager();self.assertEqual(self.ask(manager),{'requested':True});self.assertEqual(self.calls[-1],('POST','ScheduledTasks/Running/g'))
        self.assertFalse(manager.changed.is_set());self.assertEqual(self.ask(manager),{'requested':False});self.assertEqual(len(self.calls),2)
    def test_fresh_or_running_guide_is_left_alone(self):
        for options in (dict(age=600),dict(state='Running')):
            self.ask(self.manager(**options));self.assertEqual([m for m,_ in self.calls],['GET'])
    def test_not_installed(self):
        with self.assertRaises(local.LocalChannelsError):self.manager(installed=False).refresh_guide()


if __name__=='__main__':unittest.main()
