import json
from contextlib import closing
import tempfile
import time
import unittest
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

from unavailable_hides import unavailable_numbers
import unavailable_hides as hides

IDS = ['a' * 32, 'b' * 32, 'c' * 32]


class UnavailableNumbersTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.data = Path(self.folder.name)
        (self.data / 'jellyfin').mkdir()
        (self.data / 'jellyfin/jellyfin-channel-map.tsv').write_text(
            ''.join(f'{n} x {identity}\n' for n, identity in enumerate(IDS, 101)))

    def tearDown(self):
        self.folder.cleanup()

    def write(self, health=(), empty=()):
        (self.data / 'live-channel-health.json').write_text(json.dumps(
            {i: {'available': False, 'checked_at': time.time(), 'reason': 'probe'} for i in health}))
        (self.data / 'live-guide-empty.json').write_text(json.dumps(
            {'checked_at': time.time(), 'identities': list(empty)}))

    def test_some_dimmed_channels_are_hidden(self):
        self.write(health=[IDS[0]], empty=[IDS[1]])
        self.assertEqual(unavailable_numbers(self.data), {101, 102})

    def test_jellyfin_outage_never_hides_every_channel(self):
        # Jellyfin stopped: every channel unlisted -> the TiVo showed "No TV Channels (W15)".
        self.write(empty=IDS)
        self.assertEqual(unavailable_numbers(self.data), set())
        self.write(health=IDS[:2], empty=IDS[2:])
        self.assertEqual(unavailable_numbers(self.data), set())


