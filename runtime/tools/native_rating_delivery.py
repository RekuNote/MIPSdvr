"""Complete only an explicitly published asset after its bounded first Play.

The unprivileged catalog owns publication. Root never accepts a file path.
Keep the same client's ticket and validate its current UserDb revision before
publishing native identity; native key dispatch checks the matching stat fence.
"""
from pathlib import Path
import copy,json,os,re,tempfile,threading,time,uuid
from native_rating_client import enrich_program,metadata,provider_scope

_lock=threading.Lock();_active={};_USERDB=re.compile(r'UserDb(?:_[0-9]+)?\.sqlite(?:-wal|-journal)?$')


def fnv(raw):
    value=14695981039346656037
    for byte in raw:value=((value^byte)*1099511628211)&((1<<64)-1)
    return value


def fence(root):
    rows=[]
    for path in sorted((Path(root)/'linuxfs/runtime/db').iterdir()):
        if not _USERDB.fullmatch(path.name):continue
        if path.is_symlink():raise ValueError('Native UserDb symlink')
        info=path.stat()
        rows.append((path.name,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns))
    if not rows or len(rows)>64:raise ValueError('Native preference fence bound')
    return rows


def _atomic(path,raw):
    descriptor,name=tempfile.mkstemp(prefix='.'+path.name+'-',dir=path.parent)
    try:
        with os.fdopen(descriptor,'wb') as output:output.write(raw);output.flush()
        os.chmod(name,0o644);os.replace(name,path)
    finally:Path(name).unlink(missing_ok=True)


def _current(root,lease):
    view=json.loads((root/'viewer-session.json').read_text())
    return view.get('running') is True and view.get('session_id')==lease


def _finish(key,token,root,lease,item,target,original,codec,raw):
    try:
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            with _lock:
                if _active.get(key)!=token:return
            if not _current(root,lease):return
            native=enrich_program(original['program'],item,root,lease,wait=.15)
            if not native.get('objectName'):time.sleep(.05);continue
            stamps=fence(root)
            # The original native DTO must still pass the worker's kernel
            # revision fence after collecting the cheap per-file stat fence.
            checked=enrich_program(original['program'],item,root,lease,wait=None)
            if checked!=native or fence(root)!=stamps:continue
            showing=copy.deepcopy(original);showing['program']=native;updated=codec.encode(showing)
            proof=('OPENTE3_NATIVE_RATING 1 %016x\n'%fnv(updated)+''.join(
                '%s %d %d %d %d\n'%row for row in stamps)).encode('ascii')
            with _lock:
                if _active.get(key)!=token or not _current(root,lease):return
                if target.is_symlink() or target.read_bytes()!=raw:return
                if fence(root)!=stamps:continue
                _atomic(target,updated)
                _atomic(target.with_suffix('.rating'),proof)
            return
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,AttributeError):return
    finally:
        with _lock:
            if _active.get(key)==token:_active.pop(key,None)


def publish_showing(root,lease,item,target,showing,codec,*,allow_pending):
    """Publish existing fields now; completion changes only this exact asset."""
    root=Path(root).resolve();target=Path(target)
    identity=uuid.UUID(item['Id']).hex
    expected=root/'linuxfs/sessions'/lease/'etc/opente3-jellyfin-vod'/(identity+'.idl')
    if target!=expected or target.is_symlink() or not _current(root,lease):return
    raw=codec.encode(showing);key=(str(root),lease,identity);token=uuid.uuid4().hex
    with _lock:
        _active.pop(key,None);_atomic(target,raw)
        target.with_suffix('.rating').unlink(missing_ok=True)
        if not allow_pending or showing['program'].get('objectName') or len(_active)>=8:return
        # Provider is part of the client fingerprint; a later publication of
        # this asset cancels this generation even if its title is identical.
        permitted=metadata(item);permitted['_server']=provider_scope(item)
        _active[key]=token
    threading.Thread(target=_finish,args=(key,token,root,lease,permitted,target,
        copy.deepcopy(showing),codec,raw),name='Native selected asset completion',daemon=True).start()
