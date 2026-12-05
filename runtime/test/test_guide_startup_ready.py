"""Exercise the startup barrier with real Tcl events and the real shell branch."""
import ast
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tkinter
import unittest

ROOT=Path(__file__).resolve().parents[1]
SCRIPT=(ROOT/'native/wait_channel_service.tcl').read_text()

FIXTURE=r'''
set calls {}
set fixtureOutput {}
set fixtureExit -1
rename puts realPuts
proc puts {args} {lappend ::fixtureOutput [lindex $args end]}
proc exit {status} {set ::fixtureExit $status;error FIXTURE_EXIT}
rename after realAfter
proc after {args} {
 if {[lindex $args 0] eq "110000"} {set args [lreplace $args 0 0 40]}
 return [uplevel 1 [linsert $args 0 realAfter]]
}
proc tvidl {operation value} {
 if {$operation ni {serialtolist listtoserial}} {error WRONG_SERIALIZER}
 if {$operation eq "serialtolist" && $::callbackContext ne "" && $value eq $::callbackContext} {error NOT_A_SERIALIZED_EVENT}
 return $value
}
proc tvbus {operation args} {
 lappend ::calls $operation
 switch -- $operation {
  client {
   if {$::clientFailure} {error CLIENT_UNAVAILABLE}
   if {[lindex $args 0] ne "TvNpkStatusService"} {error WRONG_STATUS_PROTOCOL}
   set ::callback [lindex $args 1]
   return fixtureSession
  }
  send {
   array set request [lindex $args 1]
   if {$request(.type) ne "TvNpkStatusListenerRequest" || $request(interestList) ne "STARTUP_STATUS" || $request(clientPriority) ne "STANDARD"} {error WRONG_STATUS_SCHEMA}
   if {$::sendFailure} {error SEND_UNAVAILABLE}
   foreach event $::events {
    set action [list $::callback]
    if {$::callbackContext ne ""} {lappend action $::callbackContext}
    lappend action [lindex $event 1]
    if {$::synchronous} {uplevel #0 $action} else {after [lindex $event 0] $action}
   }
   return {}
  }
  close {
   if {$::closeFailure} {error CLOSE_UNAVAILABLE}
   set ::closed 1
   return {}
  }
  simplecall {
   if {!$::closed} {error SUBSCRIPTION_NOT_CLOSED}
   if {[lindex $args 0] ne "TvNpkChannelFindQuery"} {error MUTATION_NOT_ALLOWED}
   set ::findQuery [lindex $args 1]
   if {$::findFailure} {error FIND_UNAVAILABLE}
   return $::findReply
  }
 }
 error UNKNOWN_BUS_OPERATION
}
'''


