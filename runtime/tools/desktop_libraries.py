"""Paired PC media registry and same-peer transport; credentials stay on the host.

This is a distinct device inventory. Registering a PC does not add a Jellyfin
provider or put its files in My Shows or On Demand. Only completed downloads
become local recordings. Native clients receive loopback URLs and opaque IDs.
"""
import collections, hashlib, ipaddress, json, os, re, secrets, threading, time, uuid
from pathlib import Path
from urllib.parse import urlencode,urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener, ProxyHandler
from urllib.error import HTTPError

PORT=11441
STATE=Path('/var/lib/opentivo-desktop/pc-libraries.json')
KINDS={'music','photos','movies','shows'}
TYPES={'Folder','Movie','Series','Season','Episode','Audio','MusicAlbum','MusicArtist','Photo'}
PLAYABLE={'Movie','Episode'}
TOKEN=re.compile(r'[A-Za-z0-9_-]{32,256}')
IDENTITY=re.compile(r'[0-9a-f]{32}')
NATIVE='http://10.0.2.2:11440/native/pc-libraries'


class PCUnavailable(OSError):
    def __init__(self):super().__init__('The selected PC library is unavailable')


def identity(value):
    if not isinstance(value,str) or not IDENTITY.fullmatch(value):raise ValueError('Invalid library identity')
    return value


def text(value,limit=300):
    if not isinstance(value,str) or len(value)>limit or any(ord(c)<32 for c in value):raise ValueError('Invalid library text')
    return value.strip()


def number(value,maximum=10**15):
    if type(value) is not int or not 0<=value<=maximum:raise ValueError('Invalid library number')
    return value


def peer_address(value):
    try:peer=ipaddress.ip_address(value)
    except ValueError:raise PermissionError('A literal local network peer is required') from None
    if peer.is_unspecified or peer.is_multicast or not (peer.is_private or peer.is_link_local or peer.is_loopback):
        raise PermissionError('A local network peer is required')
    if '%' in value:raise PermissionError('Scoped peer addresses are unsupported')
    return peer.compressed


def safe_range(value):
    if value is None or value=='':return None
    if not isinstance(value,str) or not re.fullmatch(r'bytes=(?:[0-9]{1,15}-[0-9]{0,15}|-[0-9]{1,15})',value):
        raise ValueError('One byte range is required')
    start,_,end=value[6:].partition('-')
    if start and end and int(end)<int(start) or not start and int(end)==0:raise ValueError('Invalid byte range')
    return value


def safe_etag(value):
    if value is None or value=='':return None
    if not isinstance(value,str) or not re.fullmatch(r'(?:W/)?"[!#-~]{1,200}"',value):raise ValueError('Invalid media validator')
    return value


def native_id(pc,item):return uuid.uuid5(uuid.NAMESPACE_URL,'opentivo:pc-item:'+identity(pc)+':'+identity(item)).hex


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise PCUnavailable()


