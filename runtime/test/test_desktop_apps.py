"""App controls use owned package operations; no real Android or DVR changes."""
import contextlib,copy,json,sys,tempfile,types,unittest,hashlib,http.client,threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import desktop_apps as apps
import builtin_visibility as visibility

PACKAGE='org.example.tv'
ID='android:'+PACKAGE
APP={'package':PACKAGE,'label':'Example TV','version_name':'1.2','icon':'icons/'+PACKAGE+'.png'}
DUMP='''Resolver tables with unrelated package information
Packages:
  Package [org.example.tv] (123):
    codePath=/data/app/~~abc/org.example.tv-abc
    versionCode=12 minSdk=23 targetSdk=36
    versionName=1.2
    lastUpdateTime=2026-12-15 10:00:00
    installerPackageName=null
    requested permissions:
      android.permission.RECORD_AUDIO
      android.permission.INTERNET
      android.permission.CAMERA
    install permissions:
      android.permission.INTERNET: granted=true
    User 0: installed=true stopped=true enabled=0
      firstInstallTime=2026-12-14 10:00:00
      runtime permissions:
        android.permission.RECORD_AUDIO: granted=false, flags=[ USER_SET]
        android.permission.CAMERA: granted=true, flags=[ SYSTEM_FIXED]
    User 10: installed=true stopped=false enabled=0
      runtime permissions:
        android.permission.RECORD_AUDIO: granted=true, flags=[]
Queries:
  Other app details
'''

class FakeControl:
    def __init__(self):
        self.calls=[];self.value={'apps':{PACKAGE:copy.deepcopy(APP)}};self.awake=False;self.events=[];self.fail_clear=False;self.grant=False
        self.registry=types.SimpleNamespace(locked=self.locked,enabled=True,read=lambda:self.value)
    @contextlib.contextmanager
    def locked(self):
        self.events.append('lock')
        try:yield
        finally:self.events.append('unlock')
    @contextlib.contextmanager
    def operation(self,data):
        self.awake=True;self.events.append('wake')
        try:yield
        finally:self.awake=False;self.events.append('restore')
    def ready(self):assert self.awake
    def installed_packages(self):return set(self.value['apps'])
    def remove(self,package):
        if package not in self.value['apps']:raise ValueError('Unknown app')
        del self.value['apps'][package];self.calls.append(['remove',package])
    def runner(self,args,timeout):
        assert self.awake;self.calls.append(args)
        args=args[3:]
        if args[:2]==['dumpsys','package']:
            return DUMP.replace('RECORD_AUDIO: granted=false','RECORD_AUDIO: granted=true') if self.grant else DUMP
        if args==['pm','help']:return 'clear [--user USER_ID] [--cache-only] PACKAGE\nclear-package-preferred-activities <PACKAGE>'
        if args[0]=='du':return '42\t'+args[-1]
        if args[:2]==['pm','clear']:return 'Failed' if self.fail_clear else 'Success\n'
        if args[:2]==['pm','grant']:self.grant=True
        return ''

