"""Exercise production permission/publication code with isolated provider IO."""
import importlib
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

TOOLS=Path(__file__).resolve().parents[2]/'runtime/tools'
sys.path.insert(0,str(TOOLS))
import jellyfin_guide_policy as policy
import guide_policy_refresher as worker

class Client:
    user_id='fixture-user'
    def __init__(self,allowed=True):self.allowed=allowed;self.requests=[]
    def get(self,path):
        self.requests.append(path)
        return {'Policy':{'EnableLiveTvAccess':self.allowed,'IsDisabled':False}}

class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.lease='fixture-1'
        (self.root/'jellyfin').mkdir()
        for name in ('etc','run'):(self.root/'linuxfs/sessions'/self.lease/name).mkdir(parents=True)
        self.view={'session_id':self.lease,'running':True}
        self.write_view()
        self.stub=patch.dict(sys.modules,{'setup_linux_translation':SimpleNamespace(data_root=lambda:self.root)})
        self.stub.start()
        self.env=patch.dict(os.environ,{'OPENTE3_ENABLE_DVR_UI':'0'});self.env.start()
    def tearDown(self):self.env.stop();self.stub.stop();self.temp.cleanup()
    def write_view(self):(self.root/'viewer-session.json').write_text(json.dumps(self.view))
    def source(self,allowed=True):return SimpleNamespace(client=Client(allowed))
    def test_fresh_permission_publishes_both_copies(self):
        source=self.source();result=worker.refresh(self.root,self.lease,lambda:source)
        prepared,current,marker=worker.locations(self.root,self.lease)
        self.assertEqual(result['state'],'verified');self.assertEqual(prepared.read_bytes(),current.read_bytes())
        self.assertTrue(marker.exists());self.assertEqual(source.client.requests,['Users/fixture-user'])
    def test_midnight_covers_precise_freshness_window(self):
        now=20790*86400+86400-10
        with patch.object(policy.time,'time',return_value=now):
            worker.refresh(self.root,self.lease,lambda:self.source())
        body=worker.locations(self.root,self.lease)[1].read_bytes()
        self.assertEqual(struct.unpack_from('>I',body,8)[0],20792)
    def test_explicit_permission_revocation_removes_grant_immediately(self):
        worker.refresh(self.root,self.lease,lambda:self.source())
        result=worker.refresh(self.root,self.lease,lambda:self.source(False))
        self.assertEqual(result,{'state':'denied','available':False})
        self.assertTrue(all(not p.exists() for p in worker.locations(self.root,self.lease)))
    def test_transient_outage_does_not_extend_expiry_or_touch_mtime(self):
        worker.refresh(self.root,self.lease,lambda:self.source())
        current=worker.locations(self.root,self.lease)[1];before=(current.read_bytes(),current.stat().st_mtime_ns)
        def unavailable():raise OSError('fixture outage')
        self.assertEqual(worker.refresh(self.root,self.lease,unavailable)['state'],'unavailable')
        self.assertEqual(before,(current.read_bytes(),current.stat().st_mtime_ns))
        old=current.stat().st_mtime-policy.MAX_POLICY_AGE-1;os.utime(current,(old,old))
        self.assertFalse(worker.refresh(self.root,self.lease,unavailable)['available'])
        self.assertFalse(current.exists())
    def test_session_change_during_provider_check_cannot_publish(self):
        def changed():
            self.view['session_id']='fixture-2';self.write_view();return self.source()
        with self.assertRaises(worker.SessionChanged):worker.refresh(self.root,self.lease,changed)
        self.assertTrue(all(not p.exists() for p in worker.locations(self.root,self.lease)))
    def test_policy_replacement_is_complete_and_atomic(self):
        worker.refresh(self.root,self.lease,lambda:self.source())
        current=worker.locations(self.root,self.lease)[1]
        with current.open('rb') as original:
            old=original.read()
            (self.root/'native-tuners').touch()
            worker.refresh(self.root,self.lease,lambda:self.source())
            original.seek(0);self.assertEqual(original.read(),old)
        self.assertGreater(len(current.read_bytes()),len(old))
    def test_disabled_user_never_writes_policy(self):
        class Disabled(Client):
            def get(self,path):return {'Policy':{'EnableLiveTvAccess':True,'IsDisabled':True}}
        with self.assertRaises(policy.PermissionDenied):
            policy.prepare_policy(SimpleNamespace(client=Disabled()),self.root/'bad')
        self.assertFalse((self.root/'bad').exists())
    def test_refresh_and_grace_bounds_are_ten_and_twenty_minutes(self):
        self.assertEqual(policy.REFRESH_SECONDS,600);self.assertEqual(policy.MAX_POLICY_AGE,1200)

if __name__=='__main__':unittest.main()
