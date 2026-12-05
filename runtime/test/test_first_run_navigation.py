"""Exercise the real startup navigator without firmware or external services."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request,urlopen

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import first_run


class Clock:
    def __init__(self):self.now=0.;self.callback=lambda:None;self.flag=False
    def is_set(self):return self.flag
    def set(self):self.flag=True
    def wait(self,seconds):
        self.now+=seconds;self.callback();return self.flag


class Remote:
    def __init__(self,clock):self.clock=clock;self.commands=[];self.closed=False
    def __enter__(self):return self
    def __exit__(self,*args):self.closed=True
    def sendall(self,value):self.commands.append((value,self.clock.now))


class NativeNavigation(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name)
        self.controller=first_run.FirstRun(self.root/'settings.ini',self.root)
        self.clock=Clock();self.controller.done=self.clock
        self.controller.NATIVE_ENTRY_TIMEOUT=2
        self.controller.NATIVE_ENTRY_STARTUP_TIMEOUT=6
        self.controller.NATIVE_ENTRY_ACK_TIMEOUT=1
        self.remote=Remote(self.clock);self.connections=[]
    def session(self,identity='boot-new',ready=True,selected=True):
        directory=self.root/'linuxfs/sessions'/identity;directory.mkdir(parents=True,exist_ok=True)
        (directory/'firmware.log').write_bytes(b'Screen Done Loading at Screen Central\n' if ready else b'TOTAL for SiHost\n')
        if selected:(self.root/'viewer-session.json').write_text(json.dumps(dict(running=True,session_id=identity)))
        return directory
    def connect(self,address,timeout):
        self.assertEqual(address,('127.0.0.1',31340));self.assertEqual(timeout,2)
        self.connections.append(address);return self.remote
    def run_navigation(self,callback=None,connector=None):
        if callback:self.clock.callback=callback
        output=io.StringIO()
        with patch.object(first_run.time,'monotonic',lambda:self.clock.now), \
             patch.object(first_run.socket,'create_connection',connector or self.connect), \
             contextlib.redirect_stdout(output):
            self.controller.launch_native_entry()
        return output.getvalue()
    def acknowledge_after_route(self):
        if len(self.remote.commands)==8:self.controller.entered.set()
    def test_verified_central_route_uses_one_connection_and_waits_for_native_ack(self):
        self.session()
        output=self.run_navigation(self.acknowledge_after_route)
        self.assertEqual([value for value,_ in self.remote.commands],
                         [b'IRCODE TIVO\r\n']+[b'IRCODE DOWN\r\n']*5+[b'IRCODE SELECT\r\n']*2)
        self.assertEqual(len(self.connections),1);self.assertTrue(self.remote.closed)
        for index,((_,before),(_,after)) in enumerate(zip(self.remote.commands,self.remote.commands[1:])):
            self.assertGreaterEqual(after-before,(2 if index in (0,6) else .7)-1e-9)
        self.assertIn('native_navigation=entered',output)
        self.assertNotIn('entry_timeout',output)
    def test_slow_first_boot_waits_for_its_session_before_timing_readiness(self):
        state={'polls':0}
        def appear():
            state['polls']+=1
            if state['polls']==40:self.session()
            self.acknowledge_after_route()
        output=self.run_navigation(appear)
        self.assertIn('native_navigation=entered',output)
        self.assertNotIn('readiness_timeout',output)

    def test_stale_selected_session_never_sends_keys(self):
        old=self.session();self.controller.created=old.stat().st_ctime+1
        output=self.run_navigation()
        self.assertFalse(self.connections);self.assertIn('readiness_timeout',output)
    def test_selects_viewer_session_not_newest_directory_and_waits_for_its_ui(self):
        directory=self.session(ready=False)
        self.session('zzzz-unselected-ready',selected=False)
        def advance():
            if self.clock.now>=.3 and not self.remote.commands:
                (directory/'firmware.log').write_bytes(b'Screen Done Loading at Screen Central\n')
            self.acknowledge_after_route()
        output=self.run_navigation(advance)
        self.assertEqual(len(self.remote.commands),8)
        self.assertGreaterEqual(self.remote.commands[0][1],.3)
        self.assertIn('native_navigation=entered',output)
    def test_done_cancels_readiness_wait(self):
        self.session(ready=False)
        output=self.run_navigation(lambda:self.clock.set())
        self.assertFalse(self.connections);self.assertIn('native_navigation=cancelled',output)
    def test_active_removal_cancels_mid_route_and_closes_connection(self):
        self.session()
        def advance():
            if len(self.remote.commands)>=2:self.controller.active.unlink(missing_ok=True)
        output=self.run_navigation(advance)
        self.assertEqual(len(self.remote.commands),2);self.assertTrue(self.remote.closed)
        self.assertIn('native_navigation=cancelled',output)
    def test_session_change_cancels_mid_route(self):
        self.session()
        def advance():
            if len(self.remote.commands)>=2:self.session('replacement')
        output=self.run_navigation(advance)
        self.assertEqual(len(self.remote.commands),2);self.assertTrue(self.remote.closed)
        self.assertIn('native_navigation=session_changed',output)
    def test_already_entered_never_navigates(self):
        self.controller.entered.set()
        output=self.run_navigation()
        self.assertFalse(self.connections);self.assertIn('native_navigation=entered',output)
    def test_no_ack_is_reported_and_route_is_never_replayed(self):
        self.session()
        output=self.run_navigation()
        self.assertEqual(len(self.remote.commands),8)
        self.assertIn('native_navigation=entry_timeout',output)
        self.assertLess(self.clock.now,10)
        self.run_navigation(self.acknowledge_after_route)
        self.assertEqual(len(self.remote.commands),8);self.assertEqual(len(self.connections),1)
    def test_transport_failure_is_reported_without_retries(self):
        self.session();attempts=[]
        def failure(*args,**kwargs):attempts.append(1);raise OSError('private diagnostic must not print')
        output=self.run_navigation(connector=failure)
        self.assertEqual(attempts,[1]);self.assertIn('transport_failed',output)
        self.assertNotIn('private diagnostic',output)
    def test_done_during_ack_wait_cancels_without_replay(self):
        self.session()
        def advance():
            if len(self.remote.commands)==8:self.clock.set()
        output=self.run_navigation(advance)
        self.assertEqual(len(self.remote.commands),8);self.assertIn('native_navigation=cancelled',output)
    def test_early_native_ack_stops_remaining_keys(self):
        self.session()
        def advance():
            if len(self.remote.commands)==1:self.controller.entered.set()
        output=self.run_navigation(advance)
        self.assertEqual(len(self.remote.commands),1);self.assertTrue(self.remote.closed)
        self.assertIn('native_navigation=entered',output)
    def test_http_entered_ack_and_navigate_false_keep_in_session_behavior(self):
        self.controller.done=threading.Event()
        self.controller.background=lambda *args:None
        calls=[]
        self.controller.launch_native_entry=lambda:calls.append(True)
        server=self.controller.serve(port=0,navigate=False)
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        with urlopen(Request('http://127.0.0.1:'+str(server.server_port)+'/entered',data=b'',method='POST'),timeout=2) as response:
            self.assertEqual(response.status,200)
        self.assertTrue(self.controller.entered.is_set())
        self.assertTrue((self.root/'first-run-rendered').is_file())
        self.assertTrue(self.controller.internet_started);self.assertFalse(calls)


if __name__=='__main__':unittest.main()