class AppTests(unittest.TestCase):
    def setUp(self):
        self.control=FakeControl()
        self.modules=patch.dict(sys.modules,{'android_runtime':types.SimpleNamespace(package_operation=self.control.operation)})
        self.modules.start();self.addCleanup(self.modules.stop)
        self.mock=patch.object(apps,'controller',return_value=self.control);self.mock.start();self.addCleanup(self.mock.stop)
    def test_about_is_scoped_to_tv_user_and_restores_dormancy(self):
        row=apps.details('data',ID)
        perms={p['name']:p for p in row['permissions']}
        self.assertFalse(perms['android.permission.RECORD_AUDIO']['granted'])
        self.assertTrue(perms['android.permission.RECORD_AUDIO']['editable'])
        self.assertFalse(perms['android.permission.CAMERA']['editable'])
        self.assertFalse(perms['android.permission.INTERNET']['editable'])
        self.assertEqual(row['version_code'],'12');self.assertEqual(row['storage']['cache'],43008)
        self.assertNotIn('_code_path',row);self.assertTrue(row['can_clear_cache'])
        self.assertEqual(self.control.events,['lock','wake','restore','unlock'])
    def test_cache_uses_android_cache_only_without_data_clear_or_global_trim(self):
        apps.action('data',dict(id=ID,action='clear-cache'))
        self.assertIn(['waydroid','shell','--','pm','clear','--user','0','--cache-only',PACKAGE],self.control.calls)
        self.assertFalse(self.control.awake)
    def test_clear_data_requires_explicit_confirmation(self):
        for value in (None,False,'true',1):
            with self.assertRaises(ValueError):apps.action('data',dict(id=ID,action='clear-data',confirmed=value))
        self.assertEqual(self.control.calls,[])
        apps.action('data',dict(id=ID,action='clear-data',confirmed=True))
        self.assertIn(['waydroid','shell','--','pm','clear','--user','0',PACKAGE],self.control.calls)
    def test_android_failure_restores_state_and_is_not_reported_as_success(self):
        self.control.fail_clear=True
        with self.assertRaises(RuntimeError):apps.action('data',dict(id=ID,action='clear-cache'))
        self.assertEqual(self.control.events[-2:],['restore','unlock'])
    def test_uninstall_uses_verified_controller_path(self):
        apps.action('data',dict(id=ID,action='uninstall',confirmed=True))
        self.assertNotIn(PACKAGE,self.control.value['apps']);self.assertEqual(self.control.calls,[['remove',PACKAGE]])
    def test_force_stop_and_defaults_are_package_scoped(self):
        apps.action('data',dict(id=ID,action='force-stop'));apps.action('data',dict(id=ID,action='clear-defaults'))
        self.assertIn(['waydroid','shell','--','am','force-stop','--user','0',PACKAGE],self.control.calls)
        self.assertIn(['waydroid','shell','--','pm','clear-package-preferred-activities',PACKAGE],self.control.calls)
    def test_only_declared_editable_runtime_permission_can_change(self):
        for name in ('android.permission.CAMERA','android.permission.INTERNET','android.permission.ACCESS_FINE_LOCATION','android.permission.X;reboot'):
            with self.assertRaises(ValueError):apps.action('data',dict(id=ID,action='permission',permission=name,granted=True))
        apps.action('data',dict(id=ID,action='permission',permission='android.permission.RECORD_AUDIO',granted=True))
        self.assertTrue(self.control.grant)
    def test_invalid_or_unregistered_targets_never_execute_commands(self):
        for identity in ('youtube','android:android','android:com.android.settings','android:org.example.tv;reboot','android:../etc'):
            with self.assertRaises(ValueError):apps.action('data',dict(id=identity,action='clear-cache'))
        self.assertEqual(self.control.calls,[])
    def test_unknown_actions_and_extra_fields_are_rejected(self):
        for row in (dict(id=ID,action='shell'),dict(id=ID,action='force-stop',path='/data'),dict(id='youtube',action='uninstall',confirmed=True)):
            with self.assertRaises(ValueError):apps.action('data',row)
    def test_wrong_package_dump_is_rejected(self):
        with self.assertRaises(RuntimeError):apps.parse_details(DUMP,'com.other.app',APP)
    def test_unsupported_cache_never_falls_back_to_data_clear(self):
        original=self.control.runner
        def runner(args,timeout):return 'clear PACKAGE' if args[3:]==['pm','help'] else original(args,timeout)
        self.control.runner=runner
        with self.assertRaises(ValueError):apps.action('data',dict(id=ID,action='clear-cache'))
        self.assertEqual(self.control.calls,[])

class VisibilityTests(unittest.TestCase):
    def test_persistent_hide_show_never_removes_youtube_from_desktop(self):
        with tempfile.TemporaryDirectory() as data,patch.dict(sys.modules,{'youtube_package':types.SimpleNamespace(available=lambda:True)}):
            self.assertTrue(visibility.visible('youtube',data))
            visibility.set_visible('youtube',False,data)
            row=apps.inventory(data)['items'][0]
            self.assertEqual(row['id'],'youtube');self.assertFalse(row['visible'])
            visibility.set_visible('youtube',True,data)
            self.assertTrue(visibility.visible('youtube',data))
    def test_visibility_does_not_accept_arbitrary_names_or_truthy_strings(self):
        with tempfile.TemporaryDirectory() as data:
            for name,value in (('../youtube',False),('youtube','false'),('android:x.y',False)):
                with self.assertRaises(ValueError):visibility.set_visible(name,value,data)
            self.assertFalse((Path(data)/'native-apps').exists())