class Registry:
    def __init__(self,path=STATE,*,opener=None,clock=time.time,ids_path=None):
        self.path=Path(path);self.clock=clock;self.lock=threading.RLock()
        self.ids_path=Path(ids_path) if ids_path is not None else None
        self.opener=opener or build_opener(ProxyHandler({}),NoRedirect())
        try:
            value=json.loads(self.path.read_text())
            if not isinstance(value,dict) or value.get('schema')!=1:raise ValueError()
            self.pcs=value['pcs'];self.refs=collections.OrderedDict(value.get('refs') or {})
            if not isinstance(self.pcs,dict) or len(self.pcs)>32 or len(self.refs)>16384:raise ValueError()
        except FileNotFoundError:self.pcs={};self.refs=collections.OrderedDict()
        except (ValueError,KeyError,TypeError):raise ValueError('The PC library registry is invalid') from None
    def save(self):
        # This file contains credentials. It is never copied into the guest.
        self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.path.parent.chmod(0o700)
        temporary=self.path.with_name('.pc-libraries-'+secrets.token_hex(8)+'.tmp')
        fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as output:
                json.dump(dict(schema=1,pcs=self.pcs,refs=self.refs),output);output.flush();os.fsync(output.fileno())
            os.replace(temporary,self.path)
            if self.ids_path is not None:
                # Non-authorizing routing hints only. Remember retired IDs so
                # a revoked PC item never falls back to another provider.
                try:old=json.loads(self.ids_path.read_text()) if self.ids_path.stat().st_size<=2*1024*1024 else []
                except (OSError,ValueError):old=[]
                known=list(dict.fromkeys([x for x in old if isinstance(x,str) and IDENTITY.fullmatch(x)]+list(self.refs)))[-32768:]
                self.ids_path.parent.mkdir(parents=True,exist_ok=True)
                pending=self.ids_path.with_name('.pc-ids-'+secrets.token_hex(8)+'.tmp')
                with pending.open('x',encoding='ascii') as output:json.dump(known,output);output.flush();os.fsync(output.fileno())
                pending.chmod(0o644);os.replace(pending,self.ids_path)
        finally:
            try:temporary.unlink()
            except FileNotFoundError:pass
    def _row(self,pc):
        identity(pc)
        with self.lock:
            row=self.pcs.get(pc)
            if row is None:raise KeyError('The PC is no longer registered')
            return dict(row)
    def current(self,pc,row):
        with self.lock:return self.pcs.get(pc)==row
    def _open(self,row,path,*,method='GET',range_header=None,if_range=None):
        if not re.fullmatch(r'/v1/(?:info|libraries(?:/[0-9a-f]{32}/items)?|items/[0-9a-f]{32}(?:/(?:stream|file|art))?)(?:\?[a-z0-9_=&-]+)?',path):
            raise ValueError('Invalid PC endpoint')
        host=peer_address(row['peer']);host='['+host+']' if ':' in host else host
        request=Request(f'http://{host}:{PORT}'+path,method=method)
        request.add_unredirected_header('Authorization','Bearer '+row['token'])
        if range_header:request.add_header('Range',safe_range(range_header))
        if if_range:request.add_header('If-Range',safe_etag(if_range))
        try:return self.opener.open(request,timeout=5)
        except (OSError,ValueError):raise PCUnavailable() from None
    def _json(self,row,path):
        try:
            with self._open(row,path) as response:
                if response.status!=200 or response.headers.get_content_type()!='application/json':raise PCUnavailable()
                data=response.read(2*1024*1024+1)
            if len(data)>2*1024*1024:raise PCUnavailable()
            value=json.loads(data)
            if not isinstance(value,dict):raise PCUnavailable()
            return value
        except (OSError,ValueError,TypeError):raise PCUnavailable() from None
    def register(self,value,peer,owner):
        if not isinstance(value,dict) or set(value)!={'id','name','port','token'}:raise ValueError('Invalid PC registration')
        pc=identity(value['id']);name=text(value['name'],64)
        if not name or type(value['port']) is not int or value['port']!=PORT:raise ValueError('Invalid PC registration')
        if not isinstance(value['token'],str) or not TOKEN.fullmatch(value['token']):raise ValueError('Invalid PC credential')
        if not isinstance(owner,str) or not re.fullmatch('[0-9a-f]{64}',owner):raise PermissionError('Pair the PC first')
        peer=peer_address(peer)
        with self.lock:
            old=self.pcs.get(pc)
            if old and old['owner']!=owner:raise PermissionError('This PC belongs to a different pairing')
            if not old and len(self.pcs)>=32:raise ValueError('Too many registered PCs')
        row=dict(id=pc,name=name,peer=peer,token=value['token'],owner=owner,revision=secrets.token_hex(16),updated_at=self.clock())
        info=self._json(row,'/v1/info')
        if info.get('schema')!=1 or info.get('id')!=pc or info.get('protocol')!='opentivo-pc-library-v1':
            raise ValueError('The PC media server identity did not match')
        capabilities=info.get('capabilities')
        if not isinstance(capabilities,list) or len(capabilities)>4 or any(k not in KINDS for k in capabilities):raise ValueError('Invalid PC capabilities')
        row['capabilities']=sorted(set(capabilities))
        # Show the computer by its own name (Music & Photos and My Shows
        # Devices): prefer the name the PC server reports for itself.
        reported=text(info.get('name',''),64) if isinstance(info.get('name'),str) else ''
        if reported:row['name']=reported
        with self.lock:
            # A slow verification cannot overwrite a concurrent registration.
            if self.pcs.get(pc)!=old:raise ValueError('The PC registration changed; retry')
            self.pcs[pc]=row;self.save()
        return dict(id=pc,registered=True)
    def unregister(self,pc,owner):
        pc=identity(pc)
        with self.lock:
            row=self.pcs.get(pc)
            if row is None:return {'id':pc,'registered':False}
            if row['owner']!=owner:raise PermissionError('This PC belongs to a different pairing')
            del self.pcs[pc]
            self.refs=collections.OrderedDict((key,value) for key,value in self.refs.items() if value['pc']!=pc)
            self.save()
        return {'id':pc,'registered':False}
    def devices(self):
        with self.lock:return {'items':[dict(id=row['id'],name=row['name'],capabilities=list(row['capabilities'])) for row in self.pcs.values()]}
    def libraries(self,pc):
        row=self._row(pc);page=self._json(row,'/v1/libraries');items=page.get('items')
        if not isinstance(items,list) or len(items)>128:raise PCUnavailable()
        result=[];seen=set()
        for library in items:
            key=identity(library['id']);kind=library['kind']
            if key in seen or kind not in KINDS or kind not in row['capabilities']:raise PCUnavailable()
            seen.add(key)
            result.append(dict(id=key,name=text(library['name'],160),kind=kind,item_count=number(library.get('item_count',0)),
                               updated_at=text(library.get('updated_at',''),64),indexing=bool(library.get('indexing'))))
        if not self.current(pc,row):raise PCUnavailable()
        return {'items':result}
    @staticmethod
    def clean_item(item):
        if not isinstance(item,dict):raise PCUnavailable()
        key=identity(item['id']);library=identity(item['library_id']);kind=item['type']
        if kind not in TYPES:raise PCUnavailable()
        parent=item.get('parent_id') or ''
        if parent:identity(parent)
        result=dict(id=key,library_id=library,parent_id=parent,type=kind,title=text(item['title']),
                    size_bytes=number(item.get('size_bytes',0)),duration_seconds=number(item.get('duration_seconds',0),7*86400),
                    modified_at=text(item.get('modified_at',''),64),container=text(item.get('container',''),16))
        for field,limit in [('description',4000),('series_title',300),('album',300),('artist',300),('rating',64)]:
            if item.get(field):result[field]=text(item[field],limit)
        for field,maximum in [('year',2999),('season',10000),('episode',10000),('width',65536),('height',65536)]:
            if item.get(field) is not None:result[field]=number(item[field],maximum)
        if item.get('genres'):
            if not isinstance(item['genres'],list) or len(item['genres'])>32:raise PCUnavailable()
            result['genres']=[text(x,100) for x in item['genres']]
        result['has_art']=bool(item.get('art_url') or item.get('has_art'))
        return result
    def _remember(self,pc,items):
        with self.lock:
            changed=False
            for item in items:
                key=native_id(pc,item['id'])
                ref=dict(pc=pc,item=item['id'],library=item['library_id'])
                changed|=self.refs.get(key)!=ref
                self.refs[key]=ref;self.refs.move_to_end(key)
                item['native_id']=key
            while len(self.refs)>16384:self.refs.popitem(last=False);changed=True
            if changed:self.save()
    def items(self,pc,library,parent='',offset=0,limit=100):
        library=identity(library)
        if parent:identity(parent)
        offset=number(offset,1000000);limit=number(limit,200)
        if not limit:raise ValueError('Choose a page size')
        if library not in {r['id'] for r in self.libraries(pc)['items']}:raise KeyError('Library was removed')
        row=self._row(pc);query=urlencode(dict(parent_id=parent,offset=offset,limit=limit))
        page=self._json(row,f'/v1/libraries/{library}/items?'+query)
        raw=page.get('items')
        if not isinstance(raw,list) or len(raw)>limit:raise PCUnavailable()
        items=[self.clean_item(item) for item in raw]
        if any(item['library_id']!=library or item['parent_id']!=parent for item in items):raise PCUnavailable()
        if len({item['id'] for item in items})!=len(items):raise PCUnavailable()
        total=number(page.get('total',0),1000000)
        if total<offset+len(items):raise PCUnavailable()
        if not self.current(pc,row):raise PCUnavailable()
        self._remember(pc,items)
        return dict(items=items,total=total,pending=bool(page.get('pending')))
    def item(self,pc,item):
        row=self._row(pc);item=identity(item)
        value=self.clean_item(self._json(row,'/v1/items/'+item))
        if value['id']!=item or not self.current(pc,row):raise PCUnavailable()
        if value['library_id'] not in {r['id'] for r in self.libraries(pc)['items']}:raise KeyError('Library was removed')
        self._remember(pc,[value]);return value
    def resolve(self,key):
        key=identity(key)
        with self.lock:ref=dict(self.refs.get(key) or {})
        if not ref:raise KeyError('Browse the PC library first')
        value=self.item(ref['pc'],ref['item'])
        if value['library_id']!=ref['library'] or value['native_id']!=key:raise PermissionError('The PC item moved to a different library')
        return ref['pc'],value
    def transport(self,key,action='stream',range_header=None,head=False,if_range=None):
        if action not in ('stream','file','art'):raise ValueError('Invalid PC media action')
        pc,item=self.resolve(key);row=self._row(pc)
        if action!='art' and item['type'] not in PLAYABLE|{'Audio','Photo'}:raise PermissionError('Choose a playable file')
        if action=='art' and not item.get('has_art'):raise KeyError('Artwork unavailable')
        wanted=safe_range(range_header);validator=safe_etag(if_range)
        response=self._open(row,f'/v1/items/{item["id"]}/{action}',method='HEAD' if head else 'GET',range_header=wanted,if_range=validator)
        mime=response.headers.get_content_type()
        if response.status not in (200,206) or not (mime.startswith(('video/','audio/','image/')) or action!='art' and mime=='application/octet-stream'):
            response.close();raise PCUnavailable()
        if action=='art' and not mime.startswith('image/'):
            response.close();raise PCUnavailable()
        try:
            safe_etag(response.headers.get('ETag'))
            if response.status==206:
                match=re.fullmatch(r'bytes ([0-9]{1,15})-([0-9]{1,15})/([0-9]{1,15})',response.headers.get('Content-Range',''))
                if not match or not wanted or validator and validator.startswith('W/'):raise ValueError('Invalid media range')
                start,end,total=map(int,match.groups())
                if not 0<=start<=end<total or int(response.headers.get('Content-Length','-1'))!=end-start+1:raise ValueError('Invalid media range')
                a,b=wanted[6:].split('-')
                expected_start=int(a) if a else max(0,total-int(b))
                expected_end=min(int(b),total-1) if a and b else total-1
                if (start,end)!=(expected_start,expected_end):raise ValueError('Media range did not match request')
                if validator and response.headers.get('ETag')!=validator:raise ValueError('The media changed while resuming')
        except (ValueError,TypeError):response.close();raise PCUnavailable() from None
        if not self.current(pc,row):response.close();raise PCUnavailable()
        return response,lambda:self.current(pc,row)


