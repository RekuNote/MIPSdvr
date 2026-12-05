"""Execute the production Tcl query using synthetic original-command fixtures.

Requires Python's standard tkinter/Tcl interpreter; no display, database, device
or proprietary resources. Database calls below are command mocks, not SQLite.
"""
from pathlib import Path
import sys
import tkinter
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from desktop_activity import SCRIPT,parse


FIXTURE=r'''
set fixtureLines {}
rename puts realPuts
proc puts {text} {lappend ::fixtureLines $text}
proc exit {} {}
rename file realFile
proc file {operation args} {
 if {$operation eq {exists} && [string match /db/* [lindex $args 0]]} {return 1}
 return [uplevel 1 [linsert $args 0 realFile $operation]]
}
proc tvidl {operation value} {return $value}
proc tvbillboard {args} {
 if {[lindex $args 2]==6} {
  if {$::fixtureInputError==2} {return [list .type TvVideoInputStateList]}
  if {$::fixtureInputError} {error FIXTURE_INPUT_UNAVAILABLE}
  set inputs [list [list .type TvVideoInputState idLiveCache [expr {(wide(99)<<32)|0xffffffff}]]]
  for {set i 0} {$i<$::fixtureCount} {incr i} {
   lappend inputs [list .type TvVideoInputState idLiveCache [expr {(wide(100+$i)<<32)|0xffffffff}] idRecording [expr {(wide(31+$i)<<32)|0xffffffff}]]
  }
  return [list .type TvVideoInputStateList vInputState $inputs]
 }
 if {$::fixtureWatchError} {error FIXTURE_OUTPUT_UNAVAILABLE}
 set state [list .type TvVideoPlayerState videoType LIVE_TV fVideoDisplayed true nPlayModeSpeed 100]
 set channel [list .type TvNpkChannelDefinition strLongName {Native station} channelNumber [list major 42]]
 set programme [list .type TvDbProgram title {Native programme}]
 set showing [list .type TvDbShowing program $programme]
 set onnow [list .type TvVideoOutputOnNow currentChannel $channel showing $showing]
 return [list .type TvVideoOutputStateList vOutputState [list $state] vOutputOnNow [list $onnow]]
}
proc sqlite3 {name path args} {
 if {$args ne {-readonly 1 -create 0}} {error FIXTURE_NOT_READ_ONLY}
 interp alias {} $name {} fixtureSql $name
}
proc fixtureSql {name operation args} {
 set query [lindex $args 0]
 if {$operation eq {timeout} || $operation eq {progress}} {return {}}
 if {$operation eq {close}} {rename $name {};return {}}
 if {$operation eq {onecolumn}} {
  if {$query eq {PRAGMA query_only}} {return 1}
  if {[string match {SELECT state*} $query]} {
   if {$::fixtureRecordError} {error FIXTURE_RECORDING_UNAVAILABLE}
   return $::fixtureDbState
  }
  if {[string match {SELECT title*} $query]} {
   set programId [uplevel 1 {set programId}]
   return "Native recording $programId"
  }
  error FIXTURE_UNEXPECTED_SCALAR
 }
 if {$operation ne {eval}} {error FIXTURE_UNEXPECTED_OPERATION}
 if {$query eq {PRAGMA query_only=ON}} {return {}}
 if {[string match {SELECT recordingId,state*} $query]} {
  upvar 1 [lindex $args 1] row
  array set row [list recordingId [uplevel 1 {set activeId}] state 3 startTime [expr {$::actNow-300}] stopTime [expr {$::actNow-150}]]
  uplevel 1 [lindex $args 2]
  return {}
 }
 if {[string match {SELECT programId,stationId*} $query]} {
  upvar 1 [lindex $args 1] row
  array set row [list programId [expr {700+[uplevel 1 {set recordingId}]}] stationId 841]
  uplevel 1 [lindex $args 2]
  return {}
 }
 if {[string match {SELECT majorNumber*} $query]} {return [list 42 0 {Native station} NATIVE]}
 error FIXTURE_UNEXPECTED_QUERY
}
'''


class TclExecutionTests(unittest.TestCase):
    def execute(self,watch_error=0,record_error=0,count=2,input_error=0,db_state=3):
        tcl=tkinter.Tcl()
        for name,value in [('fixtureWatchError',watch_error),('fixtureRecordError',record_error),('fixtureCount',count),('fixtureInputError',input_error),('fixtureDbState',db_state)]:
            tcl.setvar(name,value)
        tcl.eval(FIXTURE)
        tcl.eval(SCRIPT)
        return parse('\n'.join(tcl.splitlist(tcl.eval('set fixtureLines'))))

    def test_successful_tcl_guards_preserve_native_watch_and_both_recordings(self):
        value=self.execute()
        self.assertTrue(value['watching']['available']);self.assertTrue(value['watching']['picture'])
        self.assertEqual(value['watching']['title'],'Native programme')
        self.assertEqual(value['watching']['channel_number'],'42')
        self.assertTrue(value['recording_available'])
        self.assertEqual([r['title'] for r in value['recordings']],['Native recording 731','Native recording 732'])
        self.assertEqual(value['recordings'][0]['channel'],'Native station')
        self.assertLess(value['recordings'][0]['end'],value['native_now'])

    def test_tcl_watch_error_clears_watch_and_keeps_successful_recordings(self):
        value=self.execute(watch_error=1)
        self.assertFalse(value['watching']['available']);self.assertFalse(value['watching']['picture'])
        self.assertTrue(value['recording_available']);self.assertEqual(len(value['recordings']),2)

    def test_tcl_recording_error_keeps_native_watching_but_does_not_report_false_success(self):
        value=self.execute(record_error=1)
        self.assertTrue(value['watching']['available']);self.assertEqual(value['watching']['title'],'Native programme')
        self.assertFalse(value['recording_available']);self.assertEqual(value['recordings'],[])

    def test_tcl_zero_recordings_is_available_known_empty(self):
        value=self.execute(count=0)
        self.assertTrue(value['recording_available']);self.assertEqual(value['recordings'],[])

    def test_tcl_input_billboard_failure_is_unavailable_not_false_empty_success(self):
        value=self.execute(input_error=1)
        self.assertTrue(value['watching']['available'])
        self.assertFalse(value['recording_available']);self.assertEqual(value['recordings'],[])

    def test_tcl_missing_input_list_is_unavailable_not_false_empty_success(self):
        value=self.execute(input_error=2)
        self.assertFalse(value['recording_available']);self.assertEqual(value['recordings'],[])

    def test_tcl_completed_db_state_clears_even_if_input_id_lingers_during_transition(self):
        value=self.execute(db_state=4)
        self.assertTrue(value['recording_available']);self.assertEqual(value['recordings'],[])


if __name__=='__main__':unittest.main(verbosity=2)
