"""Explicit paired-Desktop installation of a reviewed private APK snapshot.

Uploads remain pending. Only a target/digest-bound confirmation starts one
bounded package operation; neither setup, app launch nor screen changes occur.
Public receipts contain fixed messages, never installer output or local paths.
"""
import json,math,os,re,stat,tempfile,threading,time,uuid
from pathlib import Path
from android_apps import Registry,Controller,PACKAGE,compatibility
from android_upload import ID,private_folder,confirmation_snapshot,consume_installed,display_text
import android_runtime as runtime

SHA=re.compile(r'[0-9a-f]{64}')
MAX_RECEIPTS=32
ACTIVE=('queued','starting','installing')
MESSAGES={'queued':'Installation queued.','starting':'Starting the enabled Android runtime...',
    'installing':'Installing and verifying the reviewed APK...',
    'installed':'Installed. The app appears in Apps when its native list refreshes.',
    'error':'Installation could not be verified. Check Android support and review the APK again.',
    'interrupted':'Installation was interrupted. Review the APK before trying again.'}

def support(data):
    enabled=Registry(data).enabled;available=runtime.available()
    return {'enabled':enabled,'available':available,'can_install':enabled and available,
        'message':('Ready for APK review.' if enabled and available else
            'Enable Android TV Apps and install Android support on the TV first.')}

def review(data,identity,target):
    if not isinstance(identity,str) or not ID.fullmatch(identity):raise ValueError('Invalid APK import')
    path=private_folder(data)/(identity+'.apk')
    if path.is_symlink() or not path.is_file():raise ValueError('Unknown APK import')
    path,metadata,digest=confirmation_snapshot(path,data)
    state=runtime.session_state(data)
    check=compatibility(metadata,state) if state else None
    ready=support(data)
    return {'id':identity,'target_id':target,'sha256':digest,'name':display_text(metadata['label']),
        'package':metadata['package'],'version':display_text(metadata.get('version_name',''),64),
        'abis':metadata.get('abis',[]),'bytes':path.stat().st_size,
        'can_install':ready['can_install'] and (check is None or check['supported']),
        'compatibility':('not-checked' if check is None else 'supported' if check['supported'] else 'unsupported'),
        'message':(ready['message'] if not ready['can_install'] else
            'Compatibility will be checked before installation.' if check is None else
            'Compatible with the selected Android runtime.' if check['supported'] else 'This APK is incompatible with the selected Android runtime.')}

