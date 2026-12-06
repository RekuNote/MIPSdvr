"""Optional episode continuation after independent natural-completion proofs.

Transport EOF, decoder close, time elapsed and a UI highlight alone never start
playback. The original native player/Mind route remains responsible for playing
the next authenticated library episode. All state is scoped to one UI run and
one accepted VOD HTTP generation; no credentials or transport URLs are stored.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time
import uuid

OPTION='autoplay_next_episode'
PREFIX='opente3-autoplay-'
PROOF_SECONDS=30
DEBOUNCE_SECONDS=.8

def enabled(config=None):
    """Retired (Release53): the original folder action "Play all recordings
    in this group" covers continuous playback, so episode autoplay is off and
    no longer offered in Settings, whatever an older config saved."""
    return False

def set_enabled(value,path=None):
    if type(value) is not bool:raise ValueError('Invalid episode autoplay setting')
    from debian_config import read_settings,save_settings
    config=read_settings(path)
    if not config.has_section('playback'):config.add_section('playback')
    config.set('playback',OPTION,str(value).lower());save_settings(config,path)
    return True

def fingerprint(client):
    url=str(getattr(client,'url','')).rstrip('/')
    user=str(getattr(client,'user_id',''))
    if not url.startswith(('http://','https://')) or not user or getattr(client,'pc_library',False):return None
    return hashlib.sha256((url+'\0'+user).encode()).hexdigest()

def _read(path,limit=16384):
    with Path(path).open('rb') as stream:raw=stream.read(limit+1)
    if len(raw)>limit:raise ValueError('Autoplay state exceeds limit')
    return json.loads(raw)

def _atomic(path,body):
    path=Path(path);fd,name=tempfile.mkstemp(prefix='.autoplay-',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as out:out.write(body)
        os.chmod(name,0o644);os.replace(name,path)
    finally:Path(name).unlink(missing_ok=True)

def run_directory(data):
    data=Path(data);view=_read(data/'viewer-session.json')
    lease=view.get('session_id','')
    if not view.get('running') or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',lease):raise ValueError('No active UI session')
    folder=data/'linuxfs/sessions'/lease/'run'
    if not folder.is_dir():raise ValueError('The UI session has no runtime directory')
    return lease,folder

def begin(data,identity,owner,client,duration_ms,start_ms=0):
    """Called after the original VOD request has opened its permitted stream."""
    identity=uuid.UUID(identity).hex
    if not re.fullmatch('[0-9a-f]{32}',owner):return None
    provider=fingerprint(client)
    if not provider or not 0<=int(start_ms)<int(duration_ms):return None
    lease,folder=run_directory(data)
    try:
        if (folder/'opente3-vod-active').read_text().strip()!=identity:return None
    except FileNotFoundError:return None
    current=_read(Path(data)/'jellyfin/current-media.json')
    if any(current.get(k)!=v for k,v in {'session':lease,'kind':'vod','id':identity,'owner':owner}.items()):return None
    value={'schema':1,'session':lease,'id':identity,'owner':owner,'provider':provider,
           'duration_ms':int(duration_ms),'start_ms':int(start_ms),'started':time.monotonic(),'clean':False}
    _atomic(folder/(PREFIX+'state.json'),json.dumps(value))
    _atomic(folder/(PREFIX+'request'),owner+' '+identity+'\n')
    marker=folder/(PREFIX+'enabled')
    if enabled():marker.touch()
    else:marker.unlink(missing_ok=True)
    return value

def transport_finished(data,proof,*,reason,exit_code,read_timeout,progress):
    if not proof:return False
    lease,folder=run_directory(data)
    value=_read(folder/(PREFIX+'state.json'))
    if lease!=proof['session'] or value.get('owner')!=proof['owner']:return False
    try:out_ms=float(progress.get('out_time_us',0))/1000
    except (ValueError,TypeError,OverflowError):out_ms=0
    clean=(reason=='eof' and exit_code==0 and not read_timeout and math.isfinite(out_ms)
           and out_ms+proof['start_ms']>=proof['duration_ms']-2000)
    value.update(clean=clean,finished=time.monotonic())
    _atomic(folder/(PREFIX+'state.json'),json.dumps(value));return clean

class DecoderWitness:
    """A copied last-frame proof, independent of HTTP/demux EOF and UI state."""
    def __init__(self,data):
        self.data=Path(data);self.proof=None;self.last=0;self.next_bind=0
        try:
            lease,self.folder=run_directory(data);value=_read(self.folder/(PREFIX+'state.json'))
            if value.get('session')==lease:self.proof=value
        except (OSError,ValueError):pass
    def presented(self,seconds,*,paused=False,trick_mode=0):
        try:self._presented(seconds,paused=paused,trick_mode=trick_mode)
        except (OSError,ValueError,KeyError,TypeError,OverflowError):pass
    def control(self,paused,speed,trick_mode):
        if not self.proof:return
        try:_atomic(self.folder/(PREFIX+'decoder-control.json'),json.dumps(
            {'owner':self.proof['owner'],'paused':bool(paused),'trick':bool(trick_mode or speed!=1)}))
        except (OSError,ValueError,KeyError,TypeError):pass
    def _presented(self,seconds,*,paused=False,trick_mode=0):
        if paused or trick_mode or seconds is None:return
        now=time.monotonic()
        if now>=self.next_bind:
            self.next_bind=now+1
            try:
                lease,folder=run_directory(self.data);current=_read(folder/(PREFIX+'state.json'))
                media=_read(self.data/'jellyfin/current-media.json')
                if (current.get('session')!=lease or media.get('kind')!='vod' or
                    media.get('owner')!=current.get('owner')):self.proof=None;return
                self.folder=folder;self.proof=current
            except (OSError,ValueError):self.proof=None;return
        proof=self.proof
        if not proof:return
        milliseconds=float(seconds)*1000
        if not math.isfinite(milliseconds) or milliseconds<proof['duration_ms']-1000:return
        if now-self.last<.1:return
        self.last=now
        try:
            current=_read(self.folder/(PREFIX+'state.json'))
            if current.get('owner')!=proof['owner']:return
            _atomic(self.folder/(PREFIX+'presented.json'),json.dumps(
                {'owner':proof['owner'],'position_ms':milliseconds,'observed':now}))
        except (OSError,ValueError):pass

def _sequence(item):
    values=item.get('ParentIndexNumber'),item.get('IndexNumber')
    if any(type(v) is not int or v<0 for v in values):return None
    return values

def next_episode(source,identity,provider):
    """Resolve one unambiguous following file on this exact authorized account."""
    identity=uuid.UUID(identity).hex
    choices=[(section,owner) for section,owner in getattr(source,'sources',
        [(getattr(source,'provider_section','jellyfin'),source)]) if fingerprint(owner.client)==provider]
    if len(choices)!=1:return None
    section,owner=choices[0];client=owner.client
    policy=client.get('Users/'+client.user_id,_timeout=3).get('Policy') or {}
    if policy.get('IsDisabled') or not policy.get('EnableMediaPlayback',True):return None
    current=client.get(f'Users/{client.user_id}/Items/{identity}',_timeout=3)
    if current.get('Type')!='Episode' or uuid.UUID(current['Id']).hex!=identity:return None
    series=uuid.UUID(current['SeriesId']).hex;key=_sequence(current)
    if key is None:return None
    selected=getattr(owner,'selected_libraries',None);allowed=None
    if selected:
        libraries=selected()
        if libraries is None:return None
        allowed={uuid.UUID(row['Id']).hex for row in libraries}
        ancestors=client.get(f'Items/{identity}/Ancestors',userId=client.user_id,_timeout=3)
        if not allowed.intersection(uuid.UUID(row['Id']).hex for row in ancestors):return None
    end=current.get('IndexNumberEnd')
    if type(end) is int and end>=key[1]:key=(key[0],end)
    rows=[];seen=set();deadline=time.monotonic()+8;expected_total=None
    for offset in range(0,2000,200):
        page=client.get(f'Shows/{series}/Episodes',userId=client.user_id,startIndex=offset,limit=200,
            isMissing='false',_timeout=3)
        items=page.get('Items') or [];total=page.get('TotalRecordCount')
        if type(total) is not int or not 0<=total<=2000 or len(items)>200:return None
        if expected_total is not None and total!=expected_total:return None
        expected_total=total
        for item in items:
            found=uuid.UUID(item['Id']).hex
            if found in seen:return None
            seen.add(found)
            if item.get('Type')!='Episode' or uuid.UUID(item.get('SeriesId','')).hex!=series:return None
            if item.get('IsMissing') or item.get('IsVirtualItem') or item.get('LocationType')=='Virtual':continue
            order=_sequence(item)
            if order is not None and order>key:rows.append((order,found))
        if offset+len(items)>=total:break
        if not items or time.monotonic()>deadline:return None
    else:return None
    if len(seen)!=expected_total:return None
    if not rows:return None
    order=min(row[0] for row in rows);following=[found for position,found in rows if position==order]
    if len(following)!=1:return None
    following=following[0]
    item=client.get(f'Users/{client.user_id}/Items/{following}',_timeout=3)
    if item.get('Type')!='Episode' or uuid.UUID(item['Id']).hex!=following or uuid.UUID(item['SeriesId']).hex!=series:return None
    if allowed is not None:
        ancestors=client.get(f'Items/{following}/Ancestors',userId=client.user_id,_timeout=3)
        if not allowed.intersection(uuid.UUID(row['Id']).hex for row in ancestors):return None
    info=client.get(f'Items/{following}/PlaybackInfo',userId=client.user_id,_timeout=3)
    if not info.get('MediaSources'):return None
    return {'action':'play','identity':following,'section':section}

class Coordinator:
    def __init__(self,data):self.data=Path(data);self.last_dispatch=0
    def candidate(self,ignore_claim=None):
        on=enabled();lease,folder=run_directory(self.data)
        marker=folder/(PREFIX+'enabled')
        if not on:marker.unlink(missing_ok=True);return None
        value=_read(folder/(PREFIX+'state.json'))
        owner=value.get('owner','');identity=value.get('id','')
        if value.get('session')!=lease or not re.fullmatch('[0-9a-f]{32}',owner):return None
        now=time.monotonic()
        current=_read(self.data/'jellyfin/current-media.json')
        if any(current.get(k)!=v for k,v in {'session':lease,'kind':'vod','id':identity,'owner':owner}.items()):
            marker.unlink(missing_ok=True);return None
        if (folder/'opente3-vod-active').read_text().strip()!=identity:
            marker.unlink(missing_ok=True);return None
        if not marker.exists():marker.touch()
        if not value.get('clean') or not 0<=now-value['finished']<=PROOF_SECONDS or now-value['started']<10:return None
        eos=folder/(PREFIX+'eos')
        if eos.read_text().split()!=[owner,identity]:return None
        age=time.time()-eos.stat().st_mtime
        if not DEBOUNCE_SECONDS<=age<=PROOF_SECONDS:return None
        witness=_read(folder/(PREFIX+'presented.json'))
        if witness.get('owner')!=owner or not 0<=now-witness.get('observed',0)<=PROOF_SECONDS:return None
        try:
            control=_read(folder/(PREFIX+'decoder-control.json'))
            if control.get('owner')==owner and (control.get('paused') or control.get('trick')):return None
        except FileNotFoundError:pass
        position=witness.get('position_ms',0)
        if not isinstance(position,(int,float)) or not math.isfinite(position) or position<value['duration_ms']-1000:return None
        key=folder/(PREFIX+'key')
        try:
            if key.read_text().split()==[owner,identity] and key.stat().st_mtime>=eos.stat().st_mtime-2:return None
        except FileNotFoundError:pass
        if (owner!=ignore_claim and (folder/(PREFIX+'claimed-'+owner)).exists()) or now-self.last_dispatch<10:return None
        return value
    def prepare(self,adapter,actions):
        try:value=self.candidate()
        except (OSError,ValueError,KeyError,TypeError):return None
        if not value:return None
        _,folder=run_directory(self.data)
        try:
            with (folder/(PREFIX+'claimed-'+value['owner'])).open('x'):pass
        except FileExistsError:return None
        # Claim before any network lookup: a failed lookup/dispatch never spins
        # or retries another item on repeated EOF, including after a restart.
        try:
            request=next_episode(adapter.source,value['id'],value['provider'])
            if request is None:return None
            result=actions.prepare(request)
            native=result.get('_native_request')
            if not native:return None
            # Revalidate after bounded provider requests without treating our
            # own one-shot claim as an invalidation of the original proofs.
            verified=self.candidate(ignore_claim=value['owner'])
            if not verified or verified['owner']!=value['owner']:return None
            _atomic(folder/(PREFIX+'next'),request['identity']+' '+str(int(time.time())+10)+' '+value['owner']+'\n')
            self.last_dispatch=time.monotonic()
            return native
        except (OSError,ValueError,KeyError,TypeError,PermissionError):return None
