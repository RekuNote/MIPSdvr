"""Private resume positions from successfully presented VOD pictures only.

The gateway publishes a permitted account/item/request generation with begin().
Create a fresh DecoderWitness for every decoder epoch, and call presented()
only after the visible plane accepted that epoch's picture. Transport bytes,
FFmpeg progress, elapsed playback time and EOF never advance a bookmark.
"""
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from urllib.parse import urlsplit
import uuid

STATE='opente3-vod-resume-state.json'
SAVE_SECONDS=2
MAX_DURATION_MS=7*86400*1000
_lock=threading.RLock()


def account(client):
    """Fingerprint the real configured server/account; never save credentials."""
    if getattr(client,'pc_library',False):return None
    url=str(getattr(client,'url','')).strip().rstrip('/')
    user=str(getattr(client,'user_id','')).strip()
    try:parsed=urlsplit(url)
    except ValueError:return None
    if (parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment or not user or len(user)>256):return None
    return hashlib.sha256((url+'\0'+user).encode()).hexdigest()


def _read(path):
    with Path(path).open('rb') as stream:raw=stream.read(16385)
    if len(raw)>16384:raise ValueError('Resume record exceeds limit')
    value=json.loads(raw)
    if not isinstance(value,dict):raise ValueError('Invalid resume record')
    return value


