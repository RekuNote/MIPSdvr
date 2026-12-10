"""Emby user-account API adapter, with reversible numeric item identifiers.

The application keeps UUID-shaped item keys; requests translate those keys back
to Emby's original decimal IDs. Metadata provider IDs and stream indices stay as
authored. All API and media access uses the selected user's token.
"""
import json
import hashlib
import re
import uuid
from urllib.error import HTTPError,URLError
from urllib.parse import parse_qsl,quote,urlencode,urlsplit,urlunsplit
from urllib.request import Request,urlopen
from jellyfin_catalog import Jellyfin
from media_servers import server_base_url

PREFIX='eb'
ID_FIELDS=frozenset(('Id','ItemId','SeriesId','SeasonId','ChannelId','ParentId','AlbumId','ArtistId',
                    'RecordingId','PrimaryImageItemId','BackdropImageItemId','ThumbImageItemId','ParentBackdropItemId',
                    'ParentThumbItemId','ParentLogoItemId','ParentPrimaryImageItemId','DisplayParentId'))


def normal_id(value,owner='000000000000'):
    text=str(value)
    if re.fullmatch(r'[0-9]+',text):
        if len(text)>20 or int(text)>0xffffffffffffffff:raise ValueError('Unsupported Emby item identifier')
        if not re.fullmatch(r'[0-9a-f]{12}',owner):raise ValueError('Invalid Emby account namespace')
        return PREFIX+owner+format(len(text),'02x')+format(int(text),'016x')
    try:return uuid.UUID(text).hex
    except (ValueError,TypeError,AttributeError):return text


def raw_id(value,owner=None):
    if not isinstance(value,str):return value
    try:key=uuid.UUID(value).hex
    except (ValueError,TypeError,AttributeError):return value
    if key.startswith(PREFIX):
        length=int(key[14:16],16);number=str(int(key[16:],16))
        if 1<=length<=20 and len(number)<=length:
            if owner is not None and key[2:14]!=owner:raise ValueError('Emby item belongs to a different account')
            return number.zfill(length)
    return value


def normalise(value,owner='000000000000'):
    if isinstance(value,list):return [normalise(row,owner) for row in value]
    if not isinstance(value,dict):return value
    return {key:(normal_id(item,owner) if key in ID_FIELDS and isinstance(item,(str,int)) and not isinstance(item,bool)
                 else item if key=='ProviderIds' else normalise(item,owner)) for key,item in value.items()}


def raw_values(value,owner=None):
    if isinstance(value,dict):return {key:raw_values(item,owner) for key,item in value.items()}
    if isinstance(value,list):return [raw_values(item,owner) for item in value]
    if isinstance(value,tuple):return tuple(raw_values(item,owner) for item in value)
    if isinstance(value,str):
        if ',' in value:return ','.join(str(raw_id(item,owner)) for item in value.split(','))
        return raw_id(value,owner)
    return value


class EmbyClient(Jellyfin):
    server_type='emby'
    def __init__(self,url,token,user_id=None,*,server_type=None):
        self.token=token
        self.id_namespace=hashlib.sha256((server_base_url('emby',url)+'\n'+str(user_id or token)).encode()).hexdigest()[:12]
        super().__init__(server_base_url('emby',url),token,user_id)
        self.id_namespace=hashlib.sha256((self.url+'\n'+str(self.user_id)).encode()).hexdigest()[:12]

    def normal_id(self,value):return normal_id(value,self.id_namespace)

    def request_headers(self):
        return {'Authorization':self.authorization,'X-Emby-Authorization':self.authorization,'X-Emby-Token':self.token}

    def request_url(self,path,**params):
        parsed=urlsplit(str(path))
        if parsed.scheme or parsed.netloc:raise ValueError('Use a server-relative Emby path')
        raw='/'.join(quote(str(raw_id(part,self.id_namespace)),safe=':@') for part in parsed.path.lstrip('/').split('/'))
        query=dict(parse_qsl(parsed.query,keep_blank_values=True));query.update(params)
        query=raw_values(query,self.id_namespace)
        return self.url+'/'+raw+('?' + urlencode(query,doseq=True) if query else '')

    def open(self,path,*,timeout=15,headers=None,method='GET',**params):
        request=Request(self.request_url(path,**params),method=method)
        for key,value in {**self.request_headers(),**(headers or {})}.items():request.add_unredirected_header(key,str(value))
        return urlopen(request,timeout=timeout)

    def get_bytes(self,path,*,timeout=15,max_bytes=20<<20,**params):
        with self.open(path,timeout=timeout,**params) as response:
            value=response.read(max_bytes+1)
        if len(value)>max_bytes:raise ValueError('Emby image response is too large')
        return value

    def _json_request(self,path,method,payload,params,timeout=15):
        from jellyfin_connection_stats import record
        key=getattr(self,'connection_stats_key',None);record(key,'attempt')
        data=json.dumps(raw_values(payload,self.id_namespace)).encode() if payload is not None else b'' if method=='POST' else None
        request=Request(self.request_url(path,**params),data=data,method=method,
                        headers={'Accept':'application/json','Content-Type':'application/json'})
        from app_identity import version
        request.add_header('User-Agent','MIPSdvr/'+version())
        for name,value in self.request_headers().items():request.add_unredirected_header(name,value)
        try:
            with urlopen(request,timeout=timeout) as response:
                body=response.read();value=json.loads(body) if body else {}
            record(key,'success')
            return value if path=='Users/Me' else normalise(value,self.id_namespace)
        except HTTPError as error:
            record(key,'failure','HTTP '+str(error.code))
            # Servers without a Live TV plugin expose no guide/recordings;
            # permission failures still propagate rather than elevating access.
            if method=='GET' and error.code in (404,501) and path.startswith('LiveTv/'):
                return {'Items':[],'TotalRecordCount':0}
            raise ValueError('Emby returned HTTP '+str(error.code)) from None
        except (URLError,TimeoutError,json.JSONDecodeError) as error:
            record(key,'failure',type(error).__name__)
            raise ValueError('Could not read the Emby response') from None
