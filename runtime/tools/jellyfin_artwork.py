"""Loopback artwork transport for the original firmware, without guest tokens."""
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import io
import json
import os
from html.parser import HTMLParser
from pathlib import Path
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from art_crop import crop_4x3,ranked_browse_crop,VERSION,PREVIOUS_VERSION,profile_version
from art_crop_ocr import enabled as text_crop_enabled
from host_performance import low_end
from urllib.error import HTTPError
from urllib.parse import urljoin,urlsplit
from urllib.request import Request, urlopen,build_opener,HTTPRedirectHandler
from app_identity import user_agent

DISCOVERY_PROFILE=':discovery-native-v2'


def _public_logo_url(base,value):
    """Provider branding is public; never carry account/query credentials."""
    candidate=urljoin(base,value);origin=urlsplit(base);target=urlsplit(candidate)
    if (target.scheme not in ('http','https') or target.username or target.password or
            target.query or target.fragment or (target.scheme,target.netloc.lower())!=
            (origin.scheme,origin.netloc.lower())):raise ValueError('Provider logo origin differs')
    return candidate


class _LogoLinks(HTMLParser):
    def __init__(self):
        super().__init__();self.icons=[];self.manifests=[]
    def handle_starttag(self,tag,attrs):
        if tag.lower()!='link':return
        row=dict(attrs);rel=set((row.get('rel') or '').lower().split());href=row.get('href')
        if not href:return
        if rel&{'icon','apple-touch-icon','apple-touch-icon-precomposed'}:self.icons.append(href)
        if 'manifest' in rel:self.manifests.append(href)


