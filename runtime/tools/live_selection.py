"""One playback policy for startup, the mini-player and full-screen Live TV."""
import json,sqlite3,time,os,hashlib,re,tempfile
from contextlib import closing
from pathlib import Path

def _lineup_hash(identities):
    return hashlib.sha256('\n'.join(sorted(identities)).encode()).hexdigest()

def remember_present(data,source,entries):
    """Publish already-fetched fresh-provider IDs; retain the cached lineup."""
    inventory=getattr(source,'_channel_inventory',None)
    rows=inventory[1] if inventory else entries
    offline=set(getattr(source,'_live_unavailable',{}))
    identities={row.get('Id',row.get('id')) for row in rows
                if row.get('_server',getattr(source,'provider_section','jellyfin')) not in offline}
    identities={identity for identity in identities if isinstance(identity,str) and re.fullmatch('[0-9a-f]{32}',identity)}
    if len(identities)>10000 or len(entries)>10000:raise ValueError('Live inventory exceeds bound')
    target=Path(data)/'jellyfin/live-current-inventory.json'
    target.parent.mkdir(parents=True,exist_ok=True)
    descriptor,name=tempfile.mkstemp(prefix='.live-current-inventory-',dir=target.parent)
    temporary=Path(name)
    try:
        with os.fdopen(descriptor,'w',encoding='utf-8') as output:
            json.dump({'checked_at':time.time(),'lineup':_lineup_hash(e['id'] for e in entries),
                       'identities':sorted(identities)},output)
        temporary.chmod(0o600);temporary.replace(target)
    finally:temporary.unlink(missing_ok=True)

def _present(data,channels):
    try:
        path=Path(data)/'jellyfin/live-current-inventory.json'
        if path.stat().st_size>1024*1024:return None
        row=json.loads(path.read_text());identities=row['identities']
        if not -60<=time.time()-row['checked_at']<=15*60:return None
        if row['lineup']!=_lineup_hash(c[2] for c in channels):return None
        if not isinstance(identities,list) or len(identities)>10000:return None
        if any(not isinstance(i,str) or not re.fullmatch('[0-9a-f]{32}',i) for i in identities):return None
        return set(identities)
    except (OSError,ValueError,KeyError,TypeError):return None

def automatic(data,channels,usable,last=None):
    """Choose an automatic fallback; explicit valid selections keep priority."""
    present=_present(data,channels)
    candidates=[c for c in usable if present is None or c[2] in present]
    explicit=next((c for c in candidates if c[2]==last),None)
    if explicit:return explicit
    try:
        path=Path(data)/'live-channel-health.json'
        health=json.loads(path.read_text()) if path.stat().st_size<=2*1024*1024 else {}
    except (OSError,ValueError):health={}
    healthy=[c for c in candidates if health.get(c[2],{}).get('available') is True]
    return next(iter(healthy or candidates),None)

def startup(data,session,channels,usable):
    """Lowest visible displayed number, using this process's staged view only.

    Saved preferences may describe a pending change. The validated session
    table is the one the native numeric-input/Guide adapters actually use.
    This returns the unchanged native number/UUID for the chosen display row.
    """
    from channel_numbers import Crosswalk,preferences
    entries=[{'id':identity,'number':(major,minor)} for major,minor,identity in channels]
    crosswalk=Crosswalk(entries)
    path=Path(data)/'linuxfs/sessions'/session/'etc/opente3-channel-numbers.tsv'
    try:
        if path.is_symlink() or path.stat().st_size>2*1024*1024:raise ValueError('Invalid session number table')
        raw=path.read_bytes();lines=raw.decode('ascii').splitlines()
        if not lines or lines[0]!='OPENTE3_CHANNEL_NUMBERS\t1\tcustom':raise ValueError('Default session numbers')
        overrides={}
        for line in lines[1:]:
            fields=line.split('\t')
            if len(fields)!=5 or any(not field.isdecimal() for field in fields[:4]):raise ValueError('Invalid session number table')
            major,minor,display_major,display_minor=map(int,fields[:4]);identity=fields[4]
            original=crosswalk.by_native.get((major,minor))
            if original is None or original.id!=identity or identity in overrides:raise ValueError('Session number identity differs')
            overrides[identity]=(display_major,display_minor)
        if len(overrides)!=len(entries):raise ValueError('Incomplete session number table')
        active=Crosswalk(entries,preferences({'version':1,'mode':'custom','overrides':overrides}))
        if active.wire()!=raw:raise ValueError('Noncanonical session number table')
        crosswalk=active
    except (OSError,ValueError,UnicodeError):pass
    present=_present(data,channels)
    candidates=[row for row in usable if present is None or row[2] in present]
    return min(candidates,key=lambda row:(crosswalk.by_id[row[2]].display_number,row[2]),default=None)