def _atomic(path,value):
    path=Path(path);fd,name=tempfile.mkstemp(prefix='.resume-',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:json.dump(value,stream,allow_nan=False)
        os.chmod(name,0o600);os.replace(name,path)
    finally:Path(name).unlink(missing_ok=True)


def _folder(data):
    view=_read(Path(data)/'viewer-session.json');lease=view.get('session_id')
    if not view.get('running') or not isinstance(lease,str) or not re.fullmatch('[A-Za-z0-9_-]{1,80}',lease):
        raise ValueError('No active UI session')
    folder=Path(data)/'linuxfs/sessions'/lease/'run'
    if not folder.is_dir():raise ValueError('No active runtime directory')
    return lease,folder


def _current(data,proof):
    lease,folder=_folder(data)
    if lease!=proof['session']:return False
    media=_read(Path(data)/'jellyfin/current-media.json')
    expected={'session':lease,'kind':'vod','id':proof['id'],'owner':proof['owner']}
    return (all(media.get(key)==value for key,value in expected.items())
            and (folder/'opente3-vod-active').read_text().strip()==proof['id'])


def _path(data,key,identity):
    if not re.fullmatch('[0-9a-f]{64}',key):raise ValueError('Invalid resume account')
    return Path(data)/'jellyfin/viewing-positions'/key/(uuid.UUID(identity).hex+'.json')


@contextmanager
def _locked(path):
    # Production runs on Debian; flock also excludes an old decoder process
    # during a replacement UI run. The thread lock keeps desktop fixtures
    # portable when their Python does not provide fcntl.
    with _lock:
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.with_suffix('.lock').open('a+b') as stream:
            try:import fcntl
            except ImportError:fcntl=None
            if fcntl:fcntl.flock(stream,fcntl.LOCK_EX)
            try:yield
            finally:
                if fcntl:fcntl.flock(stream,fcntl.LOCK_UN)


def _valid_proof(value):
    return (value.get('schema')==1 and isinstance(value.get('account'),str)
            and re.fullmatch('[0-9a-f]{64}',value['account'])
            and isinstance(value.get('owner'),str) and re.fullmatch('[0-9a-f]{32}',value['owner'])
            and uuid.UUID(value['id']).hex==value['id']
            and type(value.get('duration_ms')) is int and 0<value['duration_ms']<=MAX_DURATION_MS
            and type(value.get('start_ms')) is int and 0<=value['start_ms']<value['duration_ms']
            and type(value.get('timestamp_offset_ms')) is int and abs(value['timestamp_offset_ms'])<=60000
            and ('previous_owner' not in value or isinstance(value['previous_owner'],str)
                 and re.fullmatch('[0-9a-f]{32}',value['previous_owner'])))


def begin(data,identity,owner,client,duration_ms,start_ms=0,*,timestamp_offset_ms=1400):
    """Claim a permitted stream without changing its previously saved position.

    timestamp_offset_ms is the adapter's known MPEG-TS timestamp lead. The
    current LibraryStream mux adds 1.4 seconds; pass another value explicitly
    for a transport with a different clock. Local copies must supply their
    original configured account, rather than the synthetic decoder client.
    """
    try:
        key=account(client)
        if key is None:return None
        lease,folder=_folder(data)
        proof={'schema':1,'session':lease,'id':uuid.UUID(identity).hex,'owner':owner,'account':key,
               'duration_ms':duration_ms,'start_ms':start_ms,'timestamp_offset_ms':timestamp_offset_ms}
        if not _valid_proof(proof) or not _current(data,proof):return None
        path=_path(data,key,proof['id'])
        with _locked(path):
            if not _current(data,proof):return None
            try:previous=_read(path)
            except (OSError,ValueError):previous={}
            claim={'session':lease,'owner':owner}
            try:existing=_read(folder/STATE)
            except (OSError,ValueError):existing={}
            # A track/recovery reopen is still this accepted HTTP request.
            # Its absolute TS clock keeps the same 1.4s mux origin. Replacing
            # the proof merely because start_ms advanced would invalidate
            # the decoder still consuming this very same native transport.
            if (previous.get('claim')==claim and _valid_proof(existing) and
                    all(existing.get(field)==proof[field] for field in
                        ('session','id','owner','account','duration_ms','timestamp_offset_ms'))):
                return existing
            prior=previous.get('claim') or {}
            if (previous.get('account')==key and previous.get('id')==proof['id']
                    and prior.get('session')==lease and isinstance(prior.get('owner'),str)
                    and re.fullmatch('[0-9a-f]{32}',prior['owner']) and prior['owner']!=owner):
                # Only the fresh decoder epoch that explicitly carries this
                # old account/content proof may consume this owner handoff.
                proof['previous_owner']=prior['owner']
            value={'schema':1,'account':key,'id':proof['id'],'claim':claim}
            if previous.get('account')==key and previous.get('id')==proof['id'] and isinstance(previous.get('sample'),dict):
                value['sample']=previous['sample']
            _atomic(path,value);_atomic(folder/STATE,proof)
        return proof
    except (OSError,ValueError,KeyError,TypeError,AttributeError):return None


class DecoderWitness:
    """One immutable media-owner binding for one decoder epoch."""
    def __init__(self,data,*,predecessor=None):
        self.data=Path(data);self.proof=None;self.bound=False;self.sample=None;self.last_write=None;self.closed=False
        self.lock=threading.RLock();self.expected=None;self.control_state=None;self.next_bind=0
        self.predecessor=None
        if isinstance(predecessor,dict):
            try:
                if _valid_proof(predecessor):self.predecessor=dict(predecessor)
            except (ValueError,KeyError,TypeError,AttributeError):pass
        try:
            lease,folder=_folder(self.data);media=_read(self.data/'jellyfin/current-media.json')
            if (media.get('session')==lease and media.get('kind')=='vod'
                    and isinstance(media.get('owner'),str) and re.fullmatch('[0-9a-f]{32}',media['owner'])
                    and uuid.UUID(media['id']).hex==media['id']
                    and (folder/'opente3-vod-active').read_text().strip()==media['id']):
                self.expected={key:media[key] for key in ('session','id','owner')}
        except (OSError,ValueError,KeyError,TypeError,AttributeError):pass

    def handoff(self):
        """Carry this epoch's validated account/content across PUMP_STOP only.

        Rapid seeks may stop a fresh input before it presents a picture. It
        may pass on an already accepted, exactly linked proof, but still may
        not save a position or adopt an unrelated owner while doing so.
        """
        with self.lock:
            if self.bound and self.proof:return dict(self.proof)
            if not self.expected:return None
            try:
                _,folder=_folder(self.data);proof=_read(folder/STATE)
                if _valid_proof(proof) and self._matches_epoch(proof) and _current(self.data,proof):return dict(proof)
            except (OSError,ValueError,KeyError,TypeError,AttributeError):pass
            return None

    def _matches_epoch(self,proof):
        if all(proof.get(key)==value for key,value in self.expected.items()):return True
        prior=self.predecessor
        return bool(prior and all(self.expected[key]==prior[key] for key in ('session','id'))
            and proof.get('previous_owner')==self.expected['owner'] and proof.get('owner')!=self.expected['owner']
            and all(proof.get(key)==prior.get(key) for key in
                ('session','id','account','duration_ms','timestamp_offset_ms')))

    def presented(self,seconds,*,paused=False,trick_mode=0):
        # Paused preroll and trick pictures count if they were really shown.
        # Neither a pause nor a rate change extrapolates the last timestamp.
        with self.lock:
            try:
                if self.closed or type(seconds) not in (int,float) or not math.isfinite(seconds):return False
                if not self.bound:
                    # Live playback and unowned decoder epochs must not poll
                    # resume files on every picture. A matching VOD request
                    # can publish its proof just after this epoch starts.
                    if not self.expected:return False
                    now=time.monotonic()
                    if now<self.next_bind:return False
                    self.next_bind=now+.25
                    _,folder=_folder(self.data);proof=_read(folder/STATE)
                    if (not _valid_proof(proof)
                            or not self._matches_epoch(proof)
                            or not _current(self.data,proof)):return False
                    self.proof=proof;self.bound=True;self.predecessor=None
                proof=self.proof
                milliseconds=seconds*1000-proof['timestamp_offset_ms']
                if not 0<=milliseconds<=proof['duration_ms']+1000:return False
                self.sample={'position_ms':min(proof['duration_ms'],int(milliseconds)),
                             'duration_ms':proof['duration_ms'],'session':proof['session'],'owner':proof['owner']}
                return self.flush(force=False)
            except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError):return False

    def flush(self,*,force=True):
        with self.lock:
            try:
                if self.closed or not self.proof or self.sample is None:return False
                now=time.monotonic()
                if not force and self.last_write is not None and now-self.last_write<SAVE_SECONDS:return False
                proof=self.proof;path=_path(self.data,proof['account'],proof['id'])
                with _locked(path):
                    if not _current(self.data,proof):return False
                    _,folder=_folder(self.data)
                    if _read(folder/STATE)!=proof:return False
                    value=_read(path)
                    if value.get('claim')!={'session':proof['session'],'owner':proof['owner']}:return False
                    if value.get('account')!=proof['account'] or value.get('id')!=proof['id']:return False
                    value['sample']=dict(self.sample,updated_ns=time.time_ns())
                    _atomic(path,value)
                self.last_write=now;return True
            except (OSError,ValueError,KeyError,TypeError,AttributeError):return False

    def control(self,paused,speed=1,trick_mode=0):
        with self.lock:
            state=bool(paused),speed,trick_mode
            if state!=self.control_state:self.control_state=state;self.flush()

    def close(self):
        with self.lock:self.flush();self.closed=True


