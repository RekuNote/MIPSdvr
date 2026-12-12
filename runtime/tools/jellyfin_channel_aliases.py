"""Explicit private channel identity aliases, fenced to one server/account.

No channel is matched by name, number or stream URL. A verified private pair
keeps the old application UUID while requests use the server's current UUID.
"""
import json
from pathlib import Path
from urllib.parse import parse_qsl,urlencode,urlsplit
import uuid

CONFIG=None  # Tests may override the path; normal scope follows data_root().
MAX_BYTES=262144
REQUEST_IDS=frozenset(('id','ids','itemid','itemids','channelid','channelids'))
PRESERVE=frozenset(('ProviderIds','MediaSources','MediaStreams'))


def key(value):
    try:return uuid.UUID(value).hex if isinstance(value,str) else None
    except (ValueError,TypeError,AttributeError):return None


class Aliases:
    def __init__(self,pairs=()):
        pairs=tuple(pairs)
        self.to_raw=dict(pairs)
        self.to_stable={raw:stable for stable,raw in pairs}

    def identity(self,value,*,raw=False):
        return (self.to_raw if raw else self.to_stable).get(key(value),value)

    def request(self,value,field=None):
        if not self.to_raw:return value
        if isinstance(value,dict):
            return {name:item if name in PRESERVE else self.request(item,name) for name,item in value.items()}
        if isinstance(value,(list,tuple)):
            return [self.request(item,field) for item in value]
        if isinstance(value,str) and str(field).casefold() in REQUEST_IDS:
            return ','.join(str(self.identity(part,raw=True)) for part in value.split(','))
        return value

    def response(self,value):
        if not self.to_stable:return value
        if isinstance(value,list):return [self.response(item) for item in value]
        if not isinstance(value,dict):return value
        return {name:(item if name in PRESERVE else self.identity(item) if name in ('Id','ChannelId')
                      else self.response(item)) for name,item in value.items()}

    def url(self,endpoint,path,params):
        parsed=urlsplit(str(path))
        if parsed.scheme or parsed.netloc or parsed.fragment:
            raise ValueError('Use a relative Jellyfin server route')
        parts=parsed.path.lstrip('/').split('/')
        route='/'.join(str(self.identity(part,raw=True)) if at and parts[at-1].casefold() in
                       ('items','videos','channels') else part for at,part in enumerate(parts))
        query={}
        for name,value in parse_qsl(parsed.query,keep_blank_values=True):
            if name in query:
                if not isinstance(query[name],list):query[name]=[query[name]]
                query[name].append(value)
            else:query[name]=value
        query.update(params)
        query=self.request(query)
        return endpoint.rstrip('/')+'/'+route+('?' + urlencode(query,doseq=True) if query else '')


def _read(client,path):
    section=getattr(client,'provider_section',None)
    endpoint=getattr(client,'url',None);user=getattr(client,'user_id',None)
    if (getattr(client,'server_type','jellyfin')!='jellyfin' or not section or not user
            or not (section=='jellyfin' or str(section).startswith('jellyfin.'))):return Aliases()
    with path.open('rb') as stream:raw=stream.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:raise ValueError('Channel aliases exceed limit')
    value=json.loads(raw)
    if not isinstance(value,dict) or value.get('version')!=1:raise ValueError('Invalid channel aliases')
    accounts=value.get('accounts')
    if not isinstance(accounts,list) or len(accounts)>32:raise ValueError('Invalid alias accounts')
    matches=[row for row in accounts if isinstance(row,dict) and row.get('section')==section
             and row.get('endpoint')==endpoint and row.get('user_id')==user]
    if not matches:return Aliases()
    if len(matches)!=1:raise ValueError('Ambiguous alias account')
    rows=matches[0].get('aliases')
    if not isinstance(rows,list) or len(rows)>512:raise ValueError('Invalid alias pairs')
    pairs=[];stable_ids=set();raw_ids=set()
    for row in rows:
        if not isinstance(row,dict) or row.get('verified') is not True:raise ValueError('Unverified channel alias')
        stable=key(row.get('stable_id'));current=key(row.get('raw_id'))
        if not stable or not current or stable==current or stable in stable_ids or current in raw_ids:
            raise ValueError('Invalid channel alias identity')
        stable_ids.add(stable);raw_ids.add(current);pairs.append((stable,current))
    if stable_ids & raw_ids:raise ValueError('Channel alias chains are unsupported')
    return Aliases(pairs)


def for_client(client,path=None):
    """Reload atomically replaced private settings without changing cache accounts."""
    if path is None:
        if CONFIG is not None:path=CONFIG
        else:
            from setup_linux_translation import data_root
            path=Path(data_root())/'jellyfin/channel-identity-aliases.json'
    path=Path(path)
    scope=(getattr(client,'provider_section',None),getattr(client,'url',None),getattr(client,'user_id',None),
           getattr(client,'server_type','jellyfin'))
    try:
        info=path.stat();signature=(str(path),scope,info.st_dev,info.st_ino,info.st_mtime_ns,info.st_size)
    except OSError:signature=(str(path),scope,None)
    previous=getattr(client,'_channel_alias_state',None)
    if previous and previous[0]==signature:return previous[1]
    try:aliases=_read(client,path)
    except (OSError,ValueError,TypeError,KeyError):aliases=Aliases()
    client._channel_alias_state=(signature,aliases)
    return aliases