class Jobs:
    def __init__(self,data,target,*,worker=None,clock=time.time):
        self.data=Path(data);self.target=target;self.clock=clock;self.worker=worker or self._install
        self.lock=threading.RLock();self.active=None
        self.folder=Registry(data).folder/'install-jobs'
        for directory in (self.folder.parent,self.folder):
            if directory.is_symlink():raise ValueError('Invalid Android job directory')
            directory.mkdir(mode=0o700,parents=True,exist_ok=True)
            info=directory.stat()
            if not stat.S_ISDIR(info.st_mode) or hasattr(os,'getuid') and info.st_uid!=os.getuid():
                raise ValueError('Android job directory has another owner')
            directory.chmod(0o700)
        # Old queued/running receipts are made terminal only while holding the
        # same cross-process lock as a real install. A second API cannot resume
        # or relabel an operation owned by another process.
        lease=self._lease()
        if lease is not None:
            try:
                for row in self._rows():
                    if row['phase'] in ACTIVE:self._write(dict(row,phase='interrupted',message=MESSAGES['interrupted'],installed=False,updated=self.clock()))
            finally:self._release(lease)

    def _lease(self):
        path=self.folder/'operation.lock'
        if path.is_symlink():raise ValueError('Invalid Android operation lock')
        descriptor=os.open(path,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
        info=os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or hasattr(os,'getuid') and info.st_uid!=os.getuid():
            os.close(descriptor);raise ValueError('Invalid Android operation lock')
        try:
            if os.name=='nt':
                import msvcrt
                if info.st_size==0:os.write(descriptor,b'0')
                os.lseek(descriptor,0,0);msvcrt.locking(descriptor,msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(descriptor,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except (OSError,BlockingIOError):os.close(descriptor);return None
        return descriptor

    @staticmethod
    def _release(descriptor):os.close(descriptor)

    def _read(self,identity):
        if not isinstance(identity,str) or not ID.fullmatch(identity):raise KeyError('Unknown install job')
        path=self.folder/(identity+'.json')
        if path.is_symlink():raise KeyError('Unknown install job')
        descriptor=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
        with os.fdopen(descriptor,'r',encoding='utf-8') as source:
            info=os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_size>16384 or
                hasattr(os,'getuid') and info.st_uid!=os.getuid()):raise KeyError('Unknown install job')
            raw=source.read(16385)
            if len(raw)>16384:raise KeyError('Unknown install job')
            value=json.loads(raw)
        if (not isinstance(value,dict) or value.get('id')!=identity or value.get('target_id')!=self.target or
            value.get('phase') not in MESSAGES or not isinstance(value.get('import_id'),str) or not ID.fullmatch(value['import_id']) or
            not isinstance(value.get('sha256'),str) or not SHA.fullmatch(value['sha256']) or
            not isinstance(value.get('package'),str) or not PACKAGE.fullmatch(value['package']) or
            not isinstance(value.get('name'),str) or len(value['name'])>128 or
            type(value.get('updated')) not in (int,float) or not math.isfinite(value['updated']) or
            value.get('installed') is not (value['phase']=='installed')):raise KeyError('Unknown install job')
        result={key:value[key] for key in ('id','target_id','import_id','sha256','package','name','phase','installed','updated')}
        return dict(result,message=MESSAGES[value['phase']])

    def _rows(self):
        result=[]
        for path in self.folder.glob('*.json'):
            try:result.append(self._read(path.stem))
            except (OSError,ValueError,KeyError,TypeError):pass
        return sorted(result,key=lambda row:row['updated'])

    def _write(self,value):
        descriptor,name=tempfile.mkstemp(prefix='.receipt-',dir=self.folder)
        path=Path(name)
        try:
            with os.fdopen(descriptor,'w',encoding='utf-8') as output:
                json.dump(value,output);output.flush();os.fsync(output.fileno())
            path.chmod(0o600);path.replace(self.folder/(value['id']+'.json'))
        finally:path.unlink(missing_ok=True)

    def get(self,identity):
        with self.lock:return self._read(identity)

    def recent(self):
        with self.lock:return {'items':list(reversed(self._rows()))[:MAX_RECEIPTS]}

    def start(self,request):
        if (not isinstance(request,dict) or set(request)!={'import_id','sha256','package','target_id','confirmed'} or
            request['confirmed'] is not True or request['target_id']!=self.target or
            not isinstance(request['sha256'],str) or not SHA.fullmatch(request['sha256'])):
            raise ValueError('Review this APK for the selected DVR first')
        with self.lock:
            # An exact retry after a lost HTTP reply returns the durable job.
            # A terminal failed job is deliberately retried with a fresh review.
            for old in reversed(self._rows()):
                if all(old.get(k)==request.get(k) for k in ('import_id','sha256','package','target_id')) and old['phase'] in (*ACTIVE,'installed'):
                    return old
            if self.active is not None:raise RuntimeError('Another Android installation is in progress')
            lease=self._lease()
            if lease is None:raise RuntimeError('Another Android installation is in progress')
            try:
                value=review(self.data,request['import_id'],self.target)
                if not value['can_install']:raise RuntimeError(value['message'])
                if value['sha256']!=request['sha256'] or value['package']!=request['package']:
                    raise ValueError('APK changed after review')
                for old in self._rows()[:max(0,len(self._rows())-MAX_RECEIPTS+1)]:
                    (self.folder/(old['id']+'.json')).unlink(missing_ok=True)
                identity=uuid.uuid4().hex
                row={key:request[key] for key in ('import_id','sha256','package','target_id')}
                row.update(id=identity,name=value['name'],phase='queued',message=MESSAGES['queued'],installed=False,updated=self.clock())
                self._write(row);self.active=identity
                thread=threading.Thread(target=self._run,args=(row,lease),daemon=True,name='Desktop APK install')
                try:thread.start()
                except BaseException:self.active=None;raise
                lease=None
                return dict(row)
            finally:
                if lease is not None:self._release(lease)

    def _run(self,row,lease):
        def report(phase):
            with self.lock:
                row.update(phase=phase,message=MESSAGES[phase],installed=phase=='installed',updated=self.clock());self._write(row)
        try:
            report('starting');self.worker(row,report);report('installed')
        except Exception:
            # Neither command output nor exception strings belong in a paired
            # response: they can contain source paths and private app content.
            report('error')
        finally:
            self._release(lease)
            with self.lock:self.active=None

    def _install(self,row,report):
        if not support(self.data)['can_install']:raise RuntimeError('Android is unavailable')
        runtime.start_session(timeout=140,data=self.data)
        report('installing')
        path=private_folder(self.data)/(row['import_id']+'.apk')
        result=Controller(self.data,runner=runtime.run,probe=lambda:runtime.capabilities(self.data)).install(path,expected_sha256=row['sha256'])
        if result.get('sha256')!=row['sha256'] or result.get('package')!=row['package']:
            raise RuntimeError('Installed identity was not verified')
        consume_installed(path,self.data,row['sha256'])
