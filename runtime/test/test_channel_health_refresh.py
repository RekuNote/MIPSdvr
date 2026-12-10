"""Personal channel policy and bounded background work on owned fixtures only."""
import json
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import live_health
import linux_channel_health as worker
import unavailable_hides as hides

IDS=('a'*32,'b'*32,'c'*32)


class PersonalPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.data=Path(self.temp.name)
        (self.data/'jellyfin').mkdir()
        self.database=self.data/'linuxfs/runtime/db/UclDb.sqlite';self.database.parent.mkdir(parents=True)
        (self.data/'viewer-session.json').write_text(json.dumps({'running':True,'session_id':'owned-session'}))
        (self.data/'linuxfs/sessions/owned-session/run').mkdir(parents=True)
        with closing(sqlite3.connect(self.database)) as db,db:
            db.executescript('CREATE TABLE UclChannel(channelId INTEGER,majorNumber INTEGER,minorNumber INTEGER);'
                'CREATE TABLE UclChannelBodyAnnex(channelId INTEGER,bodyId INTEGER,channelBitValue INTEGER,channelBitMask INTEGER);')
            db.executemany('INSERT INTO UclChannel VALUES(?,?,NULL)',[(1001,10),(1002,20),(1003,30)])
            # Favourites bits and an unowned manual Channel List hide.
            db.executemany('INSERT INTO UclChannelBodyAnnex VALUES(?,0,?,?)',[(1001,4,4),(1003,0,6)])
        (self.data/'jellyfin/jellyfin-channel-map.tsv').write_text(''.join(f'{n} 0 {i}\n' for n,i in zip((10,20,30),IDS)))
        self.health({IDS[0]:False})
        self.empty([])
        self.calls=[];self.failed=set()
        self.enabled=patch.object(hides,'enabled',return_value=True);self.enabled.start()
        self.modules=patch.dict(sys.modules,{'linux_guest':SimpleNamespace(execute=self.execute),
            'native_channel_sync':SimpleNamespace(TCL='# existing native fixture boundary')});self.modules.start()

    def tearDown(self):
        self.modules.stop();self.enabled.stop();self.temp.cleanup()

    def health(self,values):
        (self.data/'live-channel-health.json').write_text(json.dumps({identity:{'available':value,'checked_at':time.time()} for identity,value in values.items()}))

    def empty(self,identities,checked=None):
        (self.data/'live-guide-empty.json').write_text(json.dumps({'checked_at':time.time() if checked is None else checked,'identities':identities}))

    def current(self,identities,listed,checked=None):
        (self.data/'live-guide-empty.json').write_text(json.dumps({'scope':'current',
            'checked_at':time.time() if checked is None else checked,
            'identities':identities,'listed_identities':listed}))

    def bits(self,channel):
        with closing(sqlite3.connect(self.database)) as db:
            return db.execute('SELECT channelBitValue,channelBitMask FROM UclChannelBodyAnnex WHERE channelId=?',(channel,)).fetchone()

    def set_received(self,channel,receive):
        with closing(sqlite3.connect(self.database)) as db,db:
            row=db.execute('SELECT channelBitValue,channelBitMask FROM UclChannelBodyAnnex WHERE channelId=?',(channel,)).fetchone()
            value,mask=row or (0,0);value=(value&~2)|(2 if receive else 0);mask|=2
            if row:db.execute('UPDATE UclChannelBodyAnnex SET channelBitValue=?,channelBitMask=? WHERE channelId=?',(value,mask,channel))
            else:db.execute('INSERT INTO UclChannelBodyAnnex VALUES(?,0,?,?)',(channel,value,mask))

    def execute(self,path,**kwargs):
        text=path.read_text();self.calls.append(text);output=[]
        for major,minor,receive,channel in re.findall(r'receive_owned (\d+) (\d+) ([01]).*HIDE_FAIL (\d+)',text):
            self.assertEqual(int(minor),0)  # Native NULL minor is normalized.
            if int(channel) in self.failed:output.append('HIDE_FAIL '+channel);continue
            self.set_received(int(channel),bool(int(receive)));output.append(f'HIDE_OK {channel} {receive}')
            mirror=self.data/'linuxfs/sessions/owned-session/run/opente3-channel-visibility'/channel
            if mirror.exists():mirror.write_text(receive)
        batch=hides.pending_batch(self.data)
        journal=self.data/'linuxfs/sessions'/batch['session']/'run'/batch['journal']
        journal.write_text('\n'.join(output+['HIDE_DONE'])+'\n')
        return '\n'.join(output)

    def test_opt_in_hides_only_new_unavailable_and_preserves_manual_hide_and_favourites(self):
        hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001})
        self.assertEqual(self.bits(1001),(4,6));self.assertEqual(self.bits(1003),(0,6))
        self.assertEqual(len(self.calls),1)

    def test_live_recovery_restores_only_owned_received_bit(self):
        hides.apply_live(self.data);self.health({IDS[0]:True});hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),set())
        self.assertTrue(self.bits(1001)[0]&2);self.assertTrue(self.bits(1001)[0]&4)
        self.assertEqual(self.bits(1003),(0,6))

    def test_enabled_policy_rehides_manual_reshow_and_restores_on_recovery(self):
        hides.apply_live(self.data);self.set_received(1001,True);hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.OVERRIDES),set())
        count=len(self.calls)
        for unused in range(4):hides.apply_live(self.data)
        hides.apply(self.data)
        self.assertEqual(len(self.calls),count);self.assertFalse(self.bits(1001)[0]&2)
        self.health({IDS[0]:True});hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.OVERRIDES),set())
        self.health({IDS[0]:False});hides.apply_live(self.data)
        self.assertFalse(self.bits(1001)[0]&2)

    def test_unconfirmed_guide_is_not_hidden_but_confirmed_empty_guide_is(self):
        self.health({});self.empty([IDS[0]])
        hides.apply_live(self.data);self.set_received(1001,True);hides.apply_live(self.data)
        self.empty([IDS[0]],checked=0);hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.OVERRIDES),set())
        self.assertTrue(self.bits(1001)[0]&2)
        self.empty([IDS[0]]);hides.apply_live(self.data);self.assertFalse(self.bits(1001)[0]&2)
        self.empty([]);self.health({IDS[0]:True});hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.OVERRIDES),set())

    def test_native_reshow_mirror_is_rehidden_once_before_asynchronous_sql_commit(self):
        hides.apply_live(self.data)
        (self.data/'viewer-session.json').write_text(json.dumps({'running':True,'session_id':'owned-session'}))
        mirror=self.data/'linuxfs/sessions/owned-session/run/opente3-channel-visibility/1001'
        mirror.parent.mkdir(parents=True);mirror.write_text('1')
        count=len(self.calls);hides.apply_live(self.data)
        self.assertEqual(len(self.calls),count+1)
        self.assertEqual(mirror.read_text(),'0')
        self.assertEqual(hides.state_ids(self.data,hides.OVERRIDES),set())

    def test_failed_manual_override_state_write_retains_old_ownership_until_retry(self):
        hides.apply_live(self.data);self.set_received(1001,True)
        original=hides.write_ids
        def fail(data,name,values):
            if name==hides.OVERRIDES:raise OSError('owned fixture state write failed')
            return original(data,name,values)
        with patch.object(hides,'write_ids',side_effect=fail):
            with self.assertRaises(OSError):hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001})
        count=len(self.calls);hides.apply_live(self.data);hides.apply_live(self.data)
        self.assertEqual(len(self.calls),count+1)
        self.assertEqual(hides.state_ids(self.data,hides.OVERRIDES),set())
        self.assertFalse(self.bits(1001)[0]&2)

    def test_preboot_toggle_off_preserves_favourite_override_and_manual_hides(self):
        hides.apply_live(self.data)
        with patch.object(hides,'enabled',return_value=False):hides.apply(self.data)
        self.assertEqual(self.bits(1001),(4,4));self.assertEqual(self.bits(1003),(0,6))
        self.assertEqual(hides.state_ids(self.data,hides.STATE),set())

    def test_partial_native_failure_records_only_acknowledged_ownership(self):
        self.health({IDS[0]:False,IDS[1]:False});self.failed={1002}
        with self.assertRaises(RuntimeError):hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001})
        self.failed=set();hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001,1002})
        self.health({IDS[0]:True,IDS[1]:True});self.failed={1001}
        with self.assertRaises(RuntimeError):hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001})

    def test_all_channel_failures_hide_every_eligible_channel_despite_old_show_latch(self):
        hides.write_ids(self.data,hides.OVERRIDES,{1001});self.health(dict.fromkeys(IDS,False))
        hides.apply_live(self.data)
        self.assertEqual(len(self.calls),1);self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001,1002})
        self.assertEqual(hides.state_ids(self.data,hides.OVERRIDES),set())
        self.assertEqual(self.bits(1003),(0,6))

    def test_current_missing_programme_hides_then_recovers_without_changing_manual_hide(self):
        self.health({});self.current([IDS[0]],[IDS[1]])
        hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001})
        self.assertEqual(self.bits(1001),(4,6));self.assertEqual(self.bits(1003),(0,6))
        self.current([],[IDS[0],IDS[1]])
        hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),set())
        self.assertEqual(self.bits(1001),(6,6));self.assertEqual(self.bits(1003),(0,6))

    def test_current_evidence_expiry_during_outage_does_not_leave_owned_hides_stuck(self):
        self.health({});self.current([IDS[0]],[IDS[1]])
        hides.apply_live(self.data)
        self.current([IDS[0]],[IDS[1]],checked=time.time()-181)
        hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),set())
        self.assertTrue(self.bits(1001)[0]&2);self.assertEqual(self.bits(1003),(0,6))

    def test_current_policy_rehides_manual_show_but_unknown_programme_is_not_failure(self):
        self.health({});self.current([IDS[0]],[IDS[1]])
        hides.apply_live(self.data);self.set_received(1001,True);hides.apply_live(self.data)
        self.current([],[IDS[1]])
        hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.OVERRIDES),set())
        self.assertTrue(self.bits(1001)[0]&2)
        self.current([],[IDS[0],IDS[1]])
        self.health({IDS[0]:True})
        hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.OVERRIDES),set())

    def test_complete_all_placeholder_current_coverage_hides_every_eligible_channel(self):
        self.health({});self.current(list(IDS),[])
        hides.apply_live(self.data)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001,1002})
        self.assertEqual(self.bits(1003),(0,6))

    def test_future_dated_current_evidence_is_not_used_to_hide_channels(self):
        self.health({});self.current([IDS[0]],[IDS[1]],checked=time.time()+120)
        hides.apply_live(self.data)
        self.assertEqual(self.calls,[])

    def test_tuning_selection_observes_the_same_current_evidence_expiry(self):
        from live_selection import snapshot
        self.health({});self.current([IDS[0]],[IDS[1]])
        self.assertEqual(snapshot(self.data)[2],{IDS[0]})
        self.current([IDS[0]],[IDS[1]],checked=time.time()-181)
        self.assertEqual(snapshot(self.data)[2],set())


class RefreshScheduleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.data=Path(self.temp.name)
        (self.data/'jellyfin').mkdir();self.schedule=worker.HideReconciler()
        self.path=self.data/'live-channel-health.json';self.path.write_text('{}')

    def tearDown(self):self.temp.cleanup()

    def test_revision_changes_are_coalesced_and_manual_checks_bounded(self):
        calls=[];apply=lambda data:calls.append(data)
        self.assertTrue(self.schedule.reconcile(self.data,apply,now=0))
        for number in range(1,10):
            self.path.write_text('x'*number)
            self.assertFalse(self.schedule.reconcile(self.data,apply,now=number/2))
        self.assertTrue(self.schedule.reconcile(self.data,apply,now=5))
        self.assertFalse(self.schedule.reconcile(self.data,apply,now=34.9))
        self.assertTrue(self.schedule.reconcile(self.data,apply,now=35));self.assertEqual(len(calls),3)

    def test_explicit_toggle_is_immediate_and_request_removed_only_after_success(self):
        calls=[];apply=lambda data:calls.append(data)
        self.schedule.reconcile(self.data,apply,now=0)
        request=self.data/'unavailable-hides-request';request.touch()
        self.assertTrue(self.schedule.reconcile(self.data,apply,now=.5));self.assertFalse(request.exists())
        self.assertEqual(len(calls),2)

    def test_failed_native_pass_does_not_retry_every_poll_even_as_health_changes(self):
        def fail(data):raise RuntimeError('owned fixture failure')
        request=self.data/'unavailable-hides-request';request.touch()
        with self.assertRaises(RuntimeError):self.schedule.reconcile(self.data,fail,now=0)
        self.assertTrue(request.exists())
        for at in (.5,5,15,29.9):
            self.path.write_text(str(at))
            self.assertFalse(self.schedule.reconcile(self.data,fail,now=at))
        self.assertTrue(self.schedule.reconcile(self.data,lambda data:None,now=30));self.assertFalse(request.exists())

    def test_slow_failed_native_pass_gets_a_full_quiet_retry_interval_after_completion(self):
        def fail(data):raise RuntimeError('owned slow fixture failure')
        with patch.object(worker.time,'monotonic',side_effect=(0,45)):
            with self.assertRaises(RuntimeError):self.schedule.reconcile(self.data,fail)
        self.path.write_text('changed')
        self.assertFalse(self.schedule.reconcile(self.data,fail,now=74.9))
        self.assertTrue(self.schedule.reconcile(self.data,lambda data:None,now=75))

    def test_firmware_marker_scans_bounded_chunks_then_caches_until_session_changes(self):
        session=self.data/'session';session.mkdir()
        marker=b'TOTAL for uilauncher'
        (session/'firmware.log').write_bytes(b'x'*(256*1024-5)+marker)
        self.assertFalse(self.schedule.firmware_ready(session))
        self.assertTrue(self.schedule.firmware_ready(session))
        with patch.object(Path,'open',side_effect=AssertionError('ready log should not reopen')):
            self.assertTrue(self.schedule.firmware_ready(session))
        other=self.data/'other';other.mkdir();(other/'firmware.log').write_bytes(b'not ready')
        self.assertFalse(self.schedule.firmware_ready(other))


