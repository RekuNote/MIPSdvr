"""Native activity parsing/cache/API fixtures; no live firmware or host DB access."""
import ast
import copy
import hashlib
import http.client
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
import desktop_activity as activity


def hextext(value):return value.encode().hex() or '-'


def wire(title='Actual native programme',records=(),kind='LIVE_TV',picture=True,available=True,now=1000):
    rows=['OTACT_W\t1\t'+kind+'\t'+str(int(picture))+'\t0\t'+hextext(title)+'\t'+hextext('Native channel')+'\t42']
    for identity,name,start,end in records:
        rows.append('OTACT_R\t'+str(identity)+'\t3\t'+str(start)+'\t'+str(end)+'\t'+hextext(name)+'\t-\t42')
    rows.append('OTACT_DONE\t'+str(now)+'\t'+str(int(available))+'\t'+str(len(records)))
    return '\n'.join(rows)+'\n'


class ParserTests(unittest.TestCase):
    def test_dual_watching_and_simultaneous_native_recordings(self):
        result=activity.parse(wire(records=[(31,'Programme A',900,1100),(32,'Programme B',900,1200)]))
        self.assertEqual(result['watching']['title'],'Actual native programme')
        self.assertEqual([r['title'] for r in result['recordings']],['Programme A','Programme B'])
        self.assertTrue(result['recording_available'])

    def test_unicode_and_control_cleanup_without_urls(self):
        result=activity.parse(wire('Café\n  programme\0'))
        self.assertEqual(result['watching']['title'],'Café programme')
        self.assertEqual(activity.parse(wire('https://private.invalid/?access_token=sentinel'))['watching']['title'],'')

    def test_no_recordings_is_known_inactive_not_a_failure(self):
        result=activity.parse(wire(records=[]))
        self.assertTrue(result['recording_available']);self.assertEqual(result['recordings'],[])

    def test_recording_failure_independent_of_watching(self):
        result=activity.parse(wire(available=False))
        self.assertEqual(result['watching']['title'],'Actual native programme');self.assertFalse(result['recording_available'])

    def test_converted_recording_boundary_does_not_expire_original_active_state(self):
        value=activity.parse(wire(records=[(31,'Converted cache',900,950)]))
        self.assertEqual(value['recordings'][0]['title'],'Converted cache')
        with self.assertRaises(ValueError):activity.parse(wire(records=[(31,'Complete',900,950)]).replace('OTACT_R\t31\t3','OTACT_R\t31\t4'))

    def test_incomplete_duplicate_or_malformed_native_rows_are_rejected(self):
        for bad in (wire().split('OTACT_DONE')[0],wire()+wire(),wire().replace('OTACT_W\t1','OTACT_W\t2'),
                    wire().replace(hextext('Actual native programme'),'zz'),wire(records=[(31,'A',900,1100),(31,'B',900,1100)])):
            with self.subTest(value=bad[:30]):
                with self.assertRaises(ValueError):activity.parse(bad)

    def test_original_query_is_read_only_bounded_and_never_host_sqlite(self):
        tree=ast.parse((TOOLS/'desktop_activity.py').read_text())
        imported=[n.name for node in ast.walk(tree) if isinstance(node,ast.Import) for n in node.names]
        self.assertNotIn('sqlite3',imported)
        self.assertIn('-readonly 1 -create 0',activity.SCRIPT);self.assertIn('PRAGMA query_only=ON',activity.SCRIPT)
        self.assertIn('tvbillboard get 10 6 tvidl',activity.SCRIPT)
        self.assertIn('actGet $input idRecording',activity.SCRIPT)
        self.assertNotIn('actGet $input idLiveCache',activity.SCRIPT)
        self.assertIn('recordingId=$activeId AND state=3 LIMIT 1',activity.SCRIPT)
        self.assertIn('[llength $states]>8',activity.SCRIPT);self.assertIn('timeout 80',activity.SCRIPT)
        self.assertIn('progress 500',activity.SCRIPT)
        self.assertNotRegex(activity.SCRIPT,r'(?i)\b(?:INSERT|UPDATE|DELETE|REPLACE|VACUUM|ATTACH)\b')


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(prefix='opentivo-activity-test-');self.root=Path(self.temporary.name)
        self.now=100.;self.wall=1700000000.;self.created=[]
        self.view('lease1');self.video()
    def tearDown(self):
        for cache in self.created:cache.close()
        self.temporary.cleanup()
    def view(self,identity,running=True):
        (self.root/'viewer-session.json').write_text(json.dumps(dict(session_id=identity,running=running,engine='qemu-linux-user')))
    def video(self,**overrides):
        value=dict(observed_at=self.now,published_video_frames=100,visible=True,owner=7,decode_thread_alive=True,paused=False,window_input_mask=3,channel_change_mode=0)
        value.update(overrides);(self.root/'native-video.status.json').write_text(json.dumps(value))
    def cache(self,reader=None):
        cache=activity.NativeActivity(self.root,reader or (lambda lease:activity.parse(wire(records=[(31,'Native recording',900,1100)]))),clock=lambda:self.now,wall=lambda:self.wall)
        self.created.append(cache);return cache
    def ready(self,cache):
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            value=cache.status()
            if value['updated_at']:return value
            time.sleep(.001)
        self.fail('Native snapshot did not become available')

    def test_native_title_does_not_use_highlight_or_jellyfin_inventory(self):
        (self.root/'jellyfin').mkdir();(self.root/'jellyfin/current-media.json').write_text(json.dumps({'title':'Wrong highlighted programme','session':'lease1'}))
        value=self.ready(self.cache())
        self.assertEqual(value['watching']['title'],'Actual native programme');self.assertEqual(value['recordings'][0]['title'],'Native recording')

    def test_pause_hold_is_active_but_retune_hold_without_owner_is_not(self):
        cache=self.cache();self.video(owner=None,channel_change_mode=3)
        value=self.ready(cache);self.assertTrue(value['watching']['active']);self.assertTrue(value['watching']['paused'])
        self.video(owner=None,channel_change_mode=0);value=cache.status();self.assertFalse(value['watching']['active']);self.assertEqual(value['watching']['title'],'')

    def test_decoder_stale_hidden_or_empty_frame_clears_watching(self):
        cache=self.cache();self.ready(cache)
        for changes in ({'observed_at':self.now-4},{'visible':False},{'published_video_frames':0}):
            self.video(**changes);value=cache.status();self.assertFalse(value['watching']['active']);self.assertEqual(value['watching']['title'],'')

    def test_recording_only_and_watching_only_are_independent(self):
        cache=self.cache(lambda lease:activity.parse(wire('',[(31,'Recording only',900,1100)],kind='IDLE',picture=False)))
        value=self.ready(cache);self.assertFalse(value['watching']['active']);self.assertTrue(value['recordings'][0]['active'])
        cache2=self.cache(lambda lease:activity.parse(wire(records=[])))
        value=self.ready(cache2);self.assertTrue(value['watching']['active']);self.assertEqual(value['recordings'],[])

    def test_blocked_reader_never_blocks_http_snapshot_and_is_single_flight(self):
        gate=threading.Event();started=threading.Event();calls=[]
        def reader(lease):
            calls.append(threading.current_thread().ident);started.set();gate.wait(2);return activity.parse(wire())
        cache=self.cache(reader)
        try:
            began=time.monotonic();first=cache.status();elapsed=time.monotonic()-began
            self.assertLess(elapsed,.1);self.assertTrue(first['pending']);self.assertFalse(first['watching']['active'])
            self.assertTrue(started.wait(1))
            for _ in range(20):self.assertFalse(cache.status()['watching']['active'])
            self.assertEqual(len(calls),1);self.assertNotEqual(calls[0],threading.current_thread().ident)
        finally:gate.set();cache.future.result(timeout=2)

    def test_five_second_desktop_poll_receives_fresh_background_snapshot(self):
        calls=[]
        def reader(lease):calls.append(time.monotonic());return activity.parse(wire())
        cache=activity.NativeActivity(self.root,reader=reader)
        self.created.append(cache)
        self.video(observed_at=time.monotonic())
        self.assertFalse(cache.status()['watching']['active'])
        # No foreground request during the actual Desktop polling interval.
        time.sleep(5.1)
        self.video(observed_at=time.monotonic())
        value=cache.status()
        self.assertTrue(value['watching']['active']);self.assertGreaterEqual(len(calls),3)
        self.assertLess(time.monotonic()-cache.at,3)
        with cache.lock:cache.interested_until=time.monotonic()-1
        time.sleep(.6);count=len(calls);time.sleep(1.1)
        self.assertEqual(len(calls),count)

    def test_close_while_native_query_runs_stops_refresh_and_future_http_is_inactive(self):
        gate=threading.Event();started=threading.Event()
        def reader(lease):started.set();gate.wait(2);return activity.parse(wire())
        cache=self.cache(reader);cache.status()
        try:
            self.assertTrue(started.wait(1));cache.close()
            self.assertFalse(cache.status()['watching']['active'])
            cache.refresher.join(timeout=1);self.assertFalse(cache.refresher.is_alive())
        finally:gate.set()

    def test_session_change_discards_old_completed_work(self):
        gate=threading.Event()
        def reader(lease):
            if lease=='lease1':gate.wait(2)
            return activity.parse(wire(lease))
        cache=self.cache(reader);cache.status();self.view('lease2')
        self.assertFalse(cache.status()['watching']['active']);gate.set();cache.future.result(timeout=2)
        value=cache.status();self.assertNotEqual(value['watching']['title'],'lease1')
        value=self.ready(cache);self.assertEqual(value['watching']['title'],'lease2')

    def test_offline_runtime_invalidates_immediately(self):
        cache=self.cache();self.ready(cache);self.view('lease1',False)
        value=cache.status();self.assertFalse(value['watching']['active']);self.assertEqual(value['recordings'],[]);self.assertFalse(value['recording_available'])

    def test_converted_recording_remains_active_only_while_original_snapshot_is_fresh(self):
        gate=threading.Event();calls=[]
        def reader(lease):
            calls.append(lease)
            if len(calls)>1:gate.wait(2)
            return activity.parse(wire(records=[(31,'Converted',900,950)]))
        cache=self.cache(reader)
        try:
            self.assertTrue(self.ready(cache)['recordings'])
            self.now+=2;self.video();value=cache.status();self.assertTrue(value['recordings'])
            self.assertNotIn('end_time',value['recordings'][0])
            self.now+=2;self.video();value=cache.status();self.assertFalse(value['watching']['active']);self.assertEqual(value['recordings'],[])
        finally:
            gate.set()
            if cache.future:cache.future.result(timeout=2)

    def test_native_query_error_has_no_secret_exception_and_has_retry_floor(self):
        calls=[];attempted=threading.Event()
        def reader(lease):calls.append(lease);attempted.set();raise RuntimeError('https://private.invalid/token=sentinel')
        cache=self.cache(reader);cache.status()
        self.assertTrue(attempted.wait(2))
        value=cache.status();self.assertFalse(value['watching']['active']);self.assertFalse(value['recording_available']);self.assertNotIn('private',json.dumps(value))
        for _ in range(20):cache.status()
        self.assertEqual(len(calls),1)

    def test_unknown_native_title_does_not_fabricate_watching_or_recording_title(self):
        value=self.ready(self.cache(lambda lease:activity.parse(wire('',[(31,'',900,1100)]))))
        self.assertFalse(value['watching']['active']);self.assertEqual(value['recordings'][0]['title'],'');self.assertFalse(value['recordings'][0]['title_available'])

    def test_custom_app_marker_does_not_share_background_tivo_picture(self):
        cache=self.cache();self.ready(cache);path=self.root/'youtube/control';path.mkdir(parents=True);(path/'active').touch()
        self.assertFalse(cache.status()['watching']['active'])

    def test_timed_out_original_helper_removes_only_its_exact_probe_copy(self):
        folder=self.root/'linuxfs/sessions/lease1/etc';folder.mkdir(parents=True)
        other=folder/f'opente3-live-probe-{os.getpid()}-other.tcl';other.write_text('Another task-owned helper')
        def execute(path,**kwargs):
            target=folder/f'opente3-live-probe-{os.getpid()}-999999999.tcl';target.write_bytes(path.read_bytes());raise TimeoutError('fixture')
        with patch.dict(sys.modules,{'linux_guest':types.SimpleNamespace(execute=execute)}):
            with self.assertRaises(TimeoutError):activity.NativeReader(self.root)('lease1')
        self.assertEqual(list(folder.iterdir()),[other])