def snapshot(data):
    data=Path(data)
    channels=[]
    for line in (data/'jellyfin/jellyfin-channel-map.tsv').read_text().splitlines():
        p=line.split()
        if len(p)>=3:channels.append((int(p[0]),int(p[1]),p[2]))
    try:
        session=json.loads((data/'viewer-session.json').read_text())['session_id']
        index=data/'linuxfs/sessions'/session/'run/opente3-channel-index.tsv'
    except (OSError,ValueError,KeyError):index=None
    if index and index.exists():
        rows=[tuple(map(int,line.split())) for line in index.read_text().splitlines()]
        by_id={i:(a,b) for i,a,b,bits in rows};hidden={(a,b) for i,a,b,bits in rows if not bits&2}
    else:
        # A fresh installation can already have a configured provider while
        # the original firmware has never run. This publisher precedes its
        # database conversion; a read-only cache lookup must not prevent that
        # first boot. Do not create a database or write inferred hide bits.
        by_id={};hidden=set()
        database=data/'linuxfs/runtime/db/UclDb.sqlite'
        if database.is_file():
            with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True,timeout=.3)) as db:
                tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if {'UclChannel','UclChannelBodyAnnex'} <= tables:
                    by_id={int(i):(int(a),int(b or 0)) for i,a,b in db.execute('SELECT channelId,majorNumber,minorNumber FROM UclChannel')}
                    hidden={(int(a),int(b or 0)) for a,b in db.execute(
                        'SELECT u.majorNumber,u.minorNumber FROM UclChannelBodyAnnex b JOIN UclChannel u '
                        'ON u.channelId=b.channelId WHERE b.bodyId=0 AND (b.channelBitMask&2)!=0 AND (b.channelBitValue&2)=0')}
    # The firmware acknowledges a Channel List change before its asynchronous
    # SQL commit. The native SetBits hook mirrors that live state immediately.
    try:
        session=json.loads((data/'viewer-session.json').read_text())['session_id']
        directory=data/'linuxfs/sessions'/session/'run/opente3-channel-visibility'
        for path in directory.glob('[0-9]*'):
            if not path.name.isdigit():continue
            number=by_id.get(int(path.name))
            if number:
                if path.read_text().strip()=='1':hidden.discard(number)
                else:hidden.add(number)
    except (OSError,ValueError,KeyError):pass
    unavailable=set()
    try:
        health=json.loads((data/'live-channel-health.json').read_text())
        unavailable.update(i for i,v in health.items() if v.get('available') is False)
    except (OSError,ValueError):pass
    from guide_availability import read as guide_availability
    empty=guide_availability(data)
    if empty is not None:unavailable.update(empty['identities'])
    return sorted(channels),hidden,unavailable

def allowed(data,identity):
    channels,hidden,unavailable=snapshot(data)
    return identity not in unavailable and any(i==identity and (a,b) not in hidden for a,b,i in channels)

def following(data,identity=None):
    channels,hidden,unavailable=snapshot(data)
    usable=[c for c in channels if c[:2] not in hidden and c[2] not in unavailable]
    if not usable:return None
    current=next((c for c in channels if c[2]==identity),None)
    present=_present(data,channels)
    if current not in usable or present is not None and identity not in present:
        return automatic(data,channels,usable)
    return next((c for c in usable if current and c[:2]>current[:2]),usable[0])

def publish(data,session,initial=False):
    """The native adapter sees only opaque channel numbers, never credentials."""
    channels,hidden,unavailable=snapshot(data)
    directory=Path(data)/'linuxfs/sessions'/session/'etc'
    for name,rows in [('opente3-hidden-channels.tsv',sorted(hidden))]:
        content=''.join(f'{a}\t{b}\n' for a,b in rows)
        path=directory/name
        if path.exists() and path.read_text()==content:continue
        pending=path.with_suffix(f'.{os.getpid()}.pending');pending.write_text(content);pending.chmod(0o644);pending.replace(path)
    preferred=directory/'opente3-preferred-live-channel.tsv'
    # A first native cache snapshot may precede channel restoration and have
    # no received channels. Do not keep that empty derived selection forever:
    # the regular publisher can seed it once a genuinely visible channel exists.
    # A populated preference and every user-owned visibility bit are untouched.
    if initial or not preferred.exists() or not preferred.read_text().strip():
        usable=[c for c in channels if c[:2] not in hidden and c[2] not in unavailable]
        target=startup(data,session,channels,usable)
        if target is not None or not preferred.exists():
            pending=preferred.with_suffix(f'.{os.getpid()}.pending')
            pending.write_text(f'{target[0]}\t{target[1]}\n' if target else '')
            pending.chmod(0o644);pending.replace(preferred)