class ProbeFairnessTests(unittest.TestCase):
    def test_all_due_classes_receive_turns_despite_a_large_failed_pool(self):
        now=10000;states={str(i):{'available':False,'checked_at':100} for i in range(20)}
        states['healthy']={'available':True,'checked_at':100};inventory=[*states,'unknown']
        turn=0;seen=[]
        for unused in range(4):
            selected,turn=live_health.next_probe(inventory,states,now,turn);seen.append(selected)
            states[selected]={'available':selected in ('healthy','unknown'),'checked_at':now}
        self.assertIn('healthy',seen);self.assertIn('unknown',seen)
        self.assertGreaterEqual(sum(name not in ('healthy','unknown') for name in seen),1)

    def test_untested_channels_get_half_the_turns(self):
        now=10000;states={'f%d'%i:{'available':False,'checked_at':100} for i in range(30)}
        states['healthy']={'available':True,'checked_at':100};inventory=[*states,*('u%d'%i for i in range(10))]
        turn=0;seen=[]
        for unused in range(8):
            selected,turn=live_health.next_probe(inventory,states,now,turn);seen.append(selected)
            states[selected]={'available':False,'checked_at':now}
        self.assertGreaterEqual(sum(name.startswith('u') for name in seen),4)
        self.assertIn('healthy',seen)

    def test_fresh_rows_are_not_probed_and_only_permitted_inventory_is_selected(self):
        states={'bad':{'available':False,'checked_at':9999},'good':{'available':True,'checked_at':9999},'other':{'available':False,'checked_at':0}}
        self.assertIsNone(live_health.next_probe(['bad','good'],states,10000)[0])
        self.assertEqual(live_health.next_probe(['new'],states,10000)[0],'new')

    def test_actual_gateway_loop_uses_fair_selector_and_releases_existing_slot(self):
        from jellyfin_media import MediaGateway
        now=10000;states={str(i):{'available':False,'checked_at':100} for i in range(20)}
        states['healthy']={'available':True,'checked_at':100};inventory=set(states)|{'unknown'}
        probes=[];rounds=0
        def sleep(seconds):
            nonlocal rounds
            if seconds==2:
                rounds+=1
                if rounds==4:raise KeyboardInterrupt()
        def probe(identity):probes.append(identity);return identity in ('healthy','unknown')
        gateway=SimpleNamespace(lock=threading.Lock(),channels=inventory,slots=threading.BoundedSemaphore(3),
            permitted=lambda identity:True,probe_channel=probe,source=SimpleNamespace(channels=lambda *args:{'Items':[{}]}))
        def mark(identity,available,reason):states[identity]={'available':available,'checked_at':now}
        with (patch.object(live_health,'read',return_value=states),patch.object(live_health,'mark',side_effect=mark),
              patch('jellyfin_media.time.sleep',side_effect=sleep),patch('jellyfin_media.time.time',return_value=now)):
            with self.assertRaises(KeyboardInterrupt):MediaGateway.recheck_unavailable(gateway)
        self.assertIn('healthy',probes);self.assertIn('unknown',probes)
        self.assertTrue(all(gateway.slots.acquire(blocking=False) for unused in range(3)))
        self.assertFalse(gateway.slots.acquire(blocking=False))


if __name__=='__main__':unittest.main(verbosity=2)