class NativeReadinessTclTests(unittest.TestCase):
    def execute(self,events=None,reply=None,**options):
        tcl=tkinter.Tcl()
        tcl.eval(FIXTURE)
        defaults={'clientFailure':0,'sendFailure':0,'closeFailure':0,'findFailure':0,'closed':0,'synchronous':0,'callbackContext':''}
        defaults.update(options)
        for key,value in defaults.items():tcl.setvar(key,value)
        ready=tcl.call('list','.type','TvNpkStartupStatus','currentState','READY','percentComplete',100)
        if events is None:events=[(0,ready)]
        event_list=tcl.call('list',*(tcl.call('list',delay,value) for delay,value in events))
        tcl.setvar('events',event_list)
        if reply is None:reply=tcl.call('list','.type','TvNpkChannelFindResponse','eStatus','OK','vChannels','')
        tcl.setvar('findReply',reply)
        with self.assertRaisesRegex(tkinter.TclError,'FIXTURE_EXIT'):tcl.eval(SCRIPT)
        calls=tcl.splitlist(tcl.getvar('calls'))
        return tcl,int(tcl.getvar('fixtureExit')),calls

    def payload(self,*fields):
        return tkinter.Tcl().call('list',*fields)

    def test_ready_empty_find_accepts_fresh_install_and_closes_before_query(self):
        tcl,status,calls=self.execute()
        self.assertEqual(status,0)
        self.assertEqual(calls,('client','send','close','simplecall'))
        query=dict(zip(*(iter(tcl.splitlist(tcl.getvar('findQuery'))),)*2))
        self.assertEqual(query['.type'],'TvNpkChannelFindRequest')
        self.assertEqual(query['eDefinitionFlags'],'ALL')
        self.assertEqual(query['fFindOnlyOneChannel'],'true')
        criteria=dict(zip(*(iter(tcl.splitlist(query['channelSearchCriteria'])),)*2))
        number=dict(zip(*(iter(tcl.splitlist(criteria['channelNumber'])),)*2))
        self.assertEqual(number,{'.type':'TvBusChannelNumberV2','major':'1'})

    def test_booting_then_slow_ready_waits_for_actual_event(self):
        boot=self.payload('.type','TvNpkStartupStatus','currentState','BOOTING')
        ready=self.payload('.type','TvNpkStartupStatus','currentState','READY')
        _,status,calls=self.execute([(0,boot),(12,ready)])
        self.assertEqual(status,0);self.assertEqual(calls[-2:],('close','simplecall'))

    def test_wrong_type_even_with_ready_field_never_passes(self):
        wrong=self.payload('.type','TvNpkTunerStatus','currentState','READY')
        _,status,calls=self.execute([(0,wrong)])
        self.assertEqual(status,1);self.assertNotIn('simplecall',calls);self.assertIn('close',calls)

    def test_missing_status_and_malformed_events_time_out_safely(self):
        for event in ('malformed',self.payload('.type','TvNpkStartupStatus')):
            with self.subTest(event=event):
                _,status,calls=self.execute([(0,event)])
                self.assertEqual(status,1);self.assertNotIn('simplecall',calls)

    def test_numeric_ready_in_original_envelope_is_accepted(self):
        status=self.payload('.type','TvNpkStartupStatus','currentState',3)
        envelope=self.payload('.type','TvBusEnvelope','event',status)
        _,code,_=self.execute([(0,envelope)])
        self.assertEqual(code,0)

    def test_actual_listener_wrapper_ignores_context_and_private_debug_text(self):
        status=self.payload('.type','TvNpkStartupStatus','currentState','READY','percentComplete',100,'strDebugInfo','PRIVATE_DEBUG_MUST_NOT_BE_PRINTED')
        wrapper=self.payload('.type','TvNpkStatusListenerEvent','event',status)
        tcl,code,calls=self.execute([(0,wrapper)],callbackContext='unserialized-bus-context')
        self.assertEqual(code,0);self.assertEqual(calls[-2:],('close','simplecall'))
        self.assertNotIn('PRIVATE_DEBUG_MUST_NOT_BE_PRINTED',str(tcl.getvar('fixtureOutput')))

    def test_actual_listener_wrapper_requires_correct_typed_inner_event(self):
        for fields in (('.type','TvNpkTunerStatus','currentState','READY'),('currentState','READY')):
            with self.subTest(fields=fields):
                wrapper=self.payload('.type','TvNpkStatusListenerEvent','event',self.payload(*fields))
                _,code,calls=self.execute([(0,wrapper)],callbackContext='unserialized-bus-context')
                self.assertEqual(code,1);self.assertNotIn('simplecall',calls)

    def test_synchronous_initial_status_does_not_wait_for_another_event(self):
        _,status,calls=self.execute(synchronous=1)
        self.assertEqual(status,0);self.assertEqual(calls[-1],'simplecall')

    def test_client_failure_never_queries_or_mutates(self):
        _,status,calls=self.execute(clientFailure=1)
        self.assertEqual(status,1);self.assertEqual(calls,('client',))

    def test_send_failure_closes_subscription_and_never_finds(self):
        _,status,calls=self.execute(sendFailure=1)
        self.assertEqual(status,1);self.assertEqual(calls,('client','send','close'))

    def test_close_failure_does_not_leak_into_find(self):
        _,status,calls=self.execute(closeFailure=1)
        self.assertEqual(status,1);self.assertNotIn('simplecall',calls)

    def test_find_error_or_non_ok_or_missing_list_never_claims_ready(self):
        failed=self.payload('.type','TvNpkChannelFindResponse','eStatus','ERROR','vChannels','')
        missing=self.payload('.type','TvNpkChannelFindResponse','eStatus','OK')
        for options in ({'findFailure':1},{'reply':failed},{'reply':missing}):
            with self.subTest(options=options):
                tcl,status,_=self.execute(**options)
                self.assertEqual(status,1)
                self.assertNotIn('OPENTE3_CHANNEL_SERVICE_READY',tcl.splitlist(tcl.getvar('fixtureOutput')))


