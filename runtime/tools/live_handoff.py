"""Bounded proof for reusing a stopped live decoder across native UI handoffs."""
import hashlib,json,os,re,tempfile,threading,time
from pathlib import Path

GRACE=8.0
NAME='live-decoder-handoff.json'
_media_lock=threading.RLock()


def source_fingerprint(client):
    url=str(getattr(client,'url','')).strip().rstrip('/')
    user=str(getattr(client,'user_id','')).strip()
    if not url or not user:return None
    return hashlib.sha256((url+'\0'+user).encode()).hexdigest()


def session(data):
    try:
        value=json.loads((Path(data)/'viewer-session.json').read_text())
        return value['session_id'] if value.get('running') else None
    except (OSError,ValueError,KeyError,AttributeError,TypeError):return None


def youtube_active(data):return (Path(data)/'youtube/control/active').exists()


def mark_kind(data,kind,identity,owner,new_request=False):
    with _media_lock:return _mark_kind(data,kind,identity,owner,new_request)


def clear_kind(data,kind,identity,owner):
    """Remove a failed playback intent without touching a newer request."""
    with _media_lock:
        path=Path(data)/'jellyfin/current-media.json'
        try:
            value=json.loads(path.read_text())
            if (value.get('kind'),value.get('id'),value.get('owner'),value.get('session'))!=(kind,identity,owner,session(data)):
                return False
            path.unlink()
            return True
        except (OSError,ValueError,AttributeError,TypeError):
            return False


def _mark_kind(data,kind,identity,owner,new_request=False):
    """Name the latest accepted playback request, without an old live reader
    overwriting a newer VOD request during its delayed close/fallback path.
    """
    data=Path(data);current=session(data)
    if kind not in ('live','vod') or not current or not owner:return False
    path=data/'jellyfin/current-media.json'
    try:
        if not new_request:
            previous=json.loads(path.read_text())
            if previous.get('owner')!=owner or previous.get('session')!=current:return False
        value={'kind':kind,'id':identity,'owner':owner,'session':current}
        path.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w',prefix='.current-media-',dir=path.parent,delete=False) as stream:
            temporary=Path(stream.name);json.dump(value,stream);stream.write('\n')
        try:temporary.chmod(0o600);os.replace(temporary,path)
        finally:temporary.unlink(missing_ok=True)
        return True
    except (OSError,ValueError,AttributeError,TypeError):return False


def snapshot(data):
    data=Path(data)
    if youtube_active(data):return None
    current=session(data)
    if not current:return None
    try:
        marker=json.loads((data/'jellyfin/live-playing-owner.json').read_text())
        playback=json.loads((data/'jellyfin/current-media.json').read_text())
        identity=(data/'jellyfin/live-playing').read_text().strip()
        if marker.get('session')!=current:return None
        if (playback.get('kind')!='live' or playback.get('session')!=current
                or playback.get('id')!=identity or playback.get('owner')!=marker.get('owner')):return None
        if marker.get('id')!=identity or not identity:return None
        if not re.fullmatch('[0-9a-f]{64}',str(marker.get('source',''))):return None
        if not isinstance(marker.get('owner'),str) or not marker['owner']:return None
        return {'session':current,'channel':identity,'source':marker['source'],'owner':marker['owner']}
    except (OSError,ValueError,KeyError,AttributeError,TypeError):return None


def same_source(first,second):
    return bool(first and second and all(first.get(k)==second.get(k) for k in ('session','channel','source')))


def intent(data,identity):
    if not identity or youtube_active(data) or session(data)!=identity.get('session'):return None
    try:
        value=json.loads((Path(data)/'system-info'/NAME).read_text())
        if value.get('kind')!='live-ui-handoff' or not same_source(value,identity):return None
        proofs=value.get('owners') or {value.get('owner'):value.get('expires')}
        if not isinstance(proofs,dict) or identity.get('owner') not in proofs:return None
        remaining=min(float(value['expires']),float(proofs[identity['owner']]))-time.monotonic()
        if not 0<remaining<=GRACE:return None
        playback=json.loads((Path(data)/'jellyfin/current-media.json').read_text())
        if playback.get('session')!=identity['session'] or playback.get('kind')!='live':return None
        if playback.get('id')!=identity['channel']:return None
        current=snapshot(data)
        if current and not same_source(current,identity):return None
        return value
    except (OSError,ValueError,KeyError,TypeError):return None


def reusable(data,identity):
    value=intent(data,identity);current=snapshot(data)
    # A new gateway request has independently checked hidden/unavailable
    # channel policy. The old request's UUID alone cannot authorize reuse.
    return bool(value and same_source(current,identity) and current['owner']!=identity['owner'])


def publish(data,kind):
    if kind not in ('guide-request','guide-exit'):return False
    data=Path(data);identity=snapshot(data)
    if not identity:return False
    path=data/'system-info'/NAME
    try:
        now=time.monotonic();proofs={}
        try:
            previous=json.loads(path.read_text())
            if previous.get('kind')=='live-ui-handoff' and same_source(previous,identity):
                old=previous.get('owners') or {previous.get('owner'):previous.get('expires')}
                proofs={owner:float(expires) for owner,expires in old.items()
                    if isinstance(owner,str) and 0<float(expires)-now<=GRACE}
        except (OSError,ValueError,TypeError,AttributeError):pass
        # A second native boundary may see the replacement HTTP request.
        # Keep the earlier request's exact proof without extending its grace.
        proofs.setdefault(identity['owner'],now+GRACE)
        proofs=dict(sorted(proofs.items(),key=lambda row:row[1])[-8:])
        value=dict(identity,kind='live-ui-handoff',event=kind,owners=proofs,expires=max(proofs.values()))
        path.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w',prefix='.live-handoff-',dir=path.parent,delete=False) as stream:
            temporary=Path(stream.name);json.dump(value,stream);stream.write('\n')
        try:temporary.chmod(0o600);os.replace(temporary,path)
        finally:temporary.unlink(missing_ok=True)
        return True
    except OSError:return False
