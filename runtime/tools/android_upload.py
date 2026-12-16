"""Paired Desktop APK intake. Uploads never authorize app installation.

An uploaded package is an immutable private snapshot named by an opaque local
ID. A separate reviewed Desktop job or native Settings confirmation installs.
No client-supplied destination or filesystem path is accepted or returned.
"""
import hashlib,json,os,re,stat,tempfile,threading,uuid
from pathlib import Path
from android_apps import Registry,PACKAGE,inspect_apk

MAX_UPLOAD_BYTES=512*1024*1024
MAX_PENDING=8
MAX_TOTAL_BYTES=1024*1024*1024
ID=re.compile(r'[0-9a-f]{32}')
_lock=threading.RLock()

def display_text(value,limit=128):
    # Java resource strings can contain isolated UTF-16 units. Keep them in
    # the APK/registry, but HTTP UTF-8 and Desktop labels need scalar text.
    return str(value).encode('utf-8','replace').decode('utf-8')[:limit]

def private_folder(data):
    path=Registry(data).folder/'incoming'
    for directory in (path.parent,path):
        if directory.is_symlink():raise ValueError('Android import directory cannot be a symlink')
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        if not stat.S_ISDIR(directory.stat().st_mode):raise ValueError('Invalid Android import directory')
    return path

def _summary(identity,path,metadata=None):
    if not ID.fullmatch(identity) or path.is_symlink() or not path.is_file():raise ValueError('Invalid Android import')
    info=path.stat()
    if not 0<info.st_size<=MAX_UPLOAD_BYTES:raise ValueError('Invalid Android import length')
    metadata=metadata or inspect_apk(path)
    return {'id':identity,'name':display_text(metadata['label']),'package':metadata['package'],
        'version':display_text(metadata.get('version_name',''),64),'abis':metadata.get('abis',[]),
        'abi_kind':metadata.get('abi_kind',''),'bytes':info.st_size,'pending_confirmation':True}

def pending(data):
    directory=private_folder(data);rows=[]
    for path in sorted(directory.glob('*.apk')):
        if not ID.fullmatch(path.stem):continue
        try:
            # The upload already parsed this package. Reuse its bounded label
            # receipt for lists; details/install re-read the APK snapshot.
            receipt=path.with_suffix('.json')
            if receipt.is_symlink() or receipt.stat().st_size>16384 or path.is_symlink():continue
            row=json.loads(receipt.read_text(encoding='utf-8'))
            if (row.get('id')!=path.stem or row.get('bytes')!=path.stat().st_size or
                not isinstance(row.get('name'),str) or len(row['name'])>128 or
                not isinstance(row.get('package'),str) or not PACKAGE.fullmatch(row['package'])):continue
            value={key:row[key] for key in ('id','name','package','version','abis','abi_kind','bytes','pending_confirmation')}
            value['name']=display_text(value['name']);value['version']=display_text(value['version'],64);rows.append(value)
        except (OSError,ValueError,KeyError,TypeError):continue
        if len(rows)>=MAX_PENDING:break
    return {'items':rows,'installation_requires':'Review and confirm Install in Desktop or Settings > Appearance > Android TV Apps'}

