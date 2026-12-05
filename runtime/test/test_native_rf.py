"""Original Tcl/SQLite contracts for persistent virtual-board RF metadata."""
from pathlib import Path
import re
import os
import sqlite3
import sys
import tempfile
import tkinter
import unittest
from unittest.mock import patch
from types import SimpleNamespace

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
import native_rf
import jellyfin_guide
import native_channel_sync
import dvr_lineup

IDENTITY='a'*32
BITS=2099482


class Migration(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.database=self.root/'npk.sqlite'
        self.map=self.root/'map';self.map.write_text('72\t0\t'+IDENTITY+'\n')
        self.auth=self.root/'authorized';self.auth.touch();self.backups=self.root/'backups'
        self.db=sqlite3.connect(self.database,isolation_level=None);self.addCleanup(self.db.close)
        self.db.executescript('''
CREATE TABLE CsChannel(channelSourceId INTEGER,channelId INTEGER,majorNumber INTEGER,minorNumber INTEGER,channelBits INTEGER,sourceType INTEGER,connectorType INTEGER);
CREATE TABLE MergedChannel(channelId INTEGER,cs1channelId INTEGER,majorNumber INTEGER,minorNumber INTEGER,channelBits INTEGER,stationId INTEGER);
CREATE TABLE CsAtscV2NetworkInfo(channelSourceId INTEGER,channelId INTEGER,carrierFrequency INTEGER,programNumber INTEGER,transportStreamId INTEGER,eModulation INTEGER,fHasCaDescriptor INTEGER);
INSERT INTO CsChannel VALUES(1,62,72,-1,2099482,2,2);
INSERT INTO MergedChannel VALUES(541655039,62,72,-1,2099482,999);
''')
        self.tcl=tkinter.Tcl();self.output=[];self.reader=None;self.sql=[];self.calls=[]
        self.commit=True;self.ack='CREATE_REAL_FAILURE';self.after_hook=lambda:None
        self.tcl.eval('rename puts originalPuts;set env(OPENTE3_NATIVE_TUNERS) 1')
        def puts(*args):
            if len(args)==1:self.output.append(str(args[0]));return ''
            return self.tcl.call('originalPuts',*args)
        self.tcl.createcommand('puts',puts)
        self.tcl.eval(native_rf.MIGRATION_TCL.replace('/run/opente3-jellyfin-live-tv-authorized',self.auth.as_posix()).replace(
            '/etc/opente3-jellyfin-channel-map.tsv',self.map.as_posix()).replace(
            '/run/opente3-native-rf-migration',self.backups.as_posix()))
        self.tcl.createcommand('sqlite3',self.open_sql)
        self.tcl.createcommand('tvidl',lambda operation,value:value)
        self.tcl.createcommand('tvbus',self.bus)
        self.spec=('72.0',(dvr_lineup.frequency(72),IDENTITY))
    def pairs(self,value):
        parts=self.tcl.splitlist(value) if not isinstance(value,tuple) else value
        return dict(zip(parts[::2],parts[1::2]))
    def open_sql(self,*args):
        self.assertEqual(args,('rf','/db/NpkDb.sqlite','-create','0'))
        self.reader=sqlite3.connect(self.database,isolation_level=None)
        self.tcl.createcommand('rf',self.sql_command);return ''
    def sql_command(self,operation,*args):
        if operation=='close':self.reader.close();self.reader=None;return ''
        if operation=='timeout':return ''
        query=args[0];self.sql.append(query)
        bindings={name:self.tcl.getvar(name) for name in set(re.findall(r'\$([A-Za-z_][A-Za-z0-9_]*)',query))}
        cursor=self.reader.execute(query,bindings);rows=cursor.fetchall()
        if operation=='onecolumn':return '' if not rows else rows[0][0]
        self.assertEqual(operation,'eval')
        if len(args)==3:
            array,body=args[1:]
            for row in rows:
                for column,value in zip(cursor.description,row):self.tcl.setvar(array+'('+column[0]+')',value)
                self.tcl.eval(body)
            return ''
        return tuple('' if cell is None else cell for row in rows for cell in row)
    def definition(self):
        merged=self.db.execute('SELECT channelId,channelBits,stationId FROM MergedChannel WHERE majorNumber=72 AND minorNumber=-1').fetchone()
        value=('.type','TvNpkChannelDefinition','idChannel',merged[0],'channelBits',merged[1],
            'idStation',merged[2],'channelNumber',('.type','TvBusChannelNumberV2','major',72),
            'eSourceType','CABLE','eConnector','RF_2','strCallSign','PRIVATE_TITLE')
        network=self.db.execute('SELECT carrierFrequency,programNumber,transportStreamId,eModulation,fHasCaDescriptor FROM CsAtscV2NetworkInfo WHERE channelSourceId=1 AND channelId=62').fetchone()
        if network:
            child=('.type','TvNpkChannelDefinitionAtscV2','carrierFrequency',network[0],'programNumber',network[1],
                'transportStreamId',network[2],'eModulation',network[3],'fHasCaDescriptor',network[4])
            # Actual original ChannelFind uses this depth3 singleton shape.
            value+=('networkInfo',('.type','TvNpkChannelDefinitionNetworks','vNetworks',(child,)))
        return value
    def bus(self,operation,protocol,raw):
        self.assertIsNone(self.reader,'Close query-only SQL before original IPC')
        self.assertEqual(operation,'simplecall');self.calls.append(protocol)
        if protocol=='TvNpkChannelFindQuery':
            return ('.type','TvNpkChannelFindResult','eStatus','OK','vChannels',(self.definition(),))
        self.assertEqual(protocol,'TvNpkChannelCreateRealQuery')
        request=self.pairs(raw);channel=self.pairs(request['channel']);network=self.pairs(channel['networkInfo'])
        self.assertEqual(int(channel['idChannel']),62,'Original source key, never merged ID')
        folder=self.backups/'72.0-62'
        self.assertTrue((folder/'before.idl').is_file());self.assertTrue((folder/'request.idl').is_file())
        self.assertEqual((folder/'stages').read_text(),'native_save\n')
        if self.commit:
            bits=int(channel['channelBits'])
            self.db.execute('UPDATE CsChannel SET channelBits=? WHERE channelSourceId=1 AND channelId=62',(bits,))
            # Genuine UCL user overrides preserve effective received/favorite/
            # hidden/KidZone state while the source acquires DIGITAL.
            self.db.execute('UPDATE MergedChannel SET channelBits=channelBits|4096 WHERE cs1channelId=62')
            self.db.execute('DELETE FROM CsAtscV2NetworkInfo WHERE channelSourceId=1 AND channelId=62')
            self.db.execute('INSERT INTO CsAtscV2NetworkInfo VALUES(1,62,?,?,?,?,?)',(
                int(network['carrierFrequency']),int(network['programNumber']),int(network['transportStreamId']),16,0))
        self.after_hook()
        return ('.type','TvNpkChannelResult','eStatus',self.ack)
    def migrate(self):return self.tcl.call('opente3RfMigrate',self.spec)
    def set_healthy(self):
        self.db.execute('UPDATE CsChannel SET channelBits=channelBits|4096')
        self.db.execute('UPDATE MergedChannel SET channelBits=channelBits|4096')
        self.db.execute('INSERT INTO CsAtscV2NetworkInfo VALUES(1,62,513000000,1,1,16,0)')
    def test_committed_source_update_verified_despite_stock_ack_failure(self):
        self.migrate();self.assertEqual(self.calls.count('TvNpkChannelCreateRealQuery'),1)
        self.assertEqual(self.db.execute('SELECT channelId,cs1channelId,channelBits FROM MergedChannel').fetchone(),(541655039,62,BITS|4096))
        self.assertIn('updated=1','\n'.join(self.output));self.assertNotIn('PRIVATE_TITLE','\n'.join(self.output))
        self.assertFalse(any(re.search(r'\b(INSERT|UPDATE|DELETE|REPLACE)\b',q,re.I) for q in self.sql))
        self.assertEqual((self.backups/'72.0-62').stat().st_mode&0o777,0o700)
        self.assertEqual((self.backups/'72.0-62/before.idl').stat().st_mode&0o777,0o600)
    def test_original_success_ack_also_requires_commit_readback(self):
        self.ack='OK';self.migrate();self.assertIn('updated=1','\n'.join(self.output))
    def test_no_commit_is_not_treated_as_success_or_retried(self):
        self.commit=False
        with self.assertRaises(tkinter.TclError):self.migrate()
        self.assertNotIn('updated=1','\n'.join(self.output))
        with self.assertRaises(tkinter.TclError):self.migrate()
        self.assertEqual(self.calls.count('TvNpkChannelCreateRealQuery'),1)
    def test_success_status_without_actual_commit_is_rejected(self):
        self.ack='OK';self.commit=False
        with self.assertRaises(tkinter.TclError):self.migrate()
    def test_unknown_failure_is_not_masked(self):
        self.ack='BAD_REQUEST';self.commit=False
        with self.assertRaises(tkinter.TclError):self.migrate()
    def test_healthy_persistent_records_make_no_native_calls(self):
        self.set_healthy();self.migrate();self.assertEqual(self.calls,[])
        self.assertIn('unchanged=1','\n'.join(self.output))
    def test_next_pass_does_not_repeat_a_previously_committed_save(self):
        self.migrate();self.migrate();self.assertEqual(self.calls.count('TvNpkChannelCreateRealQuery'),1)
    def test_unmapped_source_is_not_claimed(self):
        self.spec=('73.0',(519000000,'b'*32));self.migrate();self.assertEqual(self.calls,[])
    def test_map_identity_mismatch_refuses_before_native_calls(self):
        self.map.write_text('72\t0\t'+'b'*32+'\n')
        with self.assertRaises(tkinter.TclError):self.migrate()
        self.assertEqual(self.calls,[])
    def test_ambiguous_map_key_is_rejected_even_with_one_exact_identity(self):
        for major,identity in (('72','b'*32),('72',IDENTITY),('072',IDENTITY)):
            with self.subTest(major=major,identity=identity):
                self.map.write_text('72\t0\t'+IDENTITY+'\n'+major+'\t0\t'+identity+'\n')
                with self.assertRaises(tkinter.TclError):self.migrate()
                self.assertEqual(self.calls,[])
    def test_inactive_native_mode_does_not_open_sql_or_rpc(self):
        self.tcl.eval('set env(OPENTE3_NATIVE_TUNERS) 0');self.migrate()
        self.assertEqual(self.sql,[]);self.assertEqual(self.calls,[])
    def test_offline_authorization_does_not_open_sql_or_rpc(self):
        self.auth.unlink();self.migrate();self.assertEqual(self.sql,[]);self.assertEqual(self.calls,[])
    def test_foreign_source_and_non_create_real_are_not_claimed(self):
        self.db.execute('UPDATE CsChannel SET channelSourceId=2');self.migrate();self.assertEqual(self.calls,[])
    def test_unowned_source_record_is_not_claimed(self):
        self.db.execute('UPDATE CsChannel SET channelBits=channelBits&~256');self.migrate();self.assertEqual(self.calls,[])
    def test_duplicate_owned_source_is_rejected_without_save(self):
        self.db.execute('INSERT INTO CsChannel SELECT 1,63,72,0,channelBits,sourceType,connectorType FROM CsChannel')
        with self.assertRaises(tkinter.TclError):self.migrate()
        self.assertEqual(self.calls,[])
    def test_wrong_source_connector_or_undocumented_bits_are_preserved(self):
        self.db.execute('UPDATE CsChannel SET connectorType=1');self.migrate()
        self.assertEqual(self.calls,[]);self.assertIn('skipped=1','\n'.join(self.output))
    def test_backup_root_symlink_is_not_followed(self):
        target=self.root/'unrelated';target.mkdir();self.backups.symlink_to(target,target_is_directory=True)
        with self.assertRaises(tkinter.TclError):self.migrate()
        self.assertNotIn('TvNpkChannelCreateRealQuery',self.calls)
        self.assertEqual(list(target.iterdir()),[])
    def test_capability_loss_after_save_cannot_claim_success(self):
        self.after_hook=lambda:self.auth.unlink()
        with self.assertRaises(tkinter.TclError):self.migrate()
        self.assertNotIn('updated=1','\n'.join(self.output))
    def test_changed_merged_identity_rejects_readback(self):
        self.after_hook=lambda:self.db.execute('UPDATE MergedChannel SET channelId=123')
        with self.assertRaises(tkinter.TclError):self.migrate()
    def test_changed_user_flags_are_not_accepted(self):
        self.after_hook=lambda:self.db.execute('UPDATE MergedChannel SET channelBits=channelBits|1')
        with self.assertRaises(tkinter.TclError):self.migrate()
    def test_existing_unreceived_hidden_favorite_and_kidzone_overrides_survive(self):
        bits=(BITS&~2)|1|4|1024
        self.db.execute('UPDATE MergedChannel SET channelBits=?',(bits,));self.migrate()
        self.assertEqual(self.db.execute('SELECT channelBits FROM MergedChannel').fetchone(),(bits|4096,))
    def test_changed_station_is_not_accepted(self):
        self.after_hook=lambda:self.db.execute('UPDATE MergedChannel SET stationId=123')
        with self.assertRaises(tkinter.TclError):self.migrate()
    def test_wrong_program_tsid_modulation_or_ca_readback_is_rejected(self):
        for column,value in (('programNumber',2),('transportStreamId',72),('eModulation',8),('fHasCaDescriptor',1)):
            with self.subTest(column=column):
                self.after_hook=lambda c=column,v=value:self.db.execute('UPDATE CsAtscV2NetworkInfo SET '+c+'=?',(v,))
                if self.backups.exists():
                    import shutil
                    shutil.rmtree(self.backups)
                self.db.execute('DELETE FROM CsAtscV2NetworkInfo');self.db.execute('UPDATE CsChannel SET channelBits=?',(BITS,))
                self.db.execute('UPDATE MergedChannel SET channelBits=?',(BITS,))
                with self.assertRaises(tkinter.TclError):self.migrate()


class Builders(unittest.TestCase):
    def entry(self,major=72,minor=0):return dict(id=IDENTITY,name='Fixture; [do not execute]',number=(major,minor))
    def test_real_cable_plan_is_shared(self):
        self.assertEqual(dvr_lineup.frequency(72),513000000)
        self.assertIn('carrierFrequency 513000000',native_rf.network_fields(72))
        self.assertIn('transportStreamId 1',native_rf.network_fields(72))
    def test_new_channel_supplies_metadata_in_its_first_original_save(self):
        script=jellyfin_guide.channel_script([self.entry()],native_rf=True)
        self.assertIn('TvNpkChannelDefinitionAtscV2',script)
        self.assertLess(script.index('networkInfo'),script.index('set request'))
        self.assertNotIn('Fixture;',script)
    def test_existing_records_are_migrated_instead_of_created_as_duplicates(self):
        script=jellyfin_guide.channel_script([self.entry()],existing={(72,0)},native_rf=True)
        self.assertIn('opente3RfMigrate {72.0 {513000000 '+IDENTITY+'}}',script)
        self.assertNotIn('OPENTE3_CHANNEL_CREATED',script)
    def test_non_native_mode_preserves_the_old_import_contract(self):
        script=jellyfin_guide.channel_script([self.entry()],native_rf=False)
        self.assertNotIn('opente3RfMigrate',script);self.assertNotIn('AtscV2',script)
    def test_dynamic_new_channel_uses_the_same_original_definition_builder(self):
        script=native_channel_sync.script([('72.0',True,self.entry())],'fixture')
        self.assertIn(native_rf.network_fields(72),script)
    def test_mapping_is_current_opaque_identity_and_has_no_source_url(self):
        self.assertEqual(native_rf.tuning([self.entry()]),{'513000000':IDENTITY})
        self.assertEqual(native_rf.tuning([self.entry(72,1)]),{})
    def test_unrepresentable_subchannels_are_not_given_invented_rf_metadata(self):
        self.assertEqual(native_rf.network_fields(72,1),'');self.assertEqual(native_rf.network_fields(10000),'')
    def test_conflicting_frequency_mapping_is_rejected(self):
        second={**self.entry(),'id':'b'*32}
        with self.assertRaises(ValueError):native_rf.tuning([self.entry(),second])
    def test_legacy_sql_metadata_uses_real_mux_tsid(self):
        self.assertIn('$modulation,1,0,0',dvr_lineup.INSERT_CS)
        self.assertIn('transportStreamId=1',dvr_lineup.MATCH_MERGED)
        self.assertNotIn('transportStreamId=$major',dvr_lineup.MATCH_CS)
    def test_backend_prepares_original_updates_and_mapping_before_helpers(self):
        import contextlib
        import io
        import json
        import linux_backend
        import channel_logos,live_selection,prepare_native_epg,repair_linux_channel_duplicates,unavailable_hides
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);data=root/'data';(data/'linuxfs/runtime/db').mkdir(parents=True)
            (data/'native-tuners').touch();(root/'native').mkdir()
            (root/'native/complete_virtual_channel_setup.tcl').write_text('# fixture\n')
            with sqlite3.connect(data/'linuxfs/runtime/db/NpkDb.sqlite') as db:
                db.execute('CREATE TABLE CsChannel(channelSourceId,majorNumber,minorNumber,channelBits)')
                db.execute('INSERT INTO CsChannel VALUES(1,72,-1,256)')
            entries=[self.entry(),{**self.entry(73),'id':'b'*32}]
            prepared=[]
            class Backend(linux_backend.Backend):
                def start_helpers(self):
                    prepared.append(json.loads((data/'jellyfin/tuner-channels.json').read_text()))
            client=SimpleNamespace(get=lambda path:[])
            source=SimpleNamespace(client=client,channels_incomplete=False)
            with contextlib.ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ,{'OPENTE3_JELLYFIN_STARTUP_OFFLINE':'0'}))
                for owner,name,value in (
                    (linux_backend,'ROOT',root),(linux_backend,'configured_source',lambda kind:source),
                    (linux_backend,'prepare_channels',lambda source,path:entries),
                    (linux_backend,'prepare_policy',lambda *args:None),
                    (linux_backend,'runtime_account',lambda:SimpleNamespace(pw_uid=os.getuid(),pw_gid=os.getgid())),
                    (live_selection,'remember_present',lambda *args:None),
                    (repair_linux_channel_duplicates,'reset_automatic_hides',lambda *args:None),
                    (repair_linux_channel_duplicates,'prune_stale',lambda *args:None),
                    (unavailable_hides,'apply',lambda *args:None),(channel_logos,'prepare',lambda *args:None),
                    (prepare_native_epg,'prepare',lambda *args,**kwargs:{'channels':0}),
                ):stack.enter_context(patch.object(owner,name,value))
                with contextlib.redirect_stdout(io.StringIO()):Backend(data).prepare()
            self.assertEqual(prepared,[{'513000000':IDENTITY,'519000000':'b'*32}])
            script=(data/'jellyfin/import-channels.tcl').read_text()
            self.assertIn('opente3RfMigrate {72.0 {513000000 '+IDENTITY+'}}',script)
            self.assertIn('carrierFrequency 519000000',script)
            self.assertEqual(script.count('OPENTE3_CHANNEL_CREATED'),1)


if __name__=='__main__':unittest.main()