class Bridge:
    """Unprivileged native adapter: only opaque IDs cross this loopback API."""
    def __init__(self,base='http://127.0.0.1:11440/native/pc-libraries',opener=None):
        self.base=base;self.opener=opener or build_opener(ProxyHandler({}),NoRedirect())
    def get(self,path=''):
        try:
            with self.opener.open(self.base+path,timeout=5) as response:
                body=response.read(2*1024*1024+1)
                if response.status!=200 or response.headers.get_content_type()!='application/json' or len(body)>2*1024*1024:raise PCUnavailable()
            return json.loads(body)
        except HTTPError as error:
            if error.code==404:raise KeyError('Browse the PC library first') from None
            raise PCUnavailable() from None
        except (OSError,ValueError):raise PCUnavailable() from None
    def devices(self):return self.get()['items']
    def libraries(self,pc):return self.get('/'+identity(pc)+'/libraries')['items']
    def items(self,pc,library,parent='',offset=0,limit=100):
        query=urlencode(dict(parent_id=parent,offset=offset,limit=limit))
        return self.get('/'+identity(pc)+'/libraries/'+identity(library)+'/items?'+query)
    def resolve(self,key):return self.get('/items/'+identity(key))
    @staticmethod
    def known(key,path=None):
        identity(key)
        if path is None:
            from setup_linux_translation import data_root
            path=data_root()/'pc-library-ids.json'
        try:
            path=Path(path)
            if path.stat().st_size>2*1024*1024:return False
            return key in json.loads(path.read_text())
        except (OSError,ValueError,TypeError):return False
    def media_url(self,key,action='stream',guest=False):
        if action not in ('stream','file','art'):raise ValueError('Invalid PC media action')
        local=urlsplit(self.base)
        base=('http://10.0.2.2:'+str(local.port or 80)+local.path) if guest else self.base
        return base+'/items/'+identity(key)+'/'+action


def native_item(pc,value):
    """Trusted fields for existing original recording/preview/player adapters."""
    result=dict(Id=value['native_id'],Name=value['title'],Type=value['type'],
                RunTimeTicks=value.get('duration_seconds',0)*10000000,Size=value.get('size_bytes',0),
                Container=value.get('container',''),DateCreated=value.get('modified_at',''),
                _server='pc:'+identity(pc),_pc_device=pc,_pc_item=value['id'],_pc_library=value['library_id'],_pc_has_art=bool(value.get('has_art')))
    for origin,target in [('description','Overview'),('year','ProductionYear'),('season','ParentIndexNumber'),
                          ('episode','IndexNumber'),('series_title','SeriesName'),('genres','Genres'),('rating','OfficialRating')]:
        if origin in value:result[target]=value[origin]
    return result