class StartupShellTests(unittest.TestCase):
    def execute(self,create=True,preflight_failure=False,exists=True):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);etc=base/'etc';etc.mkdir()
            log=base/'calls';tivosh=base/'tivosh';busybox=base/'busybox';qemu=base/'qemu-mips'
            tivosh.write_text('#!/bin/sh\nname=${1##*/}\nprintf "%s\\n" "$name" >> "$TEST_LOG"\ncase "$name" in *wait-channel-service*) exit "${TEST_PREFLIGHT_FAILURE:-0}";; esac\n',newline='\n')
            busybox.write_text('#!/bin/sh\nprintf "timeout %s %s %s %s\\n" "$1" "$2" "$3" "$4" >> "$TEST_LOG"\n[ "$1 $2 $3 $4" = "timeout -s KILL 120" ] || exit 9\nshift 4\nexec "$@"\n',newline='\n')
            qemu.write_text('#!/bin/sh\n[ "$1 $2 $3 $4 $5 $6 $7" = "-L / -E LD_LIBRARY_PATH=/lib:/platform/lib -E LD_PRELOAD=/.opente3/clock.so:/.opente3/nexus.so -0" ] || exit 10\n[ "$8" = "$TEST_TIVOSH" ] && [ "$9" = "$TEST_TIVOSH" ] || exit 11\nprintf "qemu explicit-runtime-environment\\n" >> "$TEST_LOG"\nshift 8\nexec "$@"\n',newline='\n')
            tivosh.chmod(0o755);busybox.chmod(0o755);qemu.chmod(0o755)
            if exists:(etc/'opente3-import-channels.tcl').write_text('tvbus simplecall TvNpkChannelCreateRealQuery request\n' if create else 'puts {OPENTE3_CHANNEL_IMPORT accepted=0 failed=0}\n')
            (etc/'opente3-native-epg-startup.tcl').touch()
            shell=(ROOT/'native/linux_ui_session.sh').read_text()
            shell=shell[shell.index('if [ -f /etc/opente3-import-channels.tcl ]; then'):shell.index('start_service mindd')]
            shell=shell.replace('/etc/',etc.as_posix()+'/').replace('/tvbin/tivosh',tivosh.as_posix()).replace('/.opente3/busybox',busybox.as_posix()).replace('/.opente3/qemu-mips',qemu.as_posix())
            result=subprocess.run(['sh','-eu','-c',shell],env={**os.environ,'TEST_LOG':log.as_posix(),'TEST_TIVOSH':tivosh.as_posix(),'TEST_PREFLIGHT_FAILURE':str(int(preflight_failure))},capture_output=True,text=True)
            return result.returncode,log.read_text().splitlines() if log.exists() else []

    def test_only_readonly_preflight_is_bounded_before_mutation_and_epg(self):
        code,calls=self.execute()
        self.assertEqual(code,0)
        self.assertEqual(calls,['opente3-virtual-channel-setup.tcl','timeout timeout -s KILL 120','qemu explicit-runtime-environment','opente3-wait-channel-service.tcl','opente3-import-channels.tcl','opente3-reconcile-channels.tcl','opente3-native-epg-startup.tcl','opente3-export-channel-defs.tcl'])

    def test_preflight_failure_aborts_before_any_saved_create(self):
        code,calls=self.execute(preflight_failure=True)
        self.assertNotEqual(code,0);self.assertEqual(calls[-1],'opente3-wait-channel-service.tcl')
        self.assertNotIn('opente3-import-channels.tcl',calls)

    def test_zero_creates_preserves_existing_fast_start_and_missing_import_skips_all(self):
        code,calls=self.execute(create=False)
        self.assertEqual(code,0);self.assertNotIn('opente3-wait-channel-service.tcl',calls)
        self.assertIn('opente3-import-channels.tcl',calls)
        self.assertEqual(self.execute(exists=False),(0,[]))

    def test_session_payload_mapping_copies_the_actual_readiness_script(self):
        tree=ast.parse((ROOT/'tools/linux_translation.py').read_text())
        mapping=next(node for node in ast.walk(tree) if isinstance(node,ast.For) and isinstance(node.iter,ast.Tuple) and any(isinstance(item,ast.Tuple) and any(isinstance(value,ast.Constant) and value.value=='wait_channel_service' for value in item.elts) for item in node.iter.elts))
        with tempfile.TemporaryDirectory() as folder:
            session=Path(folder);(session/'etc').mkdir()
            code=compile(ast.fix_missing_locations(ast.Module(body=[mapping],type_ignores=[])),'actual-session-copy','exec')
            exec(code,{'ROOT':ROOT,'session':session,'shutil':shutil})
            self.assertEqual((session/'etc/opente3-wait-channel-service.tcl').read_bytes(),(ROOT/'native/wait_channel_service.tcl').read_bytes())


if __name__=='__main__':unittest.main()