def catalog_position(data,item,source,*,fallback=None):
    """Resolve an already-known catalog owner without a network lookup.

    Never use the selected primary account for an ambiguous multi-server
    item. Standalone offline downloads require recorded transfer provenance.
    """
    try:
        if item.get('_local_download'):
            from jellyfin_downloads import Downloads
            downloads=Downloads(source,root=Path(data)/'downloads')
            downloads.external_enabled=True
            client=downloads.resume_client(item['Id'])
            return position(data,item,client,fallback=fallback)
        section=item.get('_server')
        providers=getattr(source,'sources',None)
        if providers is None:
            if section and section!=getattr(source,'provider_section','jellyfin'):return fallback
            provider=source
        else:
            if section:
                choices=[provider for name,provider in providers if name==section]
            else:
                owner=getattr(source,'owner',{}).get(uuid.UUID(item['Id']).hex)
                choices=[provider for _,provider in providers if provider is owner]
            if len(choices)!=1:return fallback
            provider=choices[0]
        return position(data,item,provider.client,fallback=fallback)
    except (AttributeError,KeyError,TypeError,ValueError):return fallback


def position(data,item,client,*,fallback=None):
    """Overlay a scoped local bookmark without changing watched metadata."""
    if item.get('_metadata_only') or item.get('Type') not in ('Movie','Episode'):return None
    user=item.get('UserData') or {}
    if not isinstance(user,dict):return None
    if user.get('Played'):return None
    try:
        key=account(client)
        if key is None:return fallback
        identity=uuid.UUID(item['Id']).hex;value=_read(_path(data,key,identity))
        if value.get('schema')!=1 or value.get('account')!=key or value.get('id')!=identity:return fallback
        sample=value.get('sample') or {};milliseconds=sample.get('position_ms');duration=sample.get('duration_ms')
        if type(milliseconds) is not int or type(duration) is not int or not 0<=milliseconds<=duration<=MAX_DURATION_MS:return fallback
        ticks=item.get('RunTimeTicks')
        if ticks is not None:
            if type(ticks) not in (int,float) or not math.isfinite(ticks) or not 0<ticks<2**63:return None
            if abs(ticks/10000-duration)>2000:return fallback
        return milliseconds if 1000<=milliseconds<duration-1000 else None
    except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError):return fallback
