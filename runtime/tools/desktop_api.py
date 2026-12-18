"""Paired LAN companion service; reviewed APK jobs need explicit confirmation."""
import collections,concurrent.futures,hashlib,ipaddress,json,os,re,secrets,select,socket,subprocess,threading,time,uuid
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from desktop_updates import private,atomic,stage
from desktop_media import Media

PORT=11440
STATE=Path('/var/lib/opentivo-desktop')
DATA=Path('/var/lib/opente3')

def lan(address):
    try:
        value=ipaddress.ip_address(address)
        return not value.is_unspecified and not value.is_multicast and (value.is_private or value.is_link_local or value.is_loopback)
    except ValueError:return False

class Pairing:
    def __init__(self,root=STATE,clock=time.time,digits=6):
        self.root=private(root);self.clock=clock;self.lock=threading.RLock()
        if digits not in (4,6):raise ValueError('Unsupported pairing code length')
        self.digits=digits
        self.requests={};self.attempts=collections.defaultdict(list);self.until=0;self.code='';self.failures=0;self.paired=False
        self.path=self.root/'clients.json'
        try:
            value=json.loads(self.path.read_text())
            self.clients=value if isinstance(value,dict) else {}
        except (OSError,ValueError):self.clients={}
    def request(self,name,peer):
        now=self.clock();name=' '.join(str(name or '').split())[:64] or 'OpenTiVo Desktop'
        with self.lock:
            self.attempts={p:[t for t in values if now-t<60] for p,values in self.attempts.items() if any(now-t<60 for t in values)}
            if peer not in self.attempts and len(self.attempts)>=64:raise PermissionError('Pairing is busy')
            self.attempts.setdefault(peer,[])
            self.attempts[peer]=[t for t in self.attempts[peer] if now-t<60]
            if len(self.attempts[peer])>=5:raise PermissionError('Too many pairing requests')
            self.attempts[peer].append(now)
            self.requests={key:value for key,value in self.requests.items() if value['expires']>now}
            if len(self.requests)>=16:raise PermissionError('Pairing is busy')
            identity=secrets.token_hex(16)
            self.requests[identity]={'name':name,'peer':peer,'expires':now+300}
            return dict(request_id=identity,expires_in=300)
    def arm(self):
        with self.lock:
            self.code=str(secrets.randbelow(10**self.digits)).zfill(self.digits);self.until=self.clock()+300;self.failures=0;self.paired=False
            return self.status()
    def status(self):
        with self.lock:
            remaining=max(0,int(self.until-self.clock()))
            latest=next(reversed(self.requests.values()),{}) if self.requests else {}
            return dict(code=self.code if remaining else '',expires_in=remaining,
                        client_name=latest.get('name','OpenTiVo Desktop'),paired=self.paired)
    def cancel(self):
        with self.lock:self.code='';self.until=0;self.requests.clear();self.paired=False
    def finish(self,identity,code,peer):
        with self.lock:
            row=self.requests.get(str(identity));now=self.clock()
            if (not row or row['expires']<=now or row['peer']!=peer or self.until<=now or
                not self.code or not secrets.compare_digest(self.code,str(code))):
                self.failures+=1
                if self.failures>=5:self.cancel()
                raise PermissionError('Pairing code was not accepted')
            token=secrets.token_urlsafe(32);digest=hashlib.sha256(token.encode()).hexdigest()
            self.clients[digest]={'name':row['name'],'created':now}
            atomic(self.path,self.clients);self.cancel();self.paired=True
            return token
    def authorized(self,header):
        if not header.startswith('Bearer ') or len(header)>128:return False
        digest=hashlib.sha256(header[7:].encode()).hexdigest()
        with self.lock:return digest in self.clients