def _fetch_provider_logo(server):
    """Read the configured web client's real icon, bounded and unauthenticated."""
    server=_public_logo_url(server.rstrip('/')+'/',server.rstrip('/')+'/')
    class Redirect(HTTPRedirectHandler):
        def redirect_request(self,req,fp,code,msg,headers,newurl):
            _public_logo_url(server,newurl)
            return super().redirect_request(req,fp,code,msg,headers,newurl)
    opener=build_opener(Redirect());deadline=time.monotonic()+8
    def read(url,limit):
        url=_public_logo_url(server,url);remaining=deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('Provider branding read expired')
        # Deliberately do not use Jellyfin.client headers, token or cookies.
        with opener.open(Request(url,headers={'User-Agent':'MIPSdvr artwork'}),timeout=min(3,remaining)) as response:
            final=_public_logo_url(server,response.geturl())
            chunks=[];length=0;reader=getattr(response,'read1',response.read)
            while length<=limit:
                if time.monotonic()>=deadline:raise TimeoutError('Provider branding read expired')
                chunk=reader(min(65536,limit+1-length))
                if not chunk:break
                chunks.append(chunk);length+=len(chunk)
            data=b''.join(chunks)
            if len(data)>limit:raise ValueError('Provider branding exceeds bound')
            return data,final
    html,page=read(urljoin(server,'web/index.html'),262144)
    links=_LogoLinks();links.feed(html.decode('utf-8',errors='replace'))
    icons=[]
    for href in links.icons[:4]:
        try:icons.append(_public_logo_url(page,href))
        except ValueError:continue
    def image(url):
        from PIL import Image,ImageOps
        data,_=read(url,524288)
        with Image.open(io.BytesIO(data)) as opened:
            if opened.width<1 or opened.height<1 or max(opened.size)>4096:raise ValueError('Provider icon dimensions exceed bound')
            opened.load();small=ImageOps.contain(opened.convert('RGBA'),(32,32),Image.Resampling.LANCZOS)
        canvas=Image.new('RGBA',(32,32));canvas.paste(small,((32-small.width)//2,(32-small.height)//2))
        output=io.BytesIO();canvas.save(output,format='PNG',compress_level=1);return output.getvalue()
    for url in dict.fromkeys(icons):
        try:return image(url)
        except (OSError,ValueError):continue
    for href in links.manifests[:1]:
        try:
            manifest,location=read(_public_logo_url(page,href),32768)
            values=json.loads(manifest).get('icons') or []
            for row in values[:4]:
                try:return image(_public_logo_url(location,row['src']))
                except (OSError,ValueError,KeyError,TypeError):continue
        except (OSError,ValueError,TypeError,AttributeError):continue
    raise ValueError('Configured provider has no readable public icon')


class Artwork:
    def __init__(self, client, port=11405, source=None, local_logo_root=None):
        self.client = client
        if local_logo_root is None:
            from setup_linux_translation import data_root
            local_logo_root=data_root()/'jellyfin/logos'
        self.local_logo_root=Path(local_logo_root)
        self.source = source   # MultiSource: each item's own server
        self.allowed = set()
        self.media_allowed = set()
        self.remote = {}  # key -> provider image URL (Jellyfin remote search)
        self.items = {}
        self.image_locks = {}
        self.loading = set()
        self.failures = {}
        self.fetchers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='artwork')
        self.cache = OrderedDict()
        self.lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                provider=re.fullmatch(r'/provider-logo/([0-9a-f]{32})\.png',self.path)
                if provider:
                    with owner.lock:data=owner.__dict__.get('provider_logos',{}).get(provider[1],{}).get('data')
                    if not data:self.send_error(404);return
                    self.send_response(200);self.send_header('Content-Type','image/png')
                    self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','private, max-age=3600')
                    self.end_headers();self.wfile.write(data);return
                logo=re.fullmatch(r'/channel-logo/([1-9][0-9]{0,4})\.png',self.path)
                if logo:
                    path=owner.local_logo_root/(logo[1]+'.png')
                    try:
                        if path.is_symlink() or not path.is_file() or path.stat().st_size>262144:
                            raise FileNotFoundError
                        data=path.read_bytes()
                        if not data.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError('Invalid channel logo')
                    except (OSError,ValueError):
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.send_header('Content-Type','image/png')
                    self.send_header('Content-Length',str(len(data)))
                    self.send_header('Cache-Control','private, max-age=3600')
                    self.end_headers()
                    self.wfile.write(data)
                    return
                media = re.fullmatch(r'/(photo|music)/([0-9a-f]{32})\.(jpg|mp3)', self.path)
                if media:
                    owner.serve_media(self, media[1], media[2])
                    return
                match = re.fullmatch(r'/art/([0-9a-f]{32})\.jpg(?:\?ready=1)?', self.path)
                if not match or match[1] not in owner.allowed:
                    self.send_error(404)
                    return
                try:
                    data = owner.image(match[1])
                except (OSError, ValueError):
                    self.send_error(502)
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'image/jpeg')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'private, max-age=3600')
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]

    def channel_partner_png(self,major):
        """A recording's channel logo letterboxed to the 32x32 partner-logo size."""
        if type(major) is not int or not 1<=major<=65535:return None
        with self.lock:
            cache=self.__dict__.setdefault('channel_partner_logos',{})
            if major in cache:return cache[major]
        path=self.local_logo_root/(str(major)+'.png');data=None
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size>262144:raise FileNotFoundError
            from PIL import Image
            from channel_logos import fit_image
            with Image.open(path) as opened:
                if opened.format!='PNG' or max(opened.size)>4096:raise ValueError('Invalid channel logo')
                opened.load();small=fit_image(opened,(32,32))
            canvas=Image.new('RGBA',(32,32));canvas.paste(small,((32-small.width)//2,(32-small.height)//2))
            output=io.BytesIO();canvas.save(output,format='PNG',compress_level=1);data=output.getvalue()
        except (OSError,ValueError):data=None
        if data:
            with self.lock:self.channel_partner_logos[major]=data
        return data

    def channel_partner_logo(self,major):
        """partnerSourceLogo image for a DVR recording's channel, or None.

        Served through the existing /provider-logo/ route so a provider hot
        reload (which keeps the original HTTP handler) can publish it."""
        data=self.channel_partner_png(major)
        if not data:return None
        key=hashlib.sha256(('channel\0'+str(major)).encode()).hexdigest()[:32]
        with self.lock:
            state=self.__dict__.setdefault('provider_logos',{}).setdefault(
                key,dict(data=None,checked=0,loading=False,disk_checked=True))
            state['data']=data
        return dict(type='image',imageType='partnerSourceLogo',width=32,height=32,
                    imageUrl=f'http://10.0.2.2:{self.port}/provider-logo/{key}.png')

    def provider_logo(self,client,section):
        """Return cached original provider branding; queue network off UI threads."""
        server=getattr(client,'url',None)
        if not isinstance(server,str):return None
        try:_public_logo_url(server.rstrip('/')+'/',server.rstrip('/')+'/')
        except ValueError:return None
        key=hashlib.sha256((section+'\0'+server+'\0'+str(getattr(client,'user_id',''))).encode()).hexdigest()[:32]
        now=time.monotonic()
        with self.lock:
            state=self.__dict__.setdefault('provider_logos',{}).setdefault(key,dict(data=None,checked=-1e9,loading=False))
            if not state.get('disk_checked'):
                state['disk_checked']=True
                try:
                    cached=self.local_logo_root.parent/'provider-logos'/(key+'.png')
                    if cached.is_symlink() or cached.stat().st_size>65536:raise ValueError('Invalid cached provider icon')
                    payload=cached.read_bytes()
                    from PIL import Image
                    with Image.open(io.BytesIO(payload)) as icon:
                        if icon.format!='PNG' or icon.size!=(32,32):raise ValueError('Invalid cached provider icon')
                        icon.load()
                    state['data']=payload
                except (OSError,ValueError):pass
            refresh_after=86400 if state['data'] else 60
            if not state['loading'] and now-state['checked']>=refresh_after:
                state.update(loading=True,checked=now)
                def fetch():
                    try:
                        payload=_fetch_provider_logo(server)
                        folder=self.local_logo_root.parent/'provider-logos';folder.mkdir(mode=0o700,parents=True,exist_ok=True)
                        target=folder/(key+'.png');pending=folder/(key+'.'+str(os.getpid())+'.tmp')
                        with pending.open('wb') as output:os.chmod(pending,0o600);output.write(payload)
                        pending.replace(target)
                        with self.lock:state['data']=payload
                    except (OSError,ValueError):pass
                    finally:
                        with self.lock:state['loading']=False
                try:self.fetchers.submit(fetch)
                except RuntimeError:state['loading']=False
            present=bool(state['data'])
        if not present:return None
        return dict(type='image',imageType='partnerSourceLogo',width=32,height=32,
                    imageUrl=f'http://10.0.2.2:{self.port}/provider-logo/{key}.png')

    def register_media(self, kind, item_id):
        """Music & Photos: a Jellyfin photo (full screen JPEG) or audio track
        (MP3 stream) for the firmware, without exposing Jellyfin credentials."""
        key = item_id.replace('-', '').lower()
        if kind not in ('photo', 'music') or not re.fullmatch('[0-9a-f]{32}', key):
            raise ValueError('Invalid media item')
        self.media_allowed.add((kind, key))
        return f"http://10.0.2.2:{self.port}/{kind}/{key}.{'jpg' if kind == 'photo' else 'mp3'}"

    def client_for(self, key):
        try:
            return self.source.client_for(key) if self.source is not None else self.client
        except (OSError, ValueError):
            return self.client

    def serve_media(self, handler, kind, key):
        if (kind, key) not in self.media_allowed:
            handler.send_error(404)
            return
        if kind == 'photo':
            path = f'Items/{key}/Images/Primary?maxWidth=1280&maxHeight=720&format=Jpg&quality=90'
            content_type = 'image/jpeg'
        else:
            path = (f'Audio/{key}/universal?userId={self.client_for(key).user_id}&container=mp3'
                    '&audioCodec=mp3&transcodingContainer=mp3&transcodingProtocol=http&maxStreamingBitrate=320000')
            content_type = 'audio/mpeg'
        client = self.client_for(key)
        from media_server_http import request_url
        request = Request(request_url(client,path))
        request.add_header('User-Agent',user_agent())
        request.add_unredirected_header('Authorization', client.authorization)
        try:
            with urlopen(request, timeout=30) as response:
                handler.send_response(200)
                handler.send_header('Content-Type', content_type)
                length = response.headers.get('Content-Length')
                if length:
                    handler.send_header('Content-Length', length)
                handler.end_headers()
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    handler.wfile.write(chunk)
        except (OSError, HTTPError):
            try:
                handler.send_error(502)
            except OSError:
                pass

    def register(self, item, provider=False, *, focus_title=False, discovery=False):
        identity = item['Id'].replace('-', '').lower()
        if not re.fullmatch('[0-9a-f]{32}', identity):
            raise ValueError('Invalid artwork item ID')
        profile=DISCOVERY_PROFILE if discovery else ':browse-title43-v2' if focus_title else ''
        version=profile_version(item.get('SeriesName') or item.get('Name'))
        key = hashlib.md5((version+profile+(':verified-provider-v2:' if provider else ':')+identity).encode()).hexdigest()
        # Only items returned by the selected user's catalog are exposed.
        self.allowed.add(key)
        for legacy in (PREVIOUS_VERSION,'text43-v3','middle43-v1'):
            for prior_profile in ((profile,':discovery-native-v1') if discovery else (profile,)):
                old=hashlib.md5((legacy+prior_profile+(':verified-provider-v2:' if provider else ':')+identity).encode()).hexdigest()
                self.allowed.add(old);self.__dict__.setdefault('aliases',{})[old]=key
        if focus_title:
            # The native client retains authorized Mix artwork URLs across a
            # helper reload. Route its previous focused URL to this new crop,
            # only after the same current account item is registered again.
            for legacy in (VERSION,PREVIOUS_VERSION,'text43-v3','middle43-v1'):
                old=hashlib.md5((legacy+':browse-title43-v1'+(':verified-provider-v2:' if provider else ':')+identity).encode()).hexdigest()
                self.allowed.add(old)
                self.__dict__.setdefault('aliases',{})[old]=key
        if key not in self.items:
            self.items[key] = dict(item, Id=identity, _providerArt=provider, _focusTitle=bool(focus_title),_discoveryCard=bool(discovery))
        self.queue_image(key)
        return f'http://10.0.2.2:{self.port}/art/{key}.jpg'

    def current_key(self,key):
        """A retained native URL follows the current presentation preference."""
        if not re.fullmatch('[0-9a-f]{32}',key):return key
        key=self.__dict__.get('aliases',{}).get(key,key)
        item=self.items.get(key)
        if item:
            profile=DISCOVERY_PROFILE if item.get('_discoveryCard') else ':browse-title43-v2' if item.get('_focusTitle') else ''
            version=profile_version(item.get('SeriesName') or item.get('Name'))
            current=hashlib.md5((version+profile+(':verified-provider-v2:' if item.get('_providerArt') else ':')+item['Id']).encode()).hexdigest()
            if current!=key:self.items.setdefault(current,dict(item));self.allowed.add(current)
            return current
        remote=self.remote.get(key)
        if remote:
            url,crop,title=remote;discovery=key in self.__dict__.get('discovery_remote',set())
            current=hashlib.md5((profile_version(title)+(DISCOVERY_PROFILE+':' if discovery else '')+('crop43:' if crop else '')+url+(title or '')).encode()).hexdigest()
            if current!=key:
                self.remote.setdefault(current,remote);self.allowed.add(current)
                if discovery:self.discovery_remote.add(current)
            return current
        spec=self.__dict__.get('future_profiles',{}).get(key)
        if spec:
            identity,title=spec
            current=hashlib.md5((profile_version(title)+':native-provider:'+identity).encode()).hexdigest()
            pending=self.__dict__.get('metadata_futures',{}).get(key)
            if current!=key and pending is not None:
                self.metadata_futures.setdefault(current,pending);self.allowed.add(current)
                self.future_profiles[current]=spec
                while len(self.future_profiles)>512:self.future_profiles.pop(next(iter(self.future_profiles)))
            return current
        return key

    def register_url(self, url, crop=False, title=None, *, discovery=False):
        """Expose a metadata provider's image (Jellyfin RemoteImages).

        crop: frame a wide image at 4:3, protecting the detected title."""
        if not url.startswith('https://'):
            raise ValueError('Provider artwork must use HTTPS')
        key = hashlib.md5((profile_version(title)+(DISCOVERY_PROFILE+':' if discovery else '')+('crop43:' if crop else '') + url+(title or '')).encode()).hexdigest()
        self.allowed.add(key)
        if discovery:
            for version in (PREVIOUS_VERSION,VERSION):
                old=hashlib.md5((version+':discovery-native-v1:'+('crop43:' if crop else '')+url+(title or '')).encode()).hexdigest()
                self.allowed.add(old);self.__dict__.setdefault('aliases',{})[old]=key
        if key not in self.remote:
            self.remote[key] = (url, crop, title)
            # Fetch now, so the TiVo's 10 s image timeout is never spent
            # waiting on the provider the first time a tile is shown.
        if discovery:self.__dict__.setdefault('discovery_remote',set()).add(key)
        self.queue_image(key)
        return f'http://10.0.2.2:{self.port}/art/{key}.jpg'

    def discovery_layout(self,url):
        match=re.fullmatch(r'http://10\.0\.2\.2:\d+/art/([0-9a-f]{32})\.jpg',url)
        if not match:return None
        key=self.current_key(match[1])
        if key not in self.allowed or not (self.items.get(key,{}).get('_discoveryCard') or key in self.__dict__.get('discovery_remote',set())):return None
        with self.lock:data=self.cache.get(key)
        if not data:return None
        try:
            from PIL import Image
            with Image.open(io.BytesIO(data)) as picture:
                return dict(mode='P' if picture.width<picture.height else 'W',width=picture.width,height=picture.height)
        except (OSError,ValueError):return None

    def queue_image(self,key):
        with self.lock:
            failures=self.__dict__.setdefault('failures',{})
            if key in self.cache or key in self.loading or time.monotonic()-failures.get(key,-1000)<60:
                return
            self.loading.add(key)
        self.fetchers.submit(self._prefetch,key)

    def register_future(self, identity, future, title=None):
        """A native DVR cover can finish loading after its menu reply."""
        key=hashlib.md5((profile_version(title)+':native-provider:'+identity).encode()).hexdigest()
        self.allowed.add(key)
        for legacy in (PREVIOUS_VERSION,'text43-v3','middle43-v1'):
            old=hashlib.md5((legacy+':native-provider:'+identity).encode()).hexdigest()
            self.allowed.add(old);self.__dict__.setdefault('aliases',{})[old]=key
        specs=self.__dict__.setdefault('future_profiles',{})
        for old,(prior,_) in list(specs.items()):
            if prior==identity:self.__dict__.setdefault('aliases',{})[old]=key
        specs[key]=(identity,title)
        while len(specs)>512:specs.pop(next(iter(specs)))
        pending=self.__dict__.setdefault('metadata_futures',{})
        pending.pop(key,None);pending[key]=(future,title)
        while len(pending)>512:pending.pop(next(iter(pending)))
        self.queue_image(key)
        return f'http://10.0.2.2:{self.port}/art/{key}.jpg'

    def _prefetch(self, key):
        try:
            self.image(key)
        except Exception:
            # No exception text: provider URLs may carry private credentials.
            with self.lock:self.__dict__.setdefault('failures',{})[key]=time.monotonic()
        finally:
            with self.lock:self.loading.discard(key)

    def status(self, url):
        """Image completion, without making a second provider request."""
        match=re.fullmatch(r'http://10\.0\.2\.2:\d+/art/([0-9a-f]{32})\.jpg',url)
        if not match:return 'unavailable'
        key=match[1]
        key=self.current_key(key)
        if key in self.allowed and key not in self.cache:self.queue_image(key)
        with self.lock:
            data=self.cache.get(key)
            if data is None:return 'loading' if key in self.loading else 'unavailable'
            quality=self.__dict__.setdefault('image_quality',OrderedDict())
            known=quality.get(key)
            if known and known[0]==id(data):return 'ready' if known[1] else 'unavailable'
        # Some providers return a valid JPEG that is entirely black/blank.
        # Such an image is not a usable discovery thumbnail.
        try:
            from PIL import Image,ImageStat
            import io
            from artwork_pixels import rgb as decode_rgb
            sample=decode_rgb(data,size=(64,48)).convert('L').resize((32,24))
            low,high=sample.getextrema()
            valid=high-low>=8 and ImageStat.Stat(sample).stddev[0]>=1
        except (OSError,ValueError):valid=False
        with self.lock:
            quality[key]=(id(data),valid)
            while len(quality)>256:quality.popitem(last=False)
        return 'ready' if valid else 'unavailable'

    def image(self, key):
        key=self.current_key(key)
        with self.lock:
            lock=self.image_locks.setdefault(key,threading.Lock())
        with lock:
            path=None
            if self.items.get(key,{}).get('_pc_device'):return self._image(key)
            try:
                from jellyfin_library_cache import artwork_path,save_artwork
                item=self.items.get(key,{})
                client=self.client_for(item['Id']) if item else self.client
                path=artwork_path(client,key,item)
                if path.is_file() and path.stat().st_size<=2*1024*1024:
                    data=path.read_bytes()
                    with self.lock:
                        self.cache[key]=data
                        while len(self.cache)>256:self.cache.popitem(last=False)
                    return data
            except (OSError,ValueError,AttributeError):pass
            data=self._image(key)
            if path is not None:
                try:save_artwork(path,data)
                except OSError:pass
            return data

    def _image(self, key):
        with self.lock:
            cached = self.cache.get(key)
            if cached:
                self.cache.move_to_end(key)
                return cached
        item=self.items.get(key,{})
        focus_title=bool(item.get('_focusTitle'))
        discovery=bool(item.get('_discoveryCard') or key in self.__dict__.get('discovery_remote',set()))
        if discovery:from discovery_cards import image as discovery_image
        if item.get('_pc_device'):
            from desktop_libraries import Bridge
            if item.get('_pc_has_art'):
                with urlopen(Bridge().media_url(item['Id'],'art'),timeout=8) as response:
                    data=response.read(4*1024*1024+1)
                    if not response.headers.get_content_type().startswith('image/') or len(data)>4*1024*1024:raise ValueError('PC artwork is unavailable')
            else:
                from media_thumbnail import thumbnail
                data=thumbnail({'source':Bridge().media_url(item['Id'],'file')})
            data=(discovery_image(data,item.get('SeriesName') or item.get('Name')) if discovery else
                  crop_4x3(data,item.get('SeriesName') or item.get('Name'),focus_title=focus_title))
            with self.lock:
                self.cache[key]=data
                while len(self.cache)>256:self.cache.popitem(last=False)
            return data
        if item.get('_local_download'):
            from jellyfin_downloads import Downloads
            downloads=Downloads();media=downloads.file(item['Id'])
            if not media:raise ValueError('Local download is unavailable')
            cover=downloads.folder(item['Id'])/'cover.jpg'
            if cover.is_file():
                data=cover.read_bytes()
            else:
                data=self.recording_frame(item)
            data=(discovery_image(data,item.get('SeriesName') or item.get('Name')) if discovery else
                  crop_4x3(data,item.get('SeriesName') or item.get('Name'),focus_title=focus_title))
            with self.lock:self.cache[key]=data
            return data
        if item.get('_providerArt') and self.source is not None:
            # Slow metadata/provider work must never block a menu reply.
            lookup=getattr(self.source,'provider_image',None)
            if focus_title:lookup=getattr(self.source,'provider_image_for_browse',lookup)
            enrich=getattr(self.source,'enrich_metadata',None)
            if enrich:item=enrich(item,wait=8)
            verified=item.get('_verified_art_item') or {}
            title=item.get('SeriesName') or item.get('Name')
            from jellyfin_metadata import identifiers
            own=item.get('Id') if not item.get('_opentivo_dvr') or identifiers(item) else None
            for identity in dict.fromkeys(filter(None,(verified.get('Id'),own))):
                try:
                    candidates=getattr(self.source,'provider_image_candidates_for_browse',None) if focus_title else None
                    sources=candidates(identity,True) if candidates else [lookup(identity,True) if lookup else None]
                    best=None;deadline=time.monotonic()+8
                    for source in sources[:3]:
                        if not source or time.monotonic()>=deadline:continue
                        try:
                            url=source.split(':',1)[1]
                            request=Request(url,headers={'User-Agent':'MIPSdvr artwork'})
                            with urlopen(request,timeout=min(6,max(.1,deadline-time.monotonic()))) as response:
                                candidate=response.read(2*1024*1024+1)
                                if not response.headers.get_content_type().startswith('image/') or len(candidate)>2*1024*1024:continue
                            if discovery:
                                candidate=discovery_image(candidate,title);rank=(False,-1.0,0.0)
                            elif focus_title and candidates:
                                candidate,rank=ranked_browse_crop(candidate,title)
                            else:
                                candidate=crop_4x3(candidate,title,focus_title=focus_title);rank=(False,-1.0,0.0)
                            if best is None or rank>best[0]:best=(rank,candidate)
                            # Without title detection there is nothing to compare.
                            if low_end() or not text_crop_enabled() or rank[0] and rank[1]>=-.12:break
                        except (OSError,ValueError):continue
                    if best is None:continue
                    data=best[1]
                    with self.lock:
                        self.cache[key]=data
                        while len(self.cache)>256:self.cache.popitem(last=False)
                    return data
                except (OSError,ValueError):continue
        crop = False;title=None
        pending=self.__dict__.get('metadata_futures',{}).get(key)
        if pending is not None:
            future,title=pending
            try:
                metadata=future.result(timeout=8)
                url=(metadata or {}).get('ImageUrl') or ''
                if not url.startswith('https://'):raise ValueError('No matched provider image')
            except Exception:raise ValueError('Provider artwork is unavailable') from None
            request=Request(url,headers={'User-Agent':'MIPSdvr artwork'})
            crop=True
        elif key in self.remote:
            url, crop, title = self.remote[key]
            request = Request(url, headers={'User-Agent': 'MIPSdvr artwork'})
        else:
          verified=item.get('_verified_art_item') or {}
          identity=verified.get('Id') if (verified.get('ImageTags') or {}).get('Primary') else self.items.get(key,{}).get('Id',key)
          client = self.client_for(identity)
          from media_server_http import request_url
          request = Request(request_url(client,f'Items/{identity}/Images/Primary',maxWidth=960,maxHeight=720,format='Jpg',quality=90))
          request.add_header('User-Agent',user_agent())
          request.add_unredirected_header('Authorization', client.authorization)
        try:
            with urlopen(request, timeout=10) as response:
                data = response.read(2 * 1024 * 1024 + 1)
                if not response.headers.get_content_type().startswith('image/') or len(data) > 2 * 1024 * 1024:
                    raise ValueError('Invalid artwork response')
        except HTTPError as exc:
            if key not in self.items:raise ValueError(f'Artwork HTTP {exc.code}') from None
            data = self.recording_frame(self.items[key])
        if key in self.items:crop=True
        if key in self.items:title=self.items[key].get('SeriesName') or self.items[key].get('Name')
        if discovery:data=discovery_image(data,title)
        elif crop or key in self.remote:
            data = crop_4x3(data,title,focus_title=focus_title)
        with self.lock:
            self.cache[key] = data
            while len(self.cache) > 256:
                self.cache.popitem(last=False)
        return data

    def recording_frame(self,item):
        """A real frame from a permitted DVR item when no cover exists."""
        from media_thumbnail import thumbnail
        if item.get('_local_download'):
            from jellyfin_downloads import Downloads
            local=Downloads().file(item['Id'])
            if not local:raise ValueError('Local download is unavailable')
            return crop_4x3(thumbnail({'source': str(local)}),
                            item.get('SeriesName') or item.get('Name'))
        client=self.client_for(item['Id'])
        # Recheck the selected user's item endpoint before opening its media.
        details=client.get(f'Users/{client.user_id}/Items/{item["Id"]}')
        if details.get('Type') not in ('Movie','Episode','Video','Recording'):
            raise ValueError('No permitted recording image')
        from media_server_http import request_url
        return thumbnail({'source': request_url(client,f'Videos/{item["Id"]}/stream',static='true'),
                          'authorization': client.authorization})


# Retain the transport across catalog-module hot reloads.
_shared = globals().get('_shared')


def shared_artwork(source):
    global _shared
    if not hasattr(source, 'client'):
        return None
    if _shared is None:
        _shared = Artwork(source.client, source=source)
    else:
        # A provider hot reload must retain the listening socket while picking
        # up thumbnail validation fixes in this module.
        if type(_shared) is not Artwork:_shared.__class__=Artwork
        # The HTTP image service survives catalog reloads. Keep routing with
        # the current provider set when a server is added or restored.
        with _shared.lock:
            _shared.client = source.client
            _shared.source = source
    return _shared