class LiveBatchOwnershipTest(unittest.TestCase):
    """Execute generated native operations against owned SQL/journal fixtures."""
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.data=Path(self.temp.name)
        (self.data/'jellyfin').mkdir()
        self.database=self.data/'linuxfs/runtime/db/UclDb.sqlite'
        self.database.parent.mkdir(parents=True)
        self.session='owned-session'
        (self.data/'viewer-session.json').write_text(json.dumps({'running':True,'session_id':self.session}))
        (self.data/'linuxfs/sessions'/self.session/'run').mkdir(parents=True)
        with closing(sqlite3.connect(self.database)) as db,db:
            db.executescript('CREATE TABLE UclChannel(channelId INTEGER,majorNumber INTEGER,minorNumber INTEGER);'
                'CREATE TABLE UclChannelBodyAnnex(channelId INTEGER,bodyId INTEGER,channelBitValue INTEGER,channelBitMask INTEGER);')
            # Exactly 479 new unavailable channels, a manually hidden unavailable
            # channel and one healthy station: the reported large-lineup shape.
            db.executemany('INSERT INTO UclChannel VALUES(?,?,0)',[(1000+n,n) for n in range(1,482)])
            db.executemany('INSERT INTO UclChannelBodyAnnex VALUES(?,0,?,?)',[(1001,4,4),(1480,0,6)])
        mapping=''.join(f'{n} 0 {n:032x}\n' for n in range(1,482))
        (self.data/'jellyfin/jellyfin-channel-map.tsv').write_text(mapping)
        self.health(False)
        self.calls=[];self.fail=set();self.timeout_after=None;self.timeout_done=False
        self.last_journal=None;self.last_operations=[]
        self.enabled=patch.object(hides,'enabled',return_value=True);self.enabled.start()
        self.modules=patch.dict(sys.modules,{'linux_guest':SimpleNamespace(execute=self.execute),
            'native_channel_sync':SimpleNamespace(TCL='# Native fixture boundary')});self.modules.start()

    def tearDown(self):
        self.modules.stop();self.enabled.stop();self.temp.cleanup()

    def health(self,available):
        (self.data/'live-channel-health.json').write_text(json.dumps({f'{n:032x}':{
            'available':available if n<=480 else True,'checked_at':time.time()} for n in range(1,482)}))

    def received(self,channel):
        with closing(sqlite3.connect(self.database)) as db:
            row=db.execute('SELECT channelBitValue,channelBitMask FROM UclChannelBodyAnnex WHERE channelId=?',(channel,)).fetchone()
        return not row or not row[1]&2 or bool(row[0]&2)

    def set_received(self,channel,receive):
        with closing(sqlite3.connect(self.database)) as db,db:
            row=db.execute('SELECT channelBitValue,channelBitMask FROM UclChannelBodyAnnex WHERE channelId=?',(channel,)).fetchone()
            value,mask=row or (0,0);value=(value&~2)|(2 if receive else 0);mask|=2
            if row:db.execute('UPDATE UclChannelBodyAnnex SET channelBitValue=?,channelBitMask=? WHERE channelId=?',(value,mask,channel))
            else:db.execute('INSERT INTO UclChannelBodyAnnex VALUES(?,0,?,?)',(channel,value,mask))

    def execute(self,path,timeout,session_id):
        self.assertEqual(timeout,45);self.assertEqual(session_id,self.session)
        text=path.read_text();self.calls.append(text)
        operations=[tuple(map(int,row)) for row in re.findall(
            r'receive_owned (\d+) (\d+) ([01]).*HIDE_FAIL (\d+)',text)]
        self.assertGreater(len(operations),0);self.assertLessEqual(len(operations),12)
        batch=hides.pending_batch(self.data)
        self.assertIsNotNone(batch)  # Durable intent exists before any native write.
        self.last_journal=self.data/'linuxfs/sessions'/batch['session']/'run'/batch['journal']
        journal=['HIDE_START 45 /etc/opente3-live-probe-owned.tcl']
        self.last_operations=operations
        limit=len(operations) if self.timeout_after is None else self.timeout_after
        for major,minor,receive,channel in operations[:limit]:
            self.assertEqual(major,channel-1000);self.assertEqual(minor,0)
            if channel in self.fail:journal.append(f'HIDE_FAIL {channel}')
            else:
                self.set_received(channel,bool(receive));journal.append(f'HIDE_OK {channel} {receive}')
            self.last_journal.write_text('\n'.join(journal)+'\n')
        if self.timeout_after is None or self.timeout_done:journal.append('HIDE_DONE')
        self.last_journal.write_text('\n'.join(journal)+'\n')
        if self.timeout_after is not None:raise subprocess.TimeoutExpired('owned fixture',timeout)
        return ''  # Ownership must come from the durable journal, not stdout.

    def small(self):
        # Retain two unhealthy visible channels and the manual hide.
        with closing(sqlite3.connect(self.database)) as db,db:
            db.execute('DELETE FROM UclChannel WHERE channelId>1002 AND channelId<>1480 AND channelId<>1481')

    def finish_pending(self):
        with self.last_journal.open('a') as journal:
            for major,minor,receive,channel in self.last_operations[self.timeout_after:]:
                self.set_received(channel,bool(receive));journal.write(f'HIDE_OK {channel} {receive}\n')
            journal.write('HIDE_DONE\n')
        self.timeout_after=None

    def test_large_lineup_uses_forty_acknowledged_batches_and_recovers_only_owned_hides(self):
        observed=[];original=hides.write_ids
        def save(data,name,values):
            result=original(data,name,values)
            if name==hides.STATE and self.calls:observed.append(len(set(values)))
            return result
        with patch.object(hides,'write_ids',side_effect=save):hides.apply_live(self.data)
        self.assertEqual(len(self.calls),40)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),set(range(1001,1480)))
        self.assertIn(12,observed);self.assertIn(24,observed)
        self.assertFalse(self.received(1480));self.assertTrue(self.received(1481))
        self.health(True);hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),set())
        self.assertTrue(all(self.received(n) for n in range(1001,1480)))
        self.assertFalse(self.received(1480))
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute('SELECT channelBitValue,channelBitMask FROM UclChannelBodyAnnex WHERE channelId=1001').fetchone(),(6,6))

    def test_timeout_retains_partial_acknowledgments_and_never_starts_a_second_live_writer(self):
        self.small();self.timeout_after=1
        with patch.object(hides,'batch_running',return_value=True):
            with self.assertRaises(RuntimeError):hides.apply_live(self.data)
            self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001})
            self.assertTrue((self.data/hides.PENDING).is_file())
            with self.assertRaises(RuntimeError):hides.apply_live(self.data)
        self.assertEqual(len(self.calls),1)
        self.finish_pending();hides.apply_live(self.data)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001,1002})
        self.health(True);hides.apply_live(self.data)
        self.assertTrue(self.received(1001));self.assertTrue(self.received(1002));self.assertFalse(self.received(1480))

    def test_dead_tcl_in_same_session_settles_only_acks_then_allows_a_retry(self):
        self.small();self.timeout_after=1
        with patch.object(hides,'batch_running',return_value=False):
            with self.assertRaises(RuntimeError):hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001})
        self.assertFalse((self.data/hides.PENDING).exists())
        self.timeout_after=None;hides.apply_live(self.data)
        self.assertEqual(len(self.calls),2);self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001,1002})

    def test_new_session_replays_old_acks_without_waiting_for_old_namespace(self):
        self.small();self.timeout_after=1
        with patch.object(hides,'batch_running',return_value=True):
            with self.assertRaises(RuntimeError):hides.apply_live(self.data)
        self.session='next-owned-session'
        (self.data/'viewer-session.json').write_text(json.dumps({'running':True,'session_id':self.session}))
        (self.data/'linuxfs/sessions'/self.session/'run').mkdir(parents=True)
        self.timeout_after=None
        with self.assertRaises(RuntimeError):hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001})
        hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001,1002})

    def test_preboot_after_dead_session_recovers_acks_and_continues(self):
        self.small();self.timeout_after=1
        with patch.object(hides,'batch_running',return_value=True):
            with self.assertRaises(RuntimeError):hides.apply_live(self.data)
        (self.data/'viewer-session.json').write_text(json.dumps({'running':False,'session_id':self.session}))
        hides.apply(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001,1002})
        self.assertFalse(self.received(1480));self.assertFalse((self.data/hides.PENDING).exists())

    def test_manual_show_override_wins_when_old_ack_is_replayed(self):
        self.small();self.timeout_after=1
        with patch.object(hides,'batch_running',return_value=True):
            with self.assertRaises(RuntimeError):hides.apply_live(self.data)
        self.finish_pending();self.set_received(1001,True)
        hides.write_ids(self.data,hides.OVERRIDES,{1001})
        hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1002})
        self.assertTrue(self.received(1001));self.assertEqual(len(self.calls),1)

    def test_failed_ownership_write_after_native_success_recovers_from_saved_journal(self):
        self.small();original=hides.write_ids;fail=[True]
        def save(data,name,values):
            if name==hides.STATE and self.calls and fail[0]:
                fail[0]=False;raise OSError('Owned fixture disk error')
            return original(data,name,values)
        with patch.object(hides,'write_ids',side_effect=save):
            with self.assertRaises(OSError):hides.apply_live(self.data)
        self.assertTrue((self.data/hides.PENDING).exists())
        hides.apply_live(self.data)
        self.assertEqual(len(self.calls),1);self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001,1002})

    def test_timeout_after_final_ack_keeps_ownership_without_repeating_native_calls(self):
        self.small();self.timeout_after=2;self.timeout_done=True
        with self.assertRaises(subprocess.TimeoutExpired):hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001,1002})
        self.assertFalse((self.data/hides.PENDING).exists())
        self.timeout_after=None;hides.apply_live(self.data);self.assertEqual(len(self.calls),1)

    def test_restore_timeout_retires_only_acknowledged_owned_hides(self):
        self.small();hides.apply_live(self.data);self.health(True);self.timeout_after=1
        with patch.object(hides,'batch_running',return_value=True):
            with self.assertRaises(RuntimeError):hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1002})
        self.assertTrue(self.received(1001));self.assertFalse(self.received(1002))
        self.finish_pending();hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),set())
        self.assertFalse(self.received(1480));self.assertEqual(len(self.calls),2)

    def test_current_policy_is_read_between_batches_instead_of_using_a_stale_large_plan(self):
        original=self.execute
        def update(path,**kwargs):
            result=original(path,**kwargs)
            if len(self.calls)==1:self.health(True)
            return result
        with patch.dict(sys.modules,{'linux_guest':SimpleNamespace(execute=update)}):hides.apply_live(self.data)
        self.assertEqual(len(self.calls),2)  # First12 hides, then the same12 restores.
        self.assertEqual(hides.state_ids(self.data,hides.STATE),set())
        self.assertTrue(all(self.received(n) for n in range(1001,1480)))
        self.assertFalse(self.received(1480))

    def test_manual_hide_during_a_large_import_is_not_claimed_by_a_later_batch(self):
        original=self.execute
        def update(path,**kwargs):
            result=original(path,**kwargs)
            if len(self.calls)==1:self.set_received(1013,False)
            return result
        with patch.dict(sys.modules,{'linux_guest':SimpleNamespace(execute=update)}):hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),set(range(1001,1480))-{1013})
        self.health(True);hides.apply_live(self.data)
        self.assertFalse(self.received(1013));self.assertFalse(self.received(1480))

    def test_stdout_without_a_durable_ack_cannot_claim_channel_ownership(self):
        self.small()
        def output_only(path,**kwargs):
            self.calls.append(path.read_text());return 'HIDE_OK 1001 0\nHIDE_OK 1002 0\n'
        with patch.dict(sys.modules,{'linux_guest':SimpleNamespace(execute=output_only)}):
            with self.assertRaises(RuntimeError):hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),set())
        self.assertTrue(self.received(1001));self.assertTrue((self.data/hides.PENDING).exists())

    def test_invalid_saved_batch_is_rejected_before_any_native_mutation(self):
        self.small()
        hides.write_state(self.data,hides.PENDING,dict(session=self.session,
            journal='opente3-auto-hide-'+'0'*32+'.log',plan=[[1001,1,0,0],[1001,2,0,0]]))
        with self.assertRaises(ValueError):hides.apply_live(self.data)
        self.assertEqual(self.calls,[]);self.assertTrue(self.received(1001))

    def test_definite_native_failure_does_not_claim_the_rejected_channel(self):
        self.small();self.fail={1002}
        with self.assertRaises(RuntimeError):hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001})
        self.fail.clear();hides.apply_live(self.data)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),{1001,1002})

    def test_another_policy_worker_cannot_launch_tcl_while_lock_is_held(self):
        self.small()
        with hides.live_lock(self.data):
            with self.assertRaises(RuntimeError):hides.apply_live(self.data)
        self.assertEqual(self.calls,[])

    def test_runtime_liveness_requires_matching_namespace_and_exact_unique_script(self):
        batch={'session':self.session};start=(45,'/etc/opente3-live-probe-owned.tcl')
        with patch.object(Path,'read_text',return_value='{"child_pid":123}'),\
             patch.object(hides,'runtime_session',return_value=(self.session,True)),\
             patch.object(Path,'is_file',return_value=True),patch('os.readlink',return_value='pid:[456]'):
            with patch.object(Path,'read_bytes',return_value=b'/tvbin/tivosh\0/etc/opente3-live-probe-owned.tcl\0'):
                self.assertTrue(hides.batch_running(self.data,batch,start))
            with patch.object(Path,'read_bytes',side_effect=FileNotFoundError):
                self.assertFalse(hides.batch_running(self.data,batch,start))
            with patch.object(Path,'read_bytes',return_value=b'/tvbin/tivosh\0/etc/unrelated.tcl\0'):
                self.assertFalse(hides.batch_running(self.data,batch,start))
            with patch.object(Path,'read_bytes',side_effect=PermissionError):
                self.assertIsNone(hides.batch_running(self.data,batch,start))
            with patch('os.readlink',side_effect=['pid:[1]','pid:[2]']):
                self.assertIsNone(hides.batch_running(self.data,batch,start))

    def test_unknown_start_blocks_duplicate_writer_but_ended_session_does_not(self):
        batch={'session':self.session}
        self.assertIsNone(hides.batch_running(self.data,batch,None))
        (self.data/'viewer-session.json').write_text(json.dumps({'running':False,'session_id':self.session}))
        self.assertFalse(hides.batch_running(self.data,batch,None))


if __name__ == '__main__':
    unittest.main()