class ApiTests(unittest.TestCase):
    def test_activity_requires_pairing_and_never_uses_provider_recording_list(self):
        from desktop_api import Service
        class Status:
            def __init__(self):self.calls=0
            def status(self):self.calls+=1;return dict(schema=1,watching={'active':True,'title':'Native watch','paused':False},recordings=[{'active':True,'title':'Native record'}])
        with tempfile.TemporaryDirectory(prefix='opentivo-activity-api-') as name:
            root=Path(name);status=Status()
            service=Service(root/'state',root/'data',media=object(),pc_libraries=object(),activity=status)
            bearer='activity-fixture-bearer';service.pairing.clients[hashlib.sha256(bearer.encode()).hexdigest()]={}
            server=ThreadingHTTPServer(('127.0.0.1',0),service.handler());thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=2)
                connection.request('GET','/v1/activity');response=connection.getresponse();response.read()
                self.assertEqual(response.status,401);self.assertEqual(status.calls,0);connection.close()
                connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=2)
                connection.request('GET','/v1/activity',headers={'Authorization':'Bearer '+bearer})
                response=connection.getresponse();value=json.loads(response.read());connection.close()
                self.assertEqual(response.status,200);self.assertEqual(value['watching']['title'],'Native watch');self.assertEqual(value['recordings'][0]['title'],'Native record')
                self.assertEqual(status.calls,1)
            finally:server.shutdown();server.server_close();thread.join(timeout=2);service.pool.shutdown(wait=False,cancel_futures=True)


if __name__=='__main__':unittest.main(verbosity=2)