class Service:
    def __init__(self,state=STATE,data=DATA,media=None,version=None,firmware=None,pc_libraries=None,activity=None,display=None):
        self.data=Path(data);self.pairing=Pairing(state);self.media=media or Media(metadata_path=Path(state)/'metadata-search-items.json')
        self.version_fn=version;self.firmware_fn=firmware
        from desktop_activity import NativeActivity
        self.activity=activity if activity is not None else NativeActivity(self.data,media=self.media)
        from desktop_libraries import Registry
        self.pc_libraries=pc_libraries if pc_libraries is not None else Registry(Path(state)/'pc-libraries.json',ids_path=self.data/'pc-library-ids.json')
        from desktop_display import Display
        self.display=display if display is not None else Display(self.data)
        from desktop_torrents import Torrents
        self.torrents=Torrents(self.media)
        self.upload=threading.Lock();self.streams=threading.BoundedSemaphore(2)
        self.pool=concurrent.futures.ThreadPoolExecutor(max_workers=4,thread_name_prefix='Desktop inventory')
        self.cache={};self.lock=threading.Lock();self.session=secrets.token_hex(8)
        try:machine=Path('/etc/machine-id').read_text().strip()
        except OSError:machine=str(Path(state).resolve())
        self.identity=uuid.uuid5(uuid.NAMESPACE_DNS,'opentivo:'+machine).hex
        from opentivo_web import Portal
        self.web=Portal(Pairing(Path(state)/'web',digits=4),self.info)
        from discord_metadata import PublicPresence
        self.presence=PublicPresence(self.media,self.data)
        from multiroom import Rooms
        self.rooms=Rooms(state,self.data,self.pc_libraries,self.identity,self.info)
        from desktop_recording_art import RecordingArt
        self.recording_art=RecordingArt(self)
        self._android_jobs=None
        from desktop_myshows import MyShows
        self.myshows=MyShows(self)
    def android_jobs(self):
        with self.lock:
            if self._android_jobs is None:
                from android_install_jobs import Jobs
                self._android_jobs=Jobs(self.data,self.identity)
            return self._android_jobs
    def version(self):
        if self.version_fn:return self.version_fn()
        from usb_updates import installed
        return installed()
    def firmware(self):
        if self.firmware_fn:return self.firmware_fn()
        return json.loads((self.data/'firmware-manifest.json').read_text())['tivoapp_sha256']
    def ui_theme(self):
        from appearance import resolve
        try:theme=resolve().get('theme')
        except Exception:return 'blue'
        return theme if theme in ('blue','wine_red') else 'blue'
    def recording_status(self):
        """Explicit native states; never infer completion from disappearance."""
        from multiroom import clean
        unavailable={'available':False,'items':[]}
        try:
            activity=self.activity.status()
            if activity.get('recording_available') is not True:return unavailable
            native=self.rooms.recordings
            path=self.data/native.DATABASE
            if not path.is_file() or path.stat().st_size>256*1024*1024:return unavailable
            # database() reads only a private SQLite/WAL copy and never scans
            # recording files or asks MFS to locate them.
            saved=native.database()
            if not isinstance(saved,list) or len(saved)>1000:return unavailable
            metadata={};path=self.data/native.DETAILS
            try:
                if path.stat().st_size<=16*1024*1024:
                    metadata=json.loads(path.read_text(encoding='utf-8'))
                    if not isinstance(metadata,dict):metadata={}
            except (OSError,ValueError):pass
            rows={};private={}
            for row in saved:
                if len(row)!=6 or type(row[0]) is not int or not 0<row[0]<=2147483647:return unavailable
                identity='tivo:rc.'+str(row[0]);detail=metadata.get(str(row[5])) or {}
                title=clean(detail.get('title'),300) if isinstance(detail,dict) else ''
                rows[identity]={'id':identity,'title':title,'state':'saved'}
                private[identity]={'state':'saved','detail':detail if isinstance(detail,dict) else {}}
            active=activity.get('recordings')
            if not isinstance(active,list) or len(active)>8:return unavailable
            for row in active:
                identity=row.get('id') if isinstance(row,dict) else None
                if (not isinstance(identity,str) or not re.fullmatch(r'tivo:rc\.[1-9][0-9]{0,9}',identity)
                        or int(identity.split('.')[-1])>2147483647):return unavailable
                if row.get('active') is True:
                    rows[identity]={'id':identity,'title':clean(row.get('title'),300),'state':'recording'}
                    private[identity]={'state':'recording','title':clean(row.get('title'),300),
                        'channel_number':row.get('channel_number'),'start_time':row.get('start_time')}
            value={'available':True,'items':list(rows.values())}
            artwork=getattr(self,'recording_art',None)
            if artwork is not None:
                try:return artwork.decorate(value,private)
                except Exception:
                    # Optional image failures cannot invalidate native states
                    # or leave a partially decorated/stale image route behind.
                    for row in value['items']:
                        row.pop('art_url',None);row.pop('screenshot_url',None)
            return value
        except Exception:return unavailable
    def info(self):
        from app_identity import dvr_name
        return dict(schema=1,id=self.identity,name=dvr_name(),version=self.version()['version'],
            api_port=PORT,pairing_required=True,platform='OpenTiVo',
            capabilities=['recordings','native_myshows','guide','catalog','remote','remote_display','messages','updates','apps','device_actions','pc_libraries','now_playing','activity','rooms','torrents','local_channels_tvlist','android_tv','android_apk_import','android_apk_install_jobs','app_management','opentivo_web'])
    def query(self,key,action,empty):
        category=key[0]
        if category!='myshows' and hasattr(self.media,'generation'):key=(self.media.generation(),key)
        with self.lock:
            now=time.monotonic();entry=self.cache.get(key)
            if entry and entry['future'].done() and 'finished' not in entry:
                try:entry['value']=entry['future'].result()
                except Exception:entry['value']={**empty,'pending':False,'error':'Original TiVo My Shows is currently unavailable. Try Refresh.' if category=='myshows' else 'This provider is currently unavailable.'}
                entry['finished']=now
            ttl=1 if entry and (entry.get('value') or {}).get('pending') else 20
            if not entry or entry['future'].done() and now-entry['finished']>ttl:
                if sum(not e['future'].done() for e in self.cache.values())<4:
                    value=entry.get('value') if entry else None
                    entry={'future':self.pool.submit(action),'started':now,'value':value,'category':category};self.cache[key]=entry
            if len(self.cache)>64:
                for old in list(self.cache):
                    if old!=key and self.cache[old]['future'].done():self.cache.pop(old)
                    if len(self.cache)<=32:break
            if entry and entry.get('value') is not None:
                return {**entry['value'],'pending':bool(entry['value'].get('pending') or not entry['future'].done())}
            return {**empty,'pending':True}
    def busy(self):
        from usb_update_state import active
        try:
            from local_channels import status
            installing=bool(status().get('busy'))
        except (OSError,ValueError):installing=False
        return active() or installing
    def handler(self):
        service=self
        class Handler(BaseHTTPRequestHandler):
            server_version='MIPSdvr';sys_version='';protocol_version='HTTP/1.0'
            def setup(self):super().setup();self.request.settimeout(30);self.response_started=False
            def end_headers(self):
                from opentivo_web import security_headers
                security_headers(self)
                super().end_headers();self.response_started=True
            def log_message(self,*args):pass
            def reply(self,status,value,head=False):
                if self.response_started:return
                body=json.dumps(value,ensure_ascii=False).encode()
                self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8')
                self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(body)))
                self.end_headers()
                if not head:self.wfile.write(body)
            def body(self):
                if self.headers.get_content_type()!='application/json':raise ValueError('Expected JSON')
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=8192:raise ValueError('Invalid request size')
                result=json.loads(self.rfile.read(size))
                if not isinstance(result,dict):raise ValueError('Expected an object')
                return result
            def local(self):
                # A hostile DNS name resolving to loopback must not let a
                # browser impersonate the native physical-device pairing UI.
                host=self.headers.get('Host','').partition(':')[0].lower()
                return (ipaddress.ip_address(self.client_address[0]).is_loopback and
                        host in ('127.0.0.1','localhost') and not self.headers.get('Origin'))
            def access(self):
                if not lan(self.client_address[0]):return False
                if service.pairing.authorized(self.headers.get('Authorization','')):return True
                return bool(service.web.authorization(self))
            def authorization(self):
                return self.headers.get('Authorization') or ('Bearer '+service.web.authorization(self))
            def pc_native_local(self):
                host=self.headers.get('Host','').partition(':')[0].lower()
                return (ipaddress.ip_address(self.client_address[0]).is_loopback and
                        host in ('127.0.0.1','localhost','10.0.2.2') and not self.headers.get('Origin'))
            def pc_owner(self):
                # Only called after ordinary pairing authorization. Never
                # expose the bearer or this storage ownership key in a DTO.
                return hashlib.sha256(self.authorization()[7:].encode()).hexdigest()
            def do_HEAD(self):self.get(True)
            def do_GET(self):self.get(False)
            def get(self,head=False):
                if not lan(self.client_address[0]):return self.reply(403,{'error':'Local network access only'},head)
                parsed=urlsplit(self.path);path=parsed.path;query=parse_qs(parsed.query)
                try:
                    if service.web.get(self,path,head):return
                    if path=='/v1/web-pair/code':
                        if not self.local():return self.reply(403,{'error':'Open Web pairing on your DVR'},head)
                        return self.reply(200,service.web.status(),head)
                    if path=='/native/rooms':
                        if not self.local():return self.reply(403,{'error':'Local runtime action only'},head)
                        return self.reply(200,service.rooms.status(),head)
                    if path.startswith('/native/pc-libraries'):
                        if not self.pc_native_local():return self.reply(403,{'error':'Local runtime action only'},head)
                        return self.pc_native(path,query,head)
                    if path=='/TiVoConnect' or path.startswith('/TiVoConnect/'):
                        # Original My Shows > Devices (classic remote list) for
                        # registered PCs; only the TiVo's own private network.
                        if not self.pc_native_local():return self.reply(403,{'error':'Local runtime action only'},head)
                        return self.tivoconnect(path,query,head)
                    if path=='/v1/info':return self.reply(200,service.info(),head)
                    if path=='/v1/pair/code':
                        if not self.local():return self.reply(403,{'error':'Open pairing on your OpenTiVo'},head)
                        return self.reply(200,service.pairing.status(),head)
                    if not self.access():return self.reply(401,{'error':'Pair this desktop with your OpenTiVo'},head)
                    if path=='/v1/status':
                        # The companion uses this small, non-sensitive snapshot
                        # to warn before a laptop battery can shut the DVR down.
                        from battery_info import snapshot as battery_snapshot
                        return self.reply(200,{'ui_theme':service.ui_theme(),
                            'recordings':service.recording_status(),
                            'battery':battery_snapshot()},head)
                    if path.startswith('/v1/notification-recordings/'):
                        match=re.fullmatch(r'/v1/notification-recordings/(tivo:rc\.[1-9][0-9]{0,9})/(art|frame)',path)
                        if not match:raise KeyError('Unknown recording image')
                        body,kind=service.recording_art.image(*match.groups(),authorization=self.authorization(),port=self.server.server_port)
                        self.send_response(200);self.send_header('Content-Type',kind)
                        self.send_header('Cache-Control','private, no-store');self.send_header('Content-Length',str(len(body)));self.end_headers()
                        if not head:self.wfile.write(body)
                        return
                    if path=='/v1/local-channels/tvlist':
                        from local_channels import export_tvlist
                        from local_channels_tvlist import dumps,FILENAME
                        body=dumps(export_tvlist())
                        self.send_response(200);self.send_header('Content-Type','application/json; charset=utf-8')
                        self.send_header('Content-Disposition','attachment; filename="'+FILENAME+'"')
                        self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(body)))
                        self.end_headers()
                        if not head:self.wfile.write(body)
                        return
                    if path=='/v1/local-channels/tvlist/status':
                        from local_channels import tvlist_status
                        return self.reply(200,tvlist_status(query.get('id',[''])[0]),head)
                    number=lambda name,default,maximum:max(0,min(maximum,int(query.get(name,[str(default)])[0])))
                    if path.startswith('/v1/torrents/'):
                        action=path.removeprefix('/v1/torrents/');key=query.get('key',[''])[0];text=query.get('q',[''])[0]
                        if action=='art':
                            body,kind=service.torrents.art(key)
                            self.send_response(200);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(body)));self.end_headers()
                            if not head:self.wfile.write(body)
                            return
                        if action in ('status','progress','indexers'):
                            return self.reply(200,service.torrents.get(action),head)
                        if action not in ('search','releases','finished','files'):raise ValueError('Unknown torrent action')
                        empty={'items':[]} if action!='releases' else {'versions':[]}
                        value=service.query(('torrents',action,key,text),lambda:service.torrents.get(action,query=text,key=key),empty)
                        return self.reply(200,value,head)
                    if path=='/v1/display/stream':return service.display.serve(self,head)
                    elif path=='/v1/pc-libraries':value=service.pc_libraries.devices()
                    elif path=='/v1/activity':
                        value=service.activity.status()
                        try:
                            key=service.presence.key(value)
                            if key:
                                art=service.query(('presence-art',key),lambda:service.presence.resolve(key),{})
                                value=dict(value,watching=dict(value['watching'],**{k:v for k,v in art.items() if k in ('channel_identifier','channel_logo_url','channel_logo_text','programme_art_url','channel')}))
                        except (OSError,ValueError,AttributeError):pass
                    elif path=='/v1/now-playing':
                        # Not cached: this follows channel and playback changes on the TiVo.
                        value=service.media.now_playing(data=service.data,activity=service.activity.status())
                    elif path=='/v1/recordings':
                        offset=number('offset',0,100000);limit=max(1,number('limit',100,200))
                        value=service.query((path,offset,limit),lambda:service.media.recordings(offset,limit),{'items':[],'total':0})
                    elif path=='/v1/myshows':
                        offset=number('offset',0,4096);limit=max(1,number('limit',50,100));parent=query.get('parent',[None])[0]
                        if parent is not None and not re.fullmatch('[0-9a-f]{32}',parent):raise ValueError('Invalid My Shows folder')
                        value=service.query(('myshows',parent,offset,limit),lambda:service.myshows.page(offset,limit,parent),{'items':[],'total':0})
                    elif re.fullmatch(r'/v1/myshows/[0-9a-f]{32}/(file|actions|art)',path):
                        identity,action=path.split('/')[3:5]
                        if action=='actions':return self.reply(200,service.myshows.actions(identity),head)
                        if action=='art':
                            body,kind=service.myshows.art(identity)
                            self.send_response(200);self.send_header('Content-Type',kind);self.send_header('Cache-Control','private, no-store')
                            self.send_header('Content-Length',str(len(body)));self.end_headers()
                            if not head:self.wfile.write(body)
                            return
                        return self.file(identity,head,native=True)
                    elif path=='/v1/catalog':
                        offset=number('offset',0,100000);limit=max(1,number('limit',50,200));kind=query.get('kind',['Movie'])[0]
                        text=query.get('query',[''])[0][:200]
                        series=query.get('series_id',[None])[0]
                        if series and not re.fullmatch('[0-9a-f]{32}',series):raise ValueError('Invalid series')
                        if kind not in ('Movie','Series'):raise ValueError('Unsupported catalogue type')
                        value=service.query((path,kind,text,series,offset,limit),lambda:service.media.catalog(offset,limit,kind,text,series),{'items':[],'total':0})
                    elif path=='/v1/guide':
                        from desktop_media import when,iso
                        from datetime import datetime,timedelta,timezone
                        start=when(query.get('start',[None])[0],datetime.now(timezone.utc))
                        start=start.replace(minute=(start.minute//30)*30,second=0,microsecond=0)
                        end=when(query.get('end',[None])[0],start+timedelta(hours=3))
                        end=end.replace(minute=(end.minute//30)*30,second=0,microsecond=0)
                        if not timedelta(0)<end-start<=timedelta(hours=8):raise ValueError('Invalid guide window')
                        value=service.query((path,iso(start),iso(end)),lambda:service.media.guide(iso(start),iso(end)),{'channels':[]})
                    elif path=='/v1/messages':
                        from usb_update_state import read
                        state=read();rows=[]
                        if state.get('message'):rows.append(dict(id='update',title='OpenTiVo update',body=state['message'],created_at=''))
                        value={'items':rows}
                    elif path=='/v1/apps':
                        from desktop_apps import inventory
                        value=inventory(service.data)
                    elif path=='/v1/apps/details':
                        from desktop_apps import details
                        value=details(service.data,query.get('id',[''])[0])
                    elif re.fullmatch(r'/v1/apps/apks/[0-9a-f]{32}/review',path):
                        from desktop_apps import apk_review
                        value=apk_review(service.data,path.split('/')[4],service.identity)
                    elif re.fullmatch(r'/v1/apps/apks/[0-9a-f]{32}/icon',path):
                        from desktop_apps import apk_icon
                        try:body=apk_icon(service.data,path.split('/')[4])
                        except ValueError:return self.reply(404,{'error':'No supported APK icon'},head)
                        self.send_response(200);self.send_header('Content-Type','image/png')
                        self.send_header('Cache-Control','private, no-store');self.send_header('Content-Length',str(len(body)));self.end_headers()
                        if not head:self.wfile.write(body)
                        return
                    elif path=='/v1/android/apks':
                        from android_upload import pending
                        value=pending(service.data)
                    elif path=='/v1/android/support':
                        from android_install_jobs import support
                        value=support(service.data)
                    elif re.fullmatch(r'/v1/android/apks/[0-9a-f]{32}/review',path):
                        from android_install_jobs import review
                        value=review(service.data,path.split('/')[4],service.identity)
                    elif re.fullmatch(r'/v1/android/install-jobs/[0-9a-f]{32}',path):
                        value=service.android_jobs().get(path.rsplit('/',1)[1])
                    elif path=='/v1/android/install-jobs':
                        value=service.android_jobs().recent()
                    elif re.fullmatch(r'/v1/apps/android/[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+/icon',path):
                        from android_upload import icon
                        body=icon(service.data,path.split('/')[4])
                        self.send_response(200);self.send_header('Content-Type','image/png')
                        self.send_header('Cache-Control','private, no-store');self.send_header('Content-Length',str(len(body)));self.end_headers()
                        if not head:self.wfile.write(body)
                        return
                    elif path=='/v1/apps/youtube/icon':
                        from youtube_package import INSTALL
                        body=(INSTALL/'youtube.png').read_bytes()
                        self.send_response(200);self.send_header('Content-Type','image/png');self.send_header('Content-Length',str(len(body)));self.end_headers()
                        if not head:self.wfile.write(body)
                        return
                    else:
                        match=re.fullmatch(r'/v1/media/([0-9a-f]{32})/(art|stream|file|actions|variants)',path)
                        if not match:return self.reply(404,{'error':'Unknown device action'},head)
                        identity,action=match.groups()
                        if action=='actions':
                            value=service.query(('actions',identity),lambda:service.media.device_action(identity),{})
                            return self.reply(200,value,head)
                        if action=='variants':
                            value=service.query(('variants',identity),lambda:service.media.variants(identity),{'items':[]})
                            return self.reply(200,value,head)
                        if action=='art':
                            body,kind=service.media.art(identity)
                            self.send_response(200);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(body)));self.end_headers()
                            if not head:self.wfile.write(body)
                            return
                        if action=='file':return self.file(identity,head)
                        return self.stream(identity,head)
                    return self.reply(200,value,head)
                except PermissionError:return self.reply(403,{'error':'This action is not allowed for the account'},head)
                except (ValueError,KeyError):return self.reply(404,{'error':'Refresh the device list and try again'},head)
                except (BrokenPipeError,ConnectionError,TimeoutError):return
                except Exception:return self.reply(503,{'error':'The device could not complete that request'},head)
            def do_POST(self):
                if not lan(self.client_address[0]):return self.reply(403,{'error':'Local network access only'})
                path=urlsplit(self.path).path
                try:
                    if self.headers.get('Origin') and not service.web.same_origin(self):
                        return self.reply(403,{'error':'Cross-origin device actions are not allowed'})
                    if service.web.post(self,path):return
                    if path in ('/v1/web-pair/code','/v1/web-pair/cancel'):
                        if not self.local():return self.reply(403,{'error':'Open Web pairing on your DVR'})
                        self.body()
                        if path.endswith('/cancel'):service.web.pairing.cancel();return self.reply(200,{'ok':True})
                        service.web.pairing.arm();return self.reply(200,service.web.status())
                    if path=='/v1/rooms/ask':
                        # Any box on the home network may ask; only a person
                        # at this TiVo can answer.
                        return self.reply(200,service.rooms.ask(self.body(),self.client_address[0]))
                    if path=='/native/rooms/decide':
                        if not self.local():return self.reply(403,{'error':'Local runtime action only'})
                        row=self.body();return self.reply(200,{'ok':service.rooms.decide(row.get('key'),row.get('status'))})
                    action=re.fullmatch(r'/native/pc-libraries/tivoconnect/(stream|download)',path)
                    if action:
                        if not self.pc_native_local():return self.reply(403,{'error':'Local runtime action only'})
                        return self.reply(200,self.pc_device_action(action[1]))
                    if path=='/v1/pair/code':
                        if not self.local():return self.reply(403,{'error':'Open pairing on your OpenTiVo'})
                        self.body();return self.reply(200,service.pairing.arm())
                    if path=='/v1/pair/cancel':
                        if not self.local():return self.reply(403,{'error':'Local action only'})
                        self.body();service.pairing.cancel();return self.reply(200,{'ok':True})
                    if path=='/v1/pair/request':
                        row=self.body();return self.reply(200,service.pairing.request(row.get('client_name'),self.client_address[0]))
                    if path=='/v1/pair':
                        row=self.body();token=service.pairing.finish(row.get('request_id'),row.get('code'),self.client_address[0])
                        return self.reply(200,{'token':token,'device_id':service.identity})
                    if not self.access():return self.reply(401,{'error':'Pair this desktop with your OpenTiVo'})
                    if path=='/v1/updates':return self.upload_update()
                    if path=='/v1/android/apks':return self.upload_android_apk()
                    if path=='/v1/local-channels/tvlist':
                        from local_channels import import_tvlist,TvListRecordingConflict
                        from local_channels_tvlist import loads,MAX_FILE_BYTES,TvListError
                        if self.headers.get_content_type()!='application/json':
                            return self.reply(400,{'error':'Choose a JSON .TVLIST source-list file.'})
                        size=int(self.headers.get('Content-Length','0'))
                        if not 0<size<=MAX_FILE_BYTES:return self.reply(400,{'error':'Choose a .TVLIST file of at most 32 MiB.'})
                        try:result=import_tvlist(loads(self.rfile.read(size)))
                        except TvListError as error:return self.reply(400,{'error':str(error)})
                        except TvListRecordingConflict as error:return self.reply(409,{'error':str(error)})
                        except ValueError:return self.reply(409,{'error':'Local Channels cannot import yet. Finish installing or applying its current settings, then try again.'})
                        return self.reply(202 if result.get('pending') else 200,result)
                    row=self.body()
                    if path=='/v1/android/install-jobs':
                        if service.busy():return self.reply(409,{'error':'Another installation is in progress'})
                        try:value=service.android_jobs().start(row)
                        except RuntimeError:return self.reply(409,{'error':'Enable Android support and wait for any current installation before reviewing this APK again.'})
                        return self.reply(202,value)
                    if path.startswith('/v1/torrents/'):
                        from torrents import TorrentsRequestError
                        try:result=service.torrents.post(path.removeprefix('/v1/torrents/'),row)
                        except TorrentsRequestError as error:return self.reply(409,{'error':str(error)})
                        with service.lock:service.cache={key:value for key,value in service.cache.items() if value.get('category')!='torrents'}
                        return self.reply(200,result)
                    if path=='/v1/pc-libraries/register':
                        return self.reply(200,service.pc_libraries.register(row,self.client_address[0],self.pc_owner()))
                    if path=='/v1/pc-libraries/unregister':
                        if set(row)!={'id'}:raise ValueError('Choose a registered PC')
                        return self.reply(200,service.pc_libraries.unregister(row['id'],self.pc_owner()))
                    if path=='/v1/pc-libraries/metadata':
                        from desktop_library_metadata import Metadata
                        request=Metadata.request(row)
                        key=('pc_metadata',self.pc_owner(),hashlib.sha256(json.dumps(request,sort_keys=True).encode()).hexdigest())
                        value=service.query(key,lambda:Metadata(service.media).match(request),{'items':[],'pending':True})
                        return self.reply(200,value)
                    action=re.fullmatch(r'/v1/media/([0-9a-f]{32})/(play-on-tivo|download-to-tivo|watchlist|wishlist)',path)
                    if action:
                        identity,kind=action.groups()
                        command={'play-on-tivo':'play','download-to-tivo':'download','wishlist':'wishlist'}.get(kind)
                        if kind=='watchlist':
                            if type(row.get('enabled')) is not bool:raise ValueError('Choose a watchlist action')
                            command='watchlist-add' if row['enabled'] else 'watchlist-remove'
                        result=service.media.device_action(identity,command)
                        with service.lock:service.cache={k:v for k,v in service.cache.items() if v.get('category')!='actions'}
                        return self.reply(202,result)
                    if path=='/v1/remote':
                        from tivo_remote import send,KEYS
                        key=str(row.get('key','')).upper()
                        if key not in KEYS:raise ValueError('Invalid remote key')
                        send([key],port=31340);return self.reply(200,{'ok':True})
                    if path=='/v1/apps/apks/discard':
                        from desktop_apps import discard_apk
                        from desktop_apps import jobs
                        manager=service.android_jobs() if hasattr(service,'android_jobs') else jobs(service.data,service.identity)
                        return self.reply(200,discard_apk(service.data,row,manager))
                    if path=='/v1/apps/action':
                        from desktop_apps import action
                        try:return self.reply(200,action(service.data,row))
                        except (ValueError,RuntimeError) as error:return self.reply(409,{'error':str(error)})
                    if path=='/v1/apps/launch' and row.get('id')=='youtube':
                        from youtube_app import request_start
                        if not request_start(service.data):return self.reply(409,{'error':'YouTube is not ready on the device'})
                        return self.reply(202,{'ok':True})
                    if path=='/v1/apps/launch' and isinstance(row.get('id'),str) and row['id'].startswith('android:'):
                        from android_surface import request_start
                        from android_apps import PACKAGE
                        if set(row)!={'id'}:raise ValueError('Choose an installed Android application')
                        package=row['id'].removeprefix('android:')
                        if not PACKAGE.fullmatch(package):raise ValueError('Choose an installed Android application')
                        if not request_start(package,service.data):
                            return self.reply(409,{'error':'Android application presentation is not ready on the device'})
                        return self.reply(202,{'ok':True})
                    if path=='/v1/play' and row.get('kind')=='live':
                        channel=str(row.get('channel_number',''))
                        if not re.fullmatch(r'[1-9][0-9]{0,4}(?:\.[0-9]{1,3})?',channel):raise ValueError('Invalid channel')
                        # Re-resolve visible guide inventory; client input never
                        # authorizes tuning a hidden/unavailable native channel.
                        with service.lock:
                            matches=[c for v in service.cache.values() for c in (v.get('value') or {}).get('channels',[]) if c['number']==channel]
                        from live_selection import allowed
                        visible=False
                        for candidate in matches:
                            try:
                                item,_,kind=service.media.resolve(candidate['id'])
                                visible=visible or kind=='live' and allowed(service.data,item['Id'])
                            except (KeyError,OSError,ValueError):continue
                        if not visible:raise PermissionError('Channel is not visible')
                        from desktop_media import tune_live
                        tune_live(channel)
                        return self.reply(202,{'ok':True})
                    return self.reply(404,{'error':'Unknown device action'})
                except PermissionError:return self.reply(403,{'error':'Pairing or account permission was not accepted'})
                except (ValueError,KeyError):return self.reply(400,{'error':'The request was not accepted'})
                except (BrokenPipeError,ConnectionError,TimeoutError):return
                except Exception:return self.reply(503,{'error':'The device could not complete that request'})
            def pc_native(self,path,query,head=False):
                root='/native/pc-libraries';registry=service.pc_libraries
                if '/items/' in path:
                    # Opaque ids only; no credentials or PC paths.
                    print('OPENTIVO_PC_NATIVE',self.command,path.rsplit('/items/',1)[1],
                          'range='+str(self.headers.get('Range','-')),flush=True)
                if path==root:return self.reply(200,registry.devices(),head)
                match=re.fullmatch(root+r'/([0-9a-f]{32})/libraries',path)
                if match:return self.reply(200,registry.libraries(match[1]),head)
                match=re.fullmatch(root+r'/([0-9a-f]{32})/description.xml',path)
                if match:
                    import xml.etree.ElementTree as XML
                    pc=next(pc for pc in registry.devices()['items'] if pc['id']==match[1])
                    description=XML.Element('root',xmlns='urn:schemas-upnp-org:device-1-0')
                    spec=XML.SubElement(description,'specVersion');XML.SubElement(spec,'major').text='1';XML.SubElement(spec,'minor').text='0'
                    device=XML.SubElement(description,'device')
                    for name,value in [('deviceType','urn:schemas-upnp-org:device:MediaServer:1'),('friendlyName',pc['name']),
                                       ('manufacturer','OpenTiVo'),('modelName','OpenTiVo Desktop'),
                                       ('UDN','uuid:'+str(uuid.uuid5(uuid.NAMESPACE_URL,'opentivo:pc-dlna:'+pc['id'])))]:
                        XML.SubElement(device,name).text=value
                    body=XML.tostring(description,encoding='utf-8',xml_declaration=True)
                    self.send_response(200);self.send_header('Content-Type','text/xml; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.end_headers()
                    if not head:self.wfile.write(body)
                    return
                match=re.fullmatch(root+r'/([0-9a-f]{32})/libraries/([0-9a-f]{32})/items',path)
                if match:
                    parent=query.get('parent_id',[''])[0]
                    offset=int(query.get('offset',['0'])[0]);limit=int(query.get('limit',['100'])[0])
                    return self.reply(200,registry.items(match[1],match[2],parent,offset,limit),head)
                match=re.fullmatch(root+r'/items/([0-9a-f]{32})',path)
                if match:
                    pc,item=registry.resolve(match[1])
                    return self.reply(200,dict(device_id=pc,item=item),head)
                converted=re.fullmatch(root+r'/items/([0-9a-f]{32})/(native-photo.jpg|native-music.mp3)',path)
                if converted:return self.pc_converted(converted[1],converted[2],head)
                compatible=re.fullmatch(root+r'/playback/Videos/([0-9a-f]{32})/stream',path)
                if compatible:path=root+'/items/'+compatible[1]+'/stream'
                compatible_download=re.fullmatch(root+r'/playback/Items/([0-9a-f]{32})/Download',path)
                if compatible_download:path=root+'/items/'+compatible_download[1]+'/file'
                # The original audio player picks its MIME type from the URL's extension
                # (TvHaxeVideo::GetMimeType), so stream URLs may carry one.
                match=re.fullmatch(root+r'/items/([0-9a-f]{32})/(stream|file|art)(?:\.(?:mp3|m4a|mp4|aac))?',path)
                if not match:return self.reply(404,{'error':'Unknown PC library action'},head)
                upstream,current=registry.transport(match[1],match[2],self.headers.get('Range'),head,self.headers.get('If-Range'))
                try:
                    mime=upstream.headers.get_content_type();length=upstream.headers.get('Content-Length')
                    if length is not None:
                        size=int(length)
                        if not 0<=size<=16*1024**4:raise ValueError('Invalid file length')
                        if match[2]=='art' and size>4*1024*1024:raise ValueError('Artwork is too large')
                    content_range=upstream.headers.get('Content-Range','')
                    if upstream.status==206 and not re.fullmatch(r'bytes [0-9]{1,15}-[0-9]{1,15}/[0-9]{1,15}',content_range):
                        raise ValueError('Invalid media range')
                    self.send_response(upstream.status);self.send_header('Content-Type',mime)
                    self.send_header('Cache-Control','no-store');self.send_header('Accept-Ranges','bytes')
                    if length is not None:self.send_header('Content-Length',str(size))
                    if upstream.status==206:self.send_header('Content-Range',content_range)
                    if upstream.headers.get('ETag'):self.send_header('ETag',upstream.headers['ETag'])
                    self.end_headers()
                    if head:return
                    sent=0
                    while current():
                        chunk=upstream.read(65536)
                        if not chunk:break
                        sent+=len(chunk)
                        if match[2]=='art' and sent>4*1024*1024:break
                        self.wfile.write(chunk)
                finally:upstream.close()
            def pc_device_action(self,kind):
                # Stream/Transfer on the original My Shows > Devices program
                # screen: play in the original player or download to My Shows.
                current=getattr(service,'pc_current',None)
                if not current or time.monotonic()-current[1]>3600:raise KeyError('Open a PC video first')
                key=current[0];pc,item=service.pc_libraries.resolve(key)
                if item['type'] not in ('Movie','Episode'):raise PermissionError('Choose a video')
                request=dict(action='play' if kind=='stream' else 'download',identity=key,section='pc:'+pc)
                def run():
                    from tivo_remote import send
                    if kind=='stream':
                        # The original player starts from the HD UI, not from
                        # the classic SD remote list.
                        send(['TIVO'],port=31340);time.sleep(4)
                    try:
                        with socket.create_connection(('127.0.0.1',11419),timeout=3) as connection:
                            connection.settimeout(40);connection.sendall(json.dumps(request).encode()+b'\n')
                            with connection.makefile('rb') as reader:result=json.loads(reader.readline(65537) or b'{}')
                    except (OSError,ValueError):result={}
                    print('OPENTIVO_DEVICES_PC',kind,key,'ok='+str(int(bool(result.get('ok')))),flush=True)
                    if kind=='download' and result.get('ok'):send(['LEFT'],port=31340)
                threading.Thread(target=run,name='PC device action',daemon=True).start()
                return {'ok':True}
            def tivoconnect(self,path,query,head=False):
                from desktop_library_tivoconnect import Shares
                shares=Shares(service.pc_libraries,service.rooms)
                transfer=re.fullmatch(r'/TiVoConnect/OpenTiVo/([0-9a-f]{32})\.ts',path)
                if transfer:
                    print('OPENTIVO_TIVOCONNECT transfer',self.command,transfer[1],flush=True)
                    return self.pc_transfer(transfer[1],head)
                if path!='/TiVoConnect':return self.reply(404,{'error':'Unknown TiVoConnect path'},head)
                command=query.get('Command',[''])[0]
                print('OPENTIVO_TIVOCONNECT',command,urlsplit(self.path).query[:200],flush=True)
                try:
                    if command=='QueryContainer':body=shares.query_container(query)
                    elif command=='QueryFormats':body=shares.query_formats()
                    elif command=='TVBusQuery':
                        # The original program screen loads its item here;
                        # its Stream/Transfer buttons then act on this item.
                        key=query.get('Item',[''])[0];body=shares.tvbus(key)
                        service.pc_current=(key,time.monotonic())
                    else:return self.reply(404,{'error':'Unsupported TiVoConnect command'},head)
                except KeyError:return self.reply(404,{'error':'Unknown PC share'},head)
                data=body.encode('utf-8')
                self.send_response(200);self.send_header('X-MIPSdvr-Session',service.session);self.send_header('Content-Type','text/xml; charset=utf-8')
                self.send_header('Content-Length',str(len(data)));self.end_headers()
                if not head:self.wfile.write(data)
            def pc_transfer(self,identity,head=False):
                # A TiVo transfer of a PC video: MPEG-TS with H.264/AAC (what
                # this TiVo plays natively), read through the private PC proxy.
                _,item=service.pc_libraries.resolve(identity)
                if item['type'] not in ('Movie','Episode'):raise PermissionError('Choose a video')
                if head:
                    self.send_response(200);self.send_header('Content-Type','video/x-tivo-mpeg-ts');self.end_headers();return
                if not service.streams.acquire(blocking=False):return self.reply(429,{'error':'Two media streams are already playing'})
                process=None
                try:
                    source='http://127.0.0.1:'+str(self.server.server_address[1])+'/native/pc-libraries/items/'+identity+'/stream'
                    probe=subprocess.run(['/usr/bin/ffprobe','-v','error','-rw_timeout','15000000','-select_streams','v:0',
                                          '-show_entries','stream=codec_name','-of','csv=p=0',source],
                                         capture_output=True,text=True,timeout=30)
                    video=['-c:v','copy'] if probe.stdout.strip()=='h264' else ['-c:v','libx264','-preset','veryfast','-crf','21']
                    command=['/usr/bin/ffmpeg','-nostdin','-hide_banner','-loglevel','error','-rw_timeout','15000000',
                             '-i',source,'-map','0:v:0','-map','0:a:0?',*video,'-c:a','aac','-b:a','192k','-ac','2',
                             '-f','mpegts','-mpegts_flags','+resend_headers','pipe:1']
                    process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
                    if not select.select([process.stdout],[],[],30)[0]:raise ValueError('The selected video did not open')
                    first=process.stdout.read1(65536)
                    if not first:raise ValueError('The selected video is unavailable')
                    self.send_response(200);self.send_header('Content-Type','video/x-tivo-mpeg-ts')
                    self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(first)
                    while chunk:=process.stdout.read1(65536):self.wfile.write(chunk)
                finally:
                    if process:
                        if process.poll() is None:process.terminate()
                        try:process.wait(timeout=3)
                        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)
                        if process.stdout:process.stdout.close()
                    service.streams.release()
            def pc_converted(self,identity,format,head=False):
                from desktop_libraries import Bridge
                _,item=service.pc_libraries.resolve(identity)
                if format=='native-photo.jpg':
                    if item['type']!='Photo':raise PermissionError('Choose a photo')
                    upstream,current=service.pc_libraries.transport(identity,'stream')
                    try:body=upstream.read(32*1024*1024+1)
                    finally:upstream.close()
                    if not current() or len(body)>32*1024*1024:raise ValueError('The selected image is unavailable')
                    import io
                    from PIL import Image,ImageOps
                    with Image.open(io.BytesIO(body)) as original:
                        if original.width*original.height>40*1024*1024:raise ValueError('The selected image is too large')
                        picture=ImageOps.exif_transpose(original);picture.thumbnail((1280,720))
                        output=io.BytesIO();picture.convert('RGB').save(output,format='JPEG',quality=90);body=output.getvalue()
                    self.send_response(200);self.send_header('Content-Type','image/jpeg');self.send_header('Content-Length',str(len(body)));self.end_headers()
                    if not head:self.wfile.write(body)
                    return
                if item['type']!='Audio':raise PermissionError('Choose a music track')
                if head:
                    self.send_response(200);self.send_header('Content-Type','audio/mpeg');self.end_headers();return
                if not service.streams.acquire(blocking=False):return self.reply(429,{'error':'Two media streams are already playing'})
                process=None
                try:
                    # No PC bearer enters arguments or the firmware. This
                    # loopback proxy revalidates its source and owns the secret.
                    source='http://127.0.0.1:'+str(self.server.server_address[1])+'/native/pc-libraries/items/'+identity+'/stream'
                    command=['/usr/bin/ffmpeg','-nostdin','-hide_banner','-loglevel','error','-rw_timeout','15000000',
                             '-i',source,'-vn','-c:a','libmp3lame','-b:a','192k','-ac','2','-f','mp3','pipe:1']
                    process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
                    if not select.select([process.stdout],[],[],20)[0]:raise ValueError('The selected music track did not open')
                    first=process.stdout.read1(65536)
                    if not first:raise ValueError('The selected music track is unavailable')
                    self.send_response(200);self.send_header('Content-Type','audio/mpeg');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(first)
                    while chunk:=process.stdout.read1(65536):self.wfile.write(chunk)
                finally:
                    if process:
                        if process.poll() is None:process.terminate()
                        try:process.wait(timeout=3)
                        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)
                        if process.stdout:process.stdout.close()
                    service.streams.release()
            def upload_android_apk(self):
                from android_upload import stage,MAX_UPLOAD_BYTES
                if self.headers.get_content_type() not in ('application/vnd.android.package-archive','application/octet-stream'):
                    return self.reply(415,{'error':'Choose one Android TV APK'})
                if self.headers.get('Transfer-Encoding'):
                    return self.reply(400,{'error':'APK uploads require an explicit Content-Length'})
                try:length=int(self.headers.get('Content-Length','0'))
                except ValueError:return self.reply(400,{'error':'Invalid APK upload length'})
                if not 0<length<=MAX_UPLOAD_BYTES:return self.reply(413,{'error':'Choose an APK of 512 MiB or less'})
                if service.busy() or not service.upload.acquire(blocking=False):
                    return self.reply(409,{'error':'Another upload or installation is in progress'})
                try:
                    self.request.settimeout(120)
                    result=stage(self.rfile,length,service.data,self.headers.get('X-Content-SHA256'))
                    return self.reply(202,dict(result,message='Uploaded. Review and confirm Install in Desktop or Settings > Appearance > Android TV Apps.'))
                finally:service.upload.release()
            def upload_update(self):
                if self.headers.get_content_type()!='application/zip':return self.reply(415,{'error':'Choose an exported OpenTiVo update'})
                if service.busy() or not service.upload.acquire(blocking=False):return self.reply(409,{'error':'Another installation is in progress'})
                try:
                    current=service.version();length=int(self.headers.get('Content-Length','0'))
                    value=stage(self.rfile,length,current,service.firmware(),can_publish=lambda:not service.busy() and service.version()==current)
                    return self.reply(202,dict(staged=True,**value,message='Confirm the update on your OpenTiVo'))
                finally:service.upload.release()
            def file(self,identity,head,native=False):
                stream,size,kind=service.myshows.file(identity) if native else service.media.file(identity)
                try:
                    self.send_response(200);self.send_header('Content-Type',kind)
                    if size:self.send_header('Content-Length',str(size))
                    self.end_headers()
                    if not head:
                        while chunk:=stream.read(256*1024):
                            if native and not self.access():return
                            self.wfile.write(chunk)
                finally:stream.close()
            def stream(self,identity,head):
                if not service.streams.acquire(blocking=False):return self.reply(429,{'error':'Two desktop streams are already playing'},head)
                process=None;transport=None;feeding=None
                try:
                    if not head:
                        transport=service.media.transport(identity)
                        command=['/usr/bin/ffmpeg','-nostdin','-hide_banner','-loglevel','error','-rw_timeout','15000000',
                            '-f','mpegts','-i','pipe:0','-map','0:v:0?','-map','0:a:0?','-sn','-dn','-c:v','libx264','-preset','ultrafast',
                            '-crf','22','-threads','2','-vf','scale=\'min(1280,iw)\':-2','-pix_fmt','yuv420p',
                            '-c:a','aac','-ac','2','-b:a','160k','-movflags','frag_keyframe+empty_moov+default_base_moof',
                            '-f','mp4','pipe:1']
                        process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
                        def feed():
                            try:
                                while chunk:=transport.read():process.stdin.write(chunk)
                            except (OSError,ValueError):pass
                            finally:
                                try:process.stdin.close()
                                except OSError:pass
                        feeding=threading.Thread(target=feed,daemon=True,name='Desktop media input');feeding.start()
                        def read_output(timeout):
                            if not select.select([process.stdout],[],[],timeout)[0]:raise TimeoutError('Stream timeout')
                            return process.stdout.read1(64*1024)
                        first=read_output(35)
                        if not first:raise ValueError('Playback is not available')
                    self.send_response(200);self.send_header('Content-Type','video/mp4');self.send_header('Cache-Control','no-store');self.end_headers()
                    if not head:
                        self.wfile.write(first)
                        while chunk:=read_output(25):self.wfile.write(chunk)
                finally:
                    if process:
                        process.terminate()
                        try:process.wait(timeout=3)
                        except subprocess.TimeoutExpired:process.kill();process.wait()
                        process.stdout.close()
                    if transport:
                        try:transport.close()
                        except (OSError,ValueError):pass
                    if feeding:feeding.join(timeout=2)
                    service.streams.release()
        return Handler

def discovery(service,stop):
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as server:
        server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);server.bind(('',PORT));server.settimeout(1)
        while not stop.is_set():
            try:packet,peer=server.recvfrom(512)
            except socket.timeout:continue
            if not lan(peer[0]):continue
            parts=packet.decode('ascii',errors='ignore').strip().split()
            if len(parts)!=3 or parts[:2]!=['OPENTIVO_DISCOVER','1'] or not re.fullmatch('[A-Za-z0-9_-]{1,64}',parts[2]):continue
            server.sendto(json.dumps(dict(service.info(),nonce=parts[2])).encode(),peer)
            service.rooms.searched_by(peer[0])


