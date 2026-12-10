"""Run generated policy Tcl with the real NPK helper and an in-memory TVBus."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:import tkinter
except ImportError:tkinter=None

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import unavailable_hides as hides
from native_channel_sync import TCL


TVBUS=r'''
proc tvidl {action value} {return $value}
set set_calls {}
array set rows {}
array set reject {}
array set stale {}
array set switch_identity {}
proc tvbus {action event request} {
 array set query $request
 if {$event eq "TvNpkChannelFindQuery"} {
  array set criteria $query(channelSearchCriteria)
  array set number $criteria(channelNumber)
  set minor 0
  if {[info exists number(minor)]} {set minor $number(minor)}
  set key $number(major).$minor
  if {![info exists ::rows($key)]} {return [list eStatus OK vChannels {}]}
  return [list eStatus OK vChannels [list $::rows($key)]]
 }
 if {$event ne "TvNpkChannelSetBits"} {error "Unexpected TVBus event"}
 array set changed [lindex $query(vChangedBitsChannelList) 0]
 lappend ::set_calls $changed(idChannel)
 if {[info exists ::reject($changed(idChannel))]} {
  if {$::reject($changed(idChannel)) eq "private"} {error "private fixture connection detail"}
  return [list .type TvBusFailed]
 }
 foreach key [array names ::rows] {
  array unset row
  array set row $::rows($key)
  if {$row(idChannel)!=$changed(idChannel)} {continue}
  if {![info exists ::stale($changed(idChannel))]} {
   set row(channelBits) [expr {($row(channelBits)&~2)|2*($changed(newValues) eq "RECEIVED")}]
   if {[info exists ::switch_identity($changed(idChannel))]} {set row(idChannel) $::switch_identity($changed(idChannel))}
   set ::rows($key) [array get row]
  }
 }
 return [list .type TvBusSucceeded]
}
proc exit {args} {return}
'''


@unittest.skipIf(tkinter is None,'Tcl interpreter is unavailable')
class NativePolicyTclTest(unittest.TestCase):
    def setUp(self):
        try:self.tcl=tkinter.Tcl()
        except tkinter.TclError as error:self.skipTest(str(error))
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.data=Path(folder.name);self.session='owned-session'
        self.run=self.data/'linuxfs/sessions'/self.session/'run';self.run.mkdir(parents=True)
        (self.data/'viewer-session.json').write_text(json.dumps({'running':True,'session_id':self.session}))
        self.tcl.eval(TVBUS);self.journal=None;self.lines=[]
        modules=patch.dict(sys.modules,{'linux_guest':SimpleNamespace(execute=self.execute),
            'native_channel_sync':SimpleNamespace(TCL=TCL)})
        modules.start();self.addCleanup(modules.stop)

    def row(self,major,channel,bits=258,minor=0):
        self.tcl.call('set',f'rows({major}.{minor})',self.tcl.call('list','idChannel',str(channel),'channelBits',bits))

    def execute(self,path,timeout,session_id,fast_path):
        self.assertIs(fast_path,False);self.assertEqual(session_id,self.session)
        batch=hides.pending_batch(self.data);self.assertIsNotNone(batch)
        self.journal=self.run/batch['journal']
        text=path.read_text().replace('/run/'+batch['journal'],self.journal.as_posix())
        self.tcl.eval(text)
        self.lines=self.journal.read_text().splitlines()
        return ''

    def writes(self):
        return tuple(int(value) for value in self.tcl.splitlist(self.tcl.eval('set set_calls')))

    def test_large_exact_channel_id_is_acknowledged_and_replayed_as_owned(self):
        channel=(1<<33)+52;self.row(52,channel)
        hides.run_batch(self.data,[(channel,52,0,False)])
        self.assertEqual(self.writes(),(channel,));self.assertEqual(hides.state_ids(self.data,hides.STATE),{channel})
        self.assertIn(f'HIDE_CHECK {channel} {channel} 258',self.lines)
        self.assertIn(f'HIDE_CHECK {channel} {channel} 256',self.lines)
        self.assertIn(f'HIDE_OK {channel} 0',self.lines)
        self.assertFalse((self.data/hides.PENDING).exists());self.assertFalse(self.journal.exists())
        hides.run_batch(self.data,[(channel,52,0,True)])
        self.assertEqual(hides.state_ids(self.data,hides.STATE),set())

    def test_number_alias_is_rejected_before_setbits_and_valid_neighbor_is_retained(self):
        self.row(1,9001);self.row(2,1002)
        with self.assertRaisesRegex(RuntimeError,'1001:identity'):
            hides.run_batch(self.data,[(1001,1,0,False),(1002,2,0,False)])
        self.assertEqual(self.writes(),(1002,));self.assertEqual(hides.state_ids(self.data,hides.STATE),{1002})
        self.assertIn('HIDE_CHECK 1001 9001 258',self.lines)
        self.assertIn('HIDE_FAIL 1001 identity',self.lines);self.assertTrue(self.journal.exists())
        self.assertFalse((self.data/hides.PENDING).exists())

    def test_native_reasons_are_distinct_and_private_errors_are_not_logged(self):
        # Missing number, unowned channel, rejected request, stale readback,
        # and an unexpected transport exception must all remain unowned.
        for major in range(2,6):self.row(major,1000+major,0 if major==2 else 258)
        self.tcl.eval('set reject(1003) failed; set stale(1004) 1; set reject(1005) private')
        with self.assertRaises(RuntimeError) as failure:
            hides.run_batch(self.data,[(1000+n,n,0,False) for n in range(1,6)])
        for channel,reason in [(1001,'lookup'),(1002,'not_owned'),(1003,'rejected'),(1004,'readback'),(1005,'native_error')]:
            self.assertIn(f'HIDE_FAIL {channel} {reason}',self.lines)
            self.assertIn(f'{channel}:{reason}',str(failure.exception))
        self.assertNotIn('private fixture',self.journal.read_text()+str(failure.exception))
        self.assertEqual(self.writes(),(1003,1004,1005));self.assertEqual(hides.state_ids(self.data,hides.STATE),set())

    def test_identity_change_after_setbits_cannot_claim_the_original_alias(self):
        self.row(1,1001);self.tcl.eval('set switch_identity(1001) 9001')
        with self.assertRaisesRegex(RuntimeError,'1001:identity'):
            hides.run_batch(self.data,[(1001,1,0,False)])
        self.assertEqual(self.writes(),(1001,));self.assertIn('HIDE_CHECK 1001 9001 256',self.lines)
        self.assertEqual(hides.state_ids(self.data,hides.STATE),set())


if __name__=='__main__':unittest.main(verbosity=2)