class ApkTests(unittest.TestCase):
    def test_review_shows_package_as_developer_and_keeps_digest_bound_confirmation(self):
        row={'id':'a'*32,'name':'Example','package':PACKAGE,'version':'1.2','sha256':'b'*64,'can_install':True,'target_id':'dvr'}
        with patch.dict(sys.modules,{'android_install_jobs':types.SimpleNamespace(review=lambda *a:dict(row)),
            'android_upload':types.SimpleNamespace(private_folder=lambda d:Path(d),display_text=str,
                confirmation_snapshot=lambda *a:(Path('snapshot.apk'),{},'b'*64))}):
            value=apps.apk_review('data','a'*32,'dvr')
            self.assertEqual(value['developer'],PACKAGE);self.assertEqual(value['sha256'],'b'*64)
            self.assertTrue(value['icon_url'].endswith('/icon'));self.assertNotIn('installed',value)
    def test_cancelled_import_cannot_delete_a_snapshot_during_installation(self):
        manager=types.SimpleNamespace(lock=contextlib.nullcontext(),_lease=lambda:None)
        with patch.dict(sys.modules,{'android_upload':types.SimpleNamespace(ID=__import__('re').compile('[a-f0-9]{32}'),private_folder=lambda d:Path(d)),
            'android_apps':types.SimpleNamespace(Registry=lambda d:None)}),tempfile.TemporaryDirectory() as data:
            file=Path(data)/('a'*32+'.apk');file.write_bytes(b'apk')
            with self.assertRaises(RuntimeError):apps.discard_apk(data,{'id':'a'*32},manager)
            self.assertTrue(file.exists())

class ApiTests(unittest.TestCase):
    def test_app_inspection_review_and_mutations_all_require_pairing(self):
        from desktop_api import Service
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);service=Service(root/'state',root/'data',media=object(),pc_libraries=object(),activity=object())
            bearer='app-fixture';service.pairing.clients[hashlib.sha256(bearer.encode()).hexdigest()]={}
            server=ThreadingHTTPServer(('127.0.0.1',0),service.handler());thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def request(method,path,body=None,paired=False):
                client=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
                headers={'Content-Type':'application/json'}
                if paired:headers['Authorization']='Bearer '+bearer
                client.request(method,path,None if body is None else json.dumps(body),headers)
                response=client.getresponse();status=response.status;value=json.loads(response.read());client.close();return status,value
            try:
                with patch.object(apps,'inventory',return_value={'items':[]}) as inventory,patch.object(apps,'details',return_value={'name':'Example'}) as details,patch.object(apps,'action',return_value={'ok':True}) as action,patch.object(apps,'apk_review',return_value={'package':PACKAGE}) as review:
                    for method,path in [('GET','/v1/apps'),('GET','/v1/apps/details?id='+ID),('POST','/v1/apps/action'),('GET','/v1/apps/apks/'+'a'*32+'/review'),('POST','/v1/android/apks'),('POST','/v1/apps/apks/discard'),('POST','/v1/android/install-jobs')]:
                        self.assertEqual(request(method,path,{} if method=='POST' else None)[0],401)
                    self.assertFalse(any(x.called for x in (inventory,details,action,review)))
                    self.assertEqual(request('GET','/v1/apps/details?id='+ID,paired=True),(200,{'name':'Example'}))
                    self.assertEqual(request('POST','/v1/apps/action',{'id':ID,'action':'force-stop'},True),(200,{'ok':True}))
                    self.assertEqual(request('GET','/v1/apps/apks/'+'a'*32+'/review',paired=True),(200,{'package':PACKAGE}))
                    details.assert_called_once_with(service.data,ID);action.assert_called_once()
            finally:server.shutdown();server.server_close();thread.join(timeout=2);service.pool.shutdown(wait=False,cancel_futures=True)

if __name__=='__main__':unittest.main()