class Server(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,*args,**kwargs):
        self.slots=threading.BoundedSemaphore(24)
        super().__init__(*args,**kwargs)
    def process_request(self,request,client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request);return
        try:super().process_request(request,client_address)
        except BaseException:self.slots.release();raise
    def process_request_thread(self,request,client_address):
        try:super().process_request_thread(request,client_address)
        finally:self.slots.release()

def unit():
    return '''[Unit]
Description=MIPSdvr Desktop companion
After=network.target
[Service]
Type=simple
WorkingDirectory=/opt/opente3/project
Environment=OPENTE3_TRANSLATION_DATA=/var/lib/opente3
ExecStart=/usr/bin/python3 -u /opt/opente3/project/tools/desktop_api.py
Restart=on-failure
RestartSec=3
UMask=0077
Nice=10
[Install]
WantedBy=multi-user.target
'''

def main():
    os.umask(0o077)
    from debian_config import host_settings
    os.environ['OPENTE3_CONFIG']=host_settings()['config']
    service=Service();stop=threading.Event()
    os.environ['OPENTE3_TRANSPORT_STATUS_DIR']=str(private(STATE/'transport'))
    threading.Thread(target=discovery,args=(service,stop),name='Desktop discovery',daemon=True).start()
    from multiroom import serve
    media=serve(service.rooms,stop)
    with Server(('0.0.0.0',PORT),service.handler()) as server:
        from companion_lifetime import watch_release
        lifetime=watch_release(server)
        server.daemon_threads=True
        print('OPENTIVO_DESKTOP_READY',flush=True)
        try:server.serve_forever()
        finally:
            if media:media.shutdown()
            lifetime.set();stop.set();service.pool.shutdown(wait=False,cancel_futures=True)
            service.activity.close()

if __name__=='__main__':main()
