"""Original Trio preview metadata from verified recording/channel facts only.

No network, item lookups or channel refresh runs in this formatter. Enum
spellings and field names come from the original libtrio generated schema.
"""
import functools
import hashlib
import json
from pathlib import Path
import re
import uuid

TV={'TV-Y':'y','TV-Y7':'y7','TV-Y7-FV':'y7','TV-G':'g','TV-PG':'pg','TV-14':'14','TV-MA':'ma'}
MPAA={'G':'g','PG':'pg','PG-13':'pg13','R':'r','NC-17':'nc17','NR':'nr','UNRATED':'nr','NOT RATED':'nr'}


def _identity(value):
    try:return uuid.UUID(str(value)).hex
    except (ValueError,TypeError,AttributeError):return None


def _provider(item,source):
    section=item.get('_server')
    if section:return section
    if source is None:return None
    if not hasattr(source,'sources'):return getattr(source,'provider_section','jellyfin')
    owner=getattr(source,'owner',{}).get(_identity(item.get('Id')))
    return next((section for section,candidate in source.sources if candidate is owner),None)


def _channel(item,source,section):
    identity=_identity(item.get('ChannelId'))
    if not identity or source is None or section is None:return None
    snapshot=getattr(source,'_channel_inventory',None)
    rows=snapshot[1] if isinstance(snapshot,tuple) and len(snapshot)==2 else []
    # Only the in-memory inventory returned by selected provider accounts.
    for row in rows:
        owner=row.get('_server',getattr(source,'provider_section',None))
        if owner==section and _identity(row.get('Id'))==identity:return row
    return None


def _hd(item):
    if type(item.get('IsHD')) is bool:return item['IsHD']
    streams=item.get('MediaStreams') or []
    if not streams:
        streams=[stream for media in item.get('MediaSources') or [] for stream in media.get('MediaStreams') or []]
    values=[]
    for stream in streams:
        if str(stream.get('Type','')).lower()!='video' or stream.get('IsAttachedPic'):continue
        width,height=stream.get('Width'),stream.get('Height')
        if type(width) is int and type(height) is int and width>0 and height>0:
            values.append(width>=1280 or height>=720)
    return any(values) if values else None


@functools.lru_cache(maxsize=4)
def _native_entries(path,stamp,size):
    if size>4*1024*1024:return []
    try:
        value=json.loads(Path(path).read_text(encoding='utf-8'))
        return value if isinstance(value,list) else []
    except (OSError,ValueError):return []


def _logo(item,source,section):
    if section is None or _identity(item.get('ChannelId')) is None:return {}
    from setup_linux_translation import data_root
    root=data_root();path=root/'jellyfin/import-channels.json'
    try:
        info=path.stat();rows=_native_entries(str(path),info.st_mtime_ns,info.st_size)
        row=next((row for row in rows if _identity(row.get('id'))==_identity(item.get('ChannelId'))),None)
        if not row or row.get('provider',section)!=section:return {}
        if row.get('provider_account'):
            provider=next((candidate for key,candidate in getattr(source,'sources',[(section,source)]) if key==section),None)
            client=getattr(provider,'client',None);auth=str(getattr(client,'authorization',''))
            token=re.search(r'(?:^|,)\s*Token="([^"]+)"',auth)
            key='\n'.join((section,str(getattr(client,'url','')),str(getattr(client,'user_id','')),token.group(1) if token else auth))
            if hashlib.sha256(key.encode()).hexdigest()!=row['provider_account']:return {}
        elif _channel(item,source,section) is None:return {}
        number=row['number'];major=number[0]
        if type(major) is not int or not 1<=major<=65535:return {}
        image=root/'jellyfin/logos'/(str(major)+'.png')
        if image.is_symlink() or not image.is_file():return {}
        # channel_logos.prepare uses exactly major as the native logoIndex;
        # native/channel_logos.c already resolves this guest-visible file.
        return dict(logoIndex=major,channelLogoUrl='file:///.opente3/logos/'+str(major)+'.png')
    except (OSError,ValueError,KeyError,TypeError):return {}


def metadata(item,source=None):
    """Return optional recording/content fields; omit every unknown value."""
    result={};rating=str(item.get('OfficialRating') or '').upper().strip()
    if rating in TV:result['tvRating']=TV[rating]
    elif rating in MPAA:result['mpaaRating']=MPAA[rating]
    hd=_hd(item)
    if hd is not None:result['hdtv']=hd
    section=_provider(item,source);cached=_channel(item,source,section) or {}
    name=item.get('ChannelName') or cached.get('Name')
    number=item.get('ChannelNumber') or cached.get('ChannelNumber')
    channel={}
    if name:channel.update(name=str(name),callSign=str(name))
    if number is not None and re.fullmatch(r'[1-9][0-9]{0,4}(?:[.-][0-9]{1,3})?',str(number)):
        channel['channelNumber']=str(number).replace('-','.')
    if type(cached.get('IsHD')) is bool:channel['isHdtv']=cached['IsHD']
    channel.update(_logo(item,source,section))
    if channel:result['channel']={'type':'channel',**channel}
    return result