def stage(stream,length,data,expected_sha256=None):
    if type(length) is not int or not 0<length<=MAX_UPLOAD_BYTES:raise ValueError('APK upload exceeds 512 MiB')
    if expected_sha256 is not None and (not isinstance(expected_sha256,str) or not re.fullmatch(r'[0-9a-f]{64}',expected_sha256)):
        raise ValueError('Invalid APK checksum')
    directory=private_folder(data)
    # The API also serializes uploads with its ordinary update upload lock.
    # This lock protects direct callers and the quota/commit sequence.
    with Registry(data).locked(),_lock:
        existing=[p for p in directory.glob('*.apk') if not p.is_symlink() and p.is_file()]
        if len(existing)>=MAX_PENDING or sum(p.stat().st_size for p in existing)+length>MAX_TOTAL_BYTES:
            raise ValueError('Review the pending APK imports before uploading more')
        descriptor,name=tempfile.mkstemp(prefix='.upload-',dir=directory);temporary=Path(name)
        identity=uuid.uuid4().hex;target=directory/(identity+'.apk')
        checksum=hashlib.sha256()
        try:
            with os.fdopen(descriptor,'wb') as output:
                remaining=length
                while remaining:
                    block=stream.read(min(1024*1024,remaining))
                    if not block:raise ValueError('APK upload was incomplete')
                    if len(block)>remaining:raise ValueError('APK upload length changed')
                    output.write(block);checksum.update(block);remaining-=len(block)
                output.flush();os.fsync(output.fileno())
            digest=checksum.hexdigest()
            if expected_sha256 is not None and digest!=expected_sha256:raise ValueError('APK upload checksum mismatch')
            # The inspector requires a standalone .apk extension; the upload
            # temporary remains private and its name is never taken from HTTP.
            staged=temporary.with_name(temporary.name+'.apk')
            temporary.rename(staged);temporary=staged
            metadata=inspect_apk(temporary)
            value=_summary(identity,temporary,metadata)
            receipt=target.with_suffix('.json');receipt_pending=receipt.with_suffix('.json.new')
            receipt_pending.write_text(json.dumps(dict(value,sha256=digest)),encoding='utf-8');receipt_pending.chmod(0o600)
            try:
                temporary.chmod(0o600);temporary.replace(target);receipt_pending.replace(receipt)
            except BaseException:
                target.unlink(missing_ok=True);receipt_pending.unlink(missing_ok=True);raise
            return dict(value,sha256=digest,staged=True,installed=False)
        finally:temporary.unlink(missing_ok=True)

def consume_installed(path,data,sha256):
    """Remove only our uploaded snapshot after its exact hash was installed."""
    path=Path(path);directory=private_folder(data)
    if path.parent.resolve()!=directory.resolve() or not ID.fullmatch(path.stem) or path.suffix!='.apk':return False
    with _lock:
        if path.is_symlink():raise ValueError('Invalid Android import')
        with path.open('rb') as source:
            if hashlib.file_digest(source,'sha256').hexdigest()!=sha256:raise ValueError('Installed APK import changed')
        path.unlink();receipt=path.with_suffix('.json')
        if not receipt.is_symlink():receipt.unlink(missing_ok=True)
    return True

def confirmation_snapshot(path,data):
    """USB contents are copied before showing their install confirmation."""
    path=Path(path);directory=private_folder(data)
    if path.parent.resolve()==directory.resolve() and ID.fullmatch(path.stem) and path.suffix=='.apk' and not path.is_symlink():
        target=path
    else:
        with path.open('rb') as source:
            info=os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):raise ValueError('Choose a regular APK file')
            value=stage(source,info.st_size,data)
        target=directory/(value['id']+'.apk')
    metadata=inspect_apk(target)
    with target.open('rb') as source:digest=hashlib.file_digest(source,'sha256').hexdigest()
    return target,metadata,digest

def installed_apps(data):
    registry=Registry(data);value=registry.read()
    if value.get('enabled') is not True:return []
    from android_runtime import available
    if not available():return []
    return [{'id':'android:'+package,'name':display_text(app['label']),
             'art_url':'/v1/apps/android/'+package+'/icon' if app.get('icon') else '',
             'platform':'android-tv','version':display_text(app.get('version_name',''),64)}
            for package,app in sorted(value['apps'].items(),key=lambda row:row[1]['slot'])]

def icon(data,package):
    if not isinstance(package,str) or not PACKAGE.fullmatch(package):raise KeyError('Unknown Android app')
    registry=Registry(data);value=registry.read()
    if value.get('enabled') is not True:raise KeyError('Android apps are disabled')
    app=value['apps'].get(package)
    if not app or not app.get('icon'):raise KeyError('Android icon is unavailable')
    path=registry.folder/app['icon']
    if path.is_symlink() or path.parent.is_symlink() or not 0<path.stat().st_size<=2*1024*1024:
        raise KeyError('Invalid Android icon')
    body=path.read_bytes()
    if not body.startswith(b'\x89PNG\r\n\x1a\n'):raise KeyError('Invalid Android icon')
    return body
