"""Provider edits must reach native banner keys despite full future coverage."""
from pathlib import Path
import json,sys,tempfile,unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import native_epg_refresher as epg
import dvr_lineup as lineup

class CurrentRefresh(unittest.TestCase):
    def test_a_long_current_import_yields_before_the_next_batch(self):
        from types import SimpleNamespace
        entries=[{'id':str(n),'number':(n,0)} for n in range(1,13)]
        channels=[{'Id':str(n)} for n in range(1,13)]
        source=SimpleNamespace(channels=lambda *args:{'Items':channels,'TotalRecordCount':len(channels)})
        now=[100.]
        def prepare(source,path,**kwargs):
            numbers=kwargs['channel_numbers']
            return dict(numbers=numbers,channels=len(numbers),programmes=len(numbers),records={})
        def run(*args):
            now[0]+=epg.CURRENT_BUDGET+1
            return True
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(epg,'coverage',return_value={n:epg.HORIZON+10**11 for n in range(1,13)}) as coverage, \
                patch('live_selection.snapshot',return_value=([(n,0,str(n)) for n in range(1,13)],set(),{})), \
                patch.object(epg,'run_batch',side_effect=run) as run_batch, \
                patch.object(epg,'rest_after_batch'),patch.object(epg,'remember'), \
                patch.object(epg.time,'monotonic',side_effect=lambda:now[0]):
            pending,stations,programmes=epg.cycle(source,Path(folder),Mock(),prepare,lambda items:entries)
        self.assertEqual(pending,12)
        self.assertEqual(stations,epg.BATCH)
        run_batch.assert_called_once()
        coverage.assert_called_once()

    def test_sustained_imports_leave_time_for_firmware_playback(self):
        with patch.object(epg.stopping, 'wait') as wait, patch.object(epg.time, 'monotonic', return_value=100):
            for start, expected in ((99, epg.PAUSE), (80, 10), (0, 20)):
                epg.rest_after_batch(start)
                wait.assert_called_with(expected)

    def test_covered_visible_channel_is_reimported_after_provider_changes(self):
        entries=[{'number':(529,0)},{'number':(569,0)},{'number':(571,0)}]
        far=1000+epg.HORIZON
        self.assertEqual(epg.current_refresh_numbers(entries,{529:far,569:far,571:far},{529,571},1000),[529,571])
    def test_missing_native_rows_precede_covered_visible_refresh(self):
        entries=[{'number':(1,0)},{'number':(529,0)},{'number':(571,0)}]
        self.assertEqual(epg.current_refresh_numbers(entries,{529:9999999},{529},1000),[1,571,529])
    def test_unknown_selection_retains_coverage_repairs_and_ignores_subchannels(self):
        entries=[{'number':(1,0)},{'number':(2,0)},{'number':(3,1)}]
        self.assertEqual(epg.current_refresh_numbers(entries,{2:9999999},set(),1000),[1])

    def test_new_unset_stations_precede_old_visible_low_numbers(self):
        old=list(range(1,14));new=list(range(1100,1118))
        entries=[{'id':str(n),'number':(n,0)} for n in old+new]
        before=json.loads(json.dumps(entries))
        ends={n:1000+epg.HORIZON for n in old};ends.update({n:0 for n in new[:9]})
        self.assertEqual(epg.current_refresh_numbers(entries,ends,set(old),1000),new+old)
        self.assertEqual(json.loads(json.dumps(entries)),before)

    def test_zero_then_expired_coverage_precedes_covered_visible_and_keeps_selection(self):
        entries=[{'number':(n,0)} for n in (1,2,3,4,5,6,7)]+[{'number':(8,1)}]
        now=1000;far=now+epg.HORIZON
        ends={1:far,2:0,3:now,4:now-1,5:now+60,6:far,7:0}
        result=epg.current_refresh_numbers(entries,ends,{1,3,5,7,8,9999},now)
        self.assertEqual(result,[7,2,3,4,1,5])
        # Priority changes no membership: visible or due primary channels
        # remain pending; hidden covered, absent identities/subchannels do not.
        self.assertEqual(set(result),{n for n in range(1,8) if n in {1,3,5,7} or ends[n]<now+epg.LOOKAHEAD})


class StartupWait(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.data=Path(self.temp.name);self.session=self.data/'linuxfs/sessions/owned-session'
        (self.session/'etc').mkdir(parents=True)
        self.view('owned-session');self.clock=0;self.waits=[];self.cancel=False
        (self.session/'firmware.log').write_text('TOTAL for myworld\n')
        (self.session/'process.log').write_text('')
        lineup._startup_confirmed.clear()

    def view(self,lease):
        (self.data/'viewer-session.json').write_text(json.dumps({'running':True,'session_id':lease}))

    def wait(self,change=None,seconds=30):
        outer=self
        class Stop:
            def is_set(self):return outer.cancel
            def wait(self,delay):
                outer.waits.append(delay);outer.clock+=delay
                if change:change(len(outer.waits))
                return outer.cancel
        with patch.object(epg.time,'monotonic',side_effect=lambda:self.clock),\
             patch.object(lineup,'_execute_live',side_effect=AssertionError('No native SQL during incomplete startup')):
            return epg.wait_for_startup(self.data,'owned-session',Stop(),seconds)

    def test_timeout_before_ui_is_safe_defer_even_without_epg(self):
        self.assertFalse(self.wait());self.assertEqual(self.waits,[15,15])

    def test_prepared_epg_without_complete_never_becomes_ready_on_timeout(self):
        (self.session/'etc/opente3-native-epg-startup.tcl').write_text('# prepared')
        (self.session/'firmware.log').write_text('TOTAL for myworld\nTOTAL for uilauncher\n')
        self.assertFalse(self.wait());self.assertEqual(self.waits,[15,15])

    def test_epg_completion_and_ui_are_both_required_before_refresh(self):
        (self.session/'etc/opente3-native-epg-startup.tcl').write_text('# prepared')
        def advance(count):
            if count==1:(self.session/'process.log').write_text('OPENTE3_NATIVE_EPG_COMPLETE stations=2 programmes=4\n')
            if count==2:(self.session/'firmware.log').write_text('TOTAL for myworld\nTOTAL for uilauncher\n')
        self.assertTrue(self.wait(advance,seconds=45));self.assertEqual(self.waits,[15,15])

    def test_no_epg_setup_refreshes_once_original_ui_is_ready(self):
        (self.session/'firmware.log').write_text('TOTAL for myworld\nTOTAL for uilauncher\n')
        self.assertTrue(self.wait());self.assertEqual(self.waits,[])

    def test_replaced_runtime_never_accepts_old_startup(self):
        self.assertFalse(self.wait(lambda count:self.view('replacement')))
        self.assertEqual(self.waits,[15])

    def test_teardown_stop_defers_without_mutating(self):
        def stop(count):self.cancel=True
        self.assertFalse(self.wait(stop));self.assertEqual(self.waits,[15])

if __name__=='__main__':unittest.main()
