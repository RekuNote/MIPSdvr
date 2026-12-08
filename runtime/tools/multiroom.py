"""My Shows on other MIPSdvr boxes in the home (My Shows > Devices).

Every box is found and listed by itself. Opening another box asks it for
access, and it shows that question on its own TiVo Central. Until somebody
allows it there, only its name and version can be seen.

A box proves who it is with a random key made for that one other box, never
with an address or name. The allowing box keeps only a digest of the key.
Recordings are read from the TiVo disk and are never changed.
"""
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from urllib.request import ProxyHandler,Request,build_opener

from desktop_libraries import IDENTITY,NoRedirect,PORT as MEDIA_PORT,TOKEN,peer_address,safe_range

API_PORT=11440
FOUND_SECONDS=300
SWEEP_SECONDS=240
DECLINED_SECONDS=86400
MAX_GUESTS=16
COMPLETE=4
ALLOWED,DECLINED,PENDING,UNKNOWN='allowed','declined','pending','unknown'


def clean(value,limit=48):
    return ' '.join(''.join(c if c.isprintable() else ' ' for c in str(value or '')).split())[:limit]


def digest(token):return hashlib.sha256(token.encode()).hexdigest()


def save(path,value,mode=0o600):
    path=Path(path);temporary=path.with_name('.'+path.name+'.'+secrets.token_hex(6))
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,mode)
    with os.fdopen(fd,'w',encoding='utf-8') as output:output.write(value if isinstance(value,str) else json.dumps(value))
    os.chmod(temporary,mode);os.replace(temporary,path)


def networks(rows=None):
    """(broadcast addresses, every other address) of this box's home networks."""
    if rows is None:
        try:rows=json.loads(subprocess.run(['ip','-j','-4','addr'],capture_output=True,timeout=5).stdout or b'[]')
        except (OSError,ValueError,subprocess.SubprocessError):rows=[]
    wide,single=[],[]
    for entry in [entry for row in rows for entry in row.get('addr_info',[]) if entry.get('broadcast') and entry.get('scope')=='global']:
        wide.append(entry['broadcast']);own=ipaddress.ip_interface(f"{entry['local']}/{entry['prefixlen']}")
        if own.is_private and own.network.prefixlen>=23:single+=[str(host) for host in own.network.hosts() if host!=own.ip]
    return wide or ['255.255.255.255'],single


class Recordings:
    """This box's finished recordings, for boxes that were allowed."""
    SCRIPT=('source /tvlib/tcl/tv/mfslib.tcl\nset db [dbopen]\ntransaction {foreach id {%s} {catch {set o {};'
            'foreach p [dbobj [db $db openid $id] get Part] {lappend o [dbobj $p get File]};'
            'puts "OPENTIVO_RECORDING $id [join $o ,]"}}}\n')
    DATABASE='linuxfs/runtime/db/RecordingDb.sqlite'
    DETAILS='jellyfin/native-recordings.json'

    def __init__(self,data,state,identity,execute=None):
        self.data=Path(data);self.path=Path(state)/'recording-files.json';self.identity=identity;self.lock=threading.Lock()
        self.library=self.key('library');self.rows=[];self.stamp=None;self.checked=None;self.execute=execute
        try:self.files={int(key):value for key,value in json.loads(self.path.read_text()).items()}
        except (OSError,ValueError,AttributeError):self.files={}

    def key(self,value):return uuid.uuid5(uuid.NAMESPACE_URL,f'opentivo:recording:{self.identity}:{value}').hex

    def database(self):
        """Finished recordings from a private copy; never open TiVo's own file."""
        source=str(self.data/self.DATABASE)
        with tempfile.TemporaryDirectory(prefix='opentivo-recordings-') as folder:
            for suffix in ('','-wal'):
                try:shutil.copyfile(source+suffix,folder+'/copy.sqlite'+suffix)
                except FileNotFoundError:
                    if not suffix:return []
            db=sqlite3.connect(folder+'/copy.sqlite')
            try:
                return db.execute('SELECT recordingId,mfsRecordingLiteId,startTime,recordedDuration,npkChannelDefinition,trioId FROM recording '
                    'WHERE state=? AND mfsRecordingLiteId>0 AND recordedDuration>0 ORDER BY startTime DESC LIMIT 1000',(COMPLETE,)).fetchall()
            finally:db.close()

    def locate(self,wanted):
        """Ask TiVo which disk files hold these recordings."""
        execute=self.execute
        if execute is None:from linux_guest import execute
        handle,name=tempfile.mkstemp(prefix='opentivo-recordings-',suffix='.tcl');os.close(handle);script=Path(name)
        try:
            script.write_text(self.SCRIPT%' '.join(map(str,wanted)));output=execute(script,timeout=90)
        finally:script.unlink(missing_ok=True)
        for lite,files in re.findall(r'^OPENTIVO_RECORDING (\d+) ([\d,]+)\s*$',output,re.M):
            self.files[int(lite)]=[int(value) for value in files.split(',')]

    def volume(self):
        from mfs_reader import Volume
        return Volume(self.data/'linuxfs/disk-views')

    def refresh(self):
        from mfs_reader import MfsError,Recording
        with self.lock:
            if self.checked is not None and time.monotonic()-self.checked<20:return
            stamp=[]
            for name in (self.DATABASE,self.DATABASE+'-wal',self.DETAILS):
                try:info=(self.data/name).stat();stamp.append((info.st_mtime_ns,info.st_size))
                except OSError:stamp.append(None)
            self.checked=time.monotonic()
            if stamp==self.stamp:return
            found=self.database();lites={row[1] for row in found}
            self.files={lite:files for lite,files in self.files.items() if lite in lites}
            missing=[row[1] for row in found if row[1] not in self.files]
            if missing:
                self.locate(missing);save(self.path,self.files)
            try:details=json.loads((self.data/self.DETAILS).read_text())
            except (OSError,ValueError):details={}
            rows=[]
            if found:
                with self.volume() as volume:
                    for number,lite,start,duration,channel,menu in found:
                        if lite not in self.files:continue
                        try:size=Recording([volume.open(value) for value in self.files[lite]]).size
                        except (MfsError,struct.error,StopIteration):continue
                        rows.append(self.item(number,lite,start,duration,channel,size,details.get(str(menu)) or {}))  # the menus use their own numbers
            self.rows=rows;self.stamp=stamp

    def item(self,number,lite,start,duration,channel,size,detail):
        names=re.findall(rb'[ -~]{3,}',channel) if isinstance(channel,bytes) else []
        title=clean(detail.get('title'),300) or (names[0].decode() if names else 'Recording')
        movie=detail.get('collectionType')=='movie';episode=clean(detail.get('subtitle'),300)
        row=dict(id=self.key(number),library_id=self.library,parent_id='',type='Movie' if movie else 'Episode',
                 title=title if movie else episode or title,size_bytes=size,duration_seconds=int(duration),
                 modified_at=time.strftime('%Y-%m-%dT%H:%M:%S',time.localtime(start)),container='ts',_lite=lite)
        if not movie:row['series_title']=title
        if detail.get('description'):row['description']=clean(detail['description'],4000)
        for source,target,maximum in (('movieYear','year',2999),('seasonNumber','season',10000),('episodeNum','episode',10000)):
            value=detail.get(source);value=value[0] if isinstance(value,list) and value else value
            if type(value) is int and 0<=value<=maximum:row[target]=value
        return row

    @staticmethod
    def public(row):return {key:value for key,value in row.items() if not key.startswith('_')}

    def find(self,key):
        self.refresh();row=next((row for row in self.rows if row['id']==key),None)
        if row is None:raise KeyError('The recording was deleted')
        return row


class Rooms:
    def __init__(self,state,data,registry,identity,info,recordings=None,clock=time.time,opener=None):
        self.path=Path(state)/'multiroom.json';self.data=Path(data);self.registry=registry;self.identity=identity;self.info=info
        self.clock=clock;self.lock=threading.RLock();self.found={};self.attempts={};self.wake=threading.Event();self.swept=None;self.searching={}
        self.opener=opener or build_opener(ProxyHandler({}),NoRedirect())
        self.recordings=recordings or Recordings(data,state,identity)
        try:value=json.loads(self.path.read_text())
        except (OSError,ValueError):value={}
        value=value if isinstance(value,dict) else {}
        self.guests=value.get('guests') if isinstance(value.get('guests'),dict) else {}
        self.asked=value.get('asked') if isinstance(value.get('asked'),dict) else {}
        self.publish()

    def save(self):save(self.path,dict(guests=self.guests,asked=self.asked));self.publish()

    # ---- this box is asked ----------------------------------------------
    def ask(self,value,peer):
        """Another box asks for access, or only asks whether it was decided.

        Only somebody opening this box over there (new) raises a question: a
        box removed from the list must not come back by itself.
        """
        if not isinstance(value,dict) or set(value)!={'id','name','token','new'} or type(value['new']) is not bool:raise ValueError('Invalid access request')
        if not isinstance(value['id'],str) or not IDENTITY.fullmatch(value['id']) or value['id']==self.identity:raise ValueError('Invalid box')
        if not isinstance(value['token'],str) or not TOKEN.fullmatch(value['token']):raise ValueError('Invalid key')
        peer_address(peer);key=digest(value['token']);now=self.clock();name=clean(value['name']) or 'MIPSdvr'
        with self.lock:
            recent=[at for at in self.attempts.get(peer,[]) if now-at<60]
            if len(recent)>=30:raise PermissionError('Too many requests')
            self.attempts={p:v for p,v in self.attempts.items() if v and now-v[-1]<60};self.attempts[peer]=recent+[now]
            row=self.guests.get(key)
            if row and row['status']==DECLINED and now-row['at']>=DECLINED_SECONDS:
                self.guests.pop(key);row=None
            if row is None and not value['new']:return {'status':UNKNOWN}
            if row is None:
                same=[v for v in self.guests.values() if v['id']==value['id']]
                if any(v['status']==DECLINED and now-v['at']<DECLINED_SECONDS for v in same):return {'status':DECLINED}
                # A box that lost its key asks with a new one: one question is enough.
                self.guests={k:v for k,v in self.guests.items() if v['id']!=value['id'] or v['status']==ALLOWED}
                if len(self.guests)>=MAX_GUESTS:
                    waiting=[k for k,v in self.guests.items() if v['status']!=ALLOWED]
                    if not waiting:raise PermissionError('Too many boxes')
                    self.guests.pop(min(waiting,key=lambda k:self.guests[k]['at']))
                row=self.guests[key]=dict(id=value['id'],name=name,status=PENDING,at=now);self.save()
                print('OPENTIVO_ROOM_ASKED',flush=True)
            return {'status':row['status']}

    def decide(self,key,status):
        with self.lock:
            if key not in self.guests or status not in (ALLOWED,DECLINED,None):return False
            if status is None:self.guests.pop(key)
            else:
                row=self.guests[key];row.update(status=status,at=self.clock())
                # One key per box: an older one of the same box ends here.
                if status==ALLOWED:self.guests={k:v for k,v in self.guests.items() if k==key or v['id']!=row['id']}
            self.save();print('OPENTIVO_ROOM_DECIDED '+str(status),flush=True);return True

    def allowed(self,header):
        if not header.startswith('Bearer ') or len(header)>300:return False
        with self.lock:return (self.guests.get(digest(header[7:])) or {}).get('status')==ALLOWED

    def publish(self):
        """The oldest open question, for TiVo Central."""
        with self.lock:waiting=sorted((row['at'],key,row['name']) for key,row in self.guests.items() if row['status']==PENDING)
        target=self.data/'system-info/room-request.tsv'
        try:
            if waiting:
                target.parent.mkdir(parents=True,exist_ok=True)
                save(target,f'{waiting[0][1]}\nAllow {waiting[0][2]}?\n{waiting[0][2]}\n',0o644)
            else:target.unlink(missing_ok=True)
        except OSError:pass

    def status(self):
        with self.lock:
            return dict(guests=[dict(key=key,name=row['name'],status=row['status']) for key,row in sorted(self.guests.items(),key=lambda x:x[1]['at'])],
                        boxes=[dict(id=key,name=row['name'],status=self.state(key)) for key,row in self.known().items()])

    # ---- this box asks --------------------------------------------------
    def searched_by(self,address):
        """Whoever looks for this box may be one itself: ask it back next time."""
        now=self.clock()
        with self.lock:
            self.searching={a:at for a,at in self.searching.items() if now-at<FOUND_SECONDS}
            if address in self.searching or len(self.searching)<32:self.searching[address]=now

    def discover(self,seconds=2):
        nonce=secrets.token_hex(8);packet=f'OPENTIVO_DISCOVER 1 {nonce}'.encode()
        with self.lock:direct={row['address'] for row in [*self.found.values(),*self.asked.values()] if row.get('address')}|set(self.searching)
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as search:
            search.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1);search.settimeout(.3)
            # Many routers do not pass broadcasts between Wi-Fi devices: ask
            # known boxes directly, and now and then every home address.
            wide,single=networks();sweep=self.swept is None or time.monotonic()-self.swept>=(SWEEP_SECONDS if self.known() else SWEEP_SECONDS/2)
            if sweep:self.swept=time.monotonic()
            for address in [*{*wide,*direct},*(single if sweep else ())]:
                try:search.sendto(packet,(address,API_PORT))
                except OSError:pass
                if sweep:time.sleep(.004)
            until=time.monotonic()+seconds
            while time.monotonic()<until:
                try:answer,peer=search.recvfrom(4096)
                except OSError:continue
                self.heard(answer,peer[0],nonce)

    def heard(self,packet,peer,nonce):
        try:
            value=json.loads(packet);address=peer_address(peer)
            if value.get('nonce')!=nonce or value.get('platform')!='OpenTiVo' or 'rooms' not in value.get('capabilities',()):return False
            key=value['id']
            if not IDENTITY.fullmatch(key) or key==self.identity:return False
        except (ValueError,KeyError,TypeError,AttributeError,PermissionError):return False
        with self.lock:
            if key not in self.found and len(self.found)>=32:return False
            self.found[key]=dict(name=clean(value.get('name')) or 'MIPSdvr',version=clean(value.get('version'),32),address=address,seen=self.clock())
        return True

    def known(self):
        """Boxes that answered lately and boxes that allowed this one."""
        now=self.clock()
        with self.lock:
            rows={key:row for key,row in self.found.items() if now-row['seen']<FOUND_SECONDS}
            for key,row in self.asked.items():
                if row['status']==ALLOWED:rows.setdefault(key,row)
            return dict(sorted(rows.items(),key=lambda item:item[1]['name'].casefold()))

    def state(self,key):
        with self.lock:return (self.asked.get(key) or {}).get('status')

    def request_access(self,key):
        """Somebody opened this box in Devices. Its question appears over there."""
        with self.lock:
            row=self.found.get(key)
            if row is None:raise KeyError('The box is not available')
            if key not in self.asked:
                self.asked[key]=dict(name=row['name'],address=row['address'],token=secrets.token_urlsafe(32),status=PENDING,version=row['version']);self.save()
        self.check(key,True);self.wake.set();return self.state(key)

    def check(self,key,new=False):
        with self.lock:asked=dict(self.asked[key]);row=dict(self.found.get(key) or {})
        address=row.get('address') or asked['address'];host=peer_address(address);host='['+host+']' if ':' in host else host
        body=json.dumps(dict(id=self.identity,name=self.info()['name'],token=asked['token'],new=new)).encode()
        try:
            with self.opener.open(Request(f'http://{host}:{API_PORT}/v1/rooms/ask',data=body,headers={'Content-Type':'application/json'}),timeout=5) as response:
                status=json.loads(response.read(4096)).get('status')
        except (OSError,ValueError,AttributeError):return
        if status not in (ALLOWED,DECLINED,PENDING,UNKNOWN):return
        with self.lock:
            now=self.asked.get(key)
            if now is None or now['token']!=asked['token']:return
            if status==UNKNOWN:self.asked.pop(key);self.save()
            name=row.get('name') or now['name'];changed=(now['status'],now['address'],now['name'])!=(status,address,name)
            now.update(status=status,address=address,name=name,version=row.get('version') or now.get('version',''))
            if changed and status!=UNKNOWN:self.save()
        owner=digest(asked['token']);registered=self.registry.pcs.get(key)
        if status==ALLOWED and (not registered or changed):
            try:self.registry.register(dict(id=key,name=name,port=MEDIA_PORT,token=asked['token']),address,owner)
            except (OSError,ValueError,PermissionError) as error:print('OPENTIVO_ROOM_REGISTER_FAILED '+type(error).__name__,flush=True)
            else:print('OPENTIVO_ROOM_READY',flush=True)
        elif status!=ALLOWED and registered:
            try:self.registry.unregister(key,owner)
            except PermissionError:pass

    def run(self,stop):
        while not stop.is_set():
            try:
                self.discover()
                for key in list(self.asked):
                    if key in self.found or self.asked[key]['status']==ALLOWED:self.check(key)
            except Exception as error:print('OPENTIVO_ROOM_ERROR '+type(error).__name__,flush=True)
            waiting=any(row['status']==PENDING for row in list(self.asked.values()))
            self.wake.wait(5 if waiting else 45);self.wake.clear()

    def details(self,key):
        """What a box shows before it allowed this one: rows for Devices."""
        row=self.known().get(key)
        if row is None:raise KeyError('The box is not available')
        status=self.request_access(key) if key in self.found else self.state(key);name=row['name']
        return name,[{ALLOWED:'Connecting...',DECLINED:f'{name} did not allow access'}.get(status,f'Choose Allow on TiVo Central on {name}'),
                     'MIPSdvr '+row['version'] if row.get('version') else 'MIPSdvr']


def handler(rooms):
    """The same small protocol that shared PCs speak, so Devices needs no second path."""
    streams=threading.BoundedSemaphore(4)
    class Handler(BaseHTTPRequestHandler):
        server_version='MIPSdvr';sys_version='';protocol_version='HTTP/1.0'
        def setup(self):super().setup();self.request.settimeout(30);self.started=False
        def log_message(self,*_):pass
        def end_headers(self):super().end_headers();self.started=True
        def reply(self,status,value):
            if self.started:return
            body=json.dumps(value).encode();self.send_response(status)
            for name,text in (('Content-Type','application/json'),('Cache-Control','no-store'),('Content-Length',str(len(body)))):self.send_header(name,text)
            self.end_headers()
            if self.command!='HEAD':self.wfile.write(body)
        def do_HEAD(self):self.do_GET()
        def do_GET(self):
            try:
                peer_address(self.client_address[0])
                if not rooms.allowed(self.headers.get('Authorization','')):return self.reply(401,{'error':'Allow this box on TiVo Central first'})
                self.answer()
            except (BrokenPipeError,ConnectionError,TimeoutError):return
            except KeyError:self.reply(404,{'error':'Not available'})
            except (PermissionError,ValueError):self.reply(400,{'error':'Invalid request'})
            except Exception as error:
                print('OPENTIVO_ROOM_SERVE_ERROR '+type(error).__name__,flush=True)
                self.reply(503,{'error':'The recording is not available now'})
        def answer(self):
            parsed=urlsplit(self.path);path=parsed.path;shows=rooms.recordings
            if path=='/v1/info':
                return self.reply(200,dict(schema=1,id=rooms.identity,protocol='opentivo-pc-library-v1',name=rooms.info()['name'],capabilities=['shows']))
            if path=='/v1/libraries':
                shows.refresh()
                return self.reply(200,{'items':[dict(id=shows.library,name='My Shows',kind='shows',item_count=len(shows.rows),updated_at='',indexing=False)]})
            if path==f'/v1/libraries/{shows.library}/items':
                query=parse_qs(parsed.query);offset=max(0,int(query.get('offset',['0'])[0]));limit=min(200,max(1,int(query.get('limit',['100'])[0])))
                shows.refresh();rows=shows.rows if not query.get('parent_id',[''])[0] else []
                return self.reply(200,dict(items=[shows.public(row) for row in rows[offset:offset+limit]],total=len(rows),pending=False))
            match=re.fullmatch(r'/v1/items/([0-9a-f]{32})(/(?:stream|file))?',path)
            if not match:raise KeyError(path)
            row=shows.find(match[1])
            if not match[2]:return self.reply(200,shows.public(row))
            if not streams.acquire(blocking=False):return self.reply(503,{'error':'Too many boxes are watching'})
            try:self.stream(row)
            finally:streams.release()
        def stream(self,row):
            from mfs_reader import Recording
            shows=rooms.recordings;files=shows.files[row['_lite']]
            with shows.volume() as volume:
                opened=[volume.open(value) for value in files];recording=Recording(opened);total=recording.size;first,last=0,total-1
                wanted=safe_range(self.headers.get('Range'));tag=f'"{row["id"]}-{total}"'
                if wanted and self.headers.get('If-Range') not in (None,tag):wanted=None
                if wanted:
                    a,b=wanted[6:].split('-');first=int(a) if a else max(0,total-int(b));last=min(int(b),total-1) if a and b else total-1
                    if first>=total:
                        self.send_response(416);self.send_header('Content-Range',f'bytes */{total}');self.end_headers();return
                self.send_response(206 if wanted else 200)
                for name,text in (('Content-Type','video/mp2t'),('Content-Length',str(last-first+1)),('Accept-Ranges','bytes'),('ETag',tag),('Cache-Control','no-store')):self.send_header(name,text)
                if wanted:self.send_header('Content-Range',f'bytes {first}-{last}/{total}')
                self.end_headers()
                if self.command=='HEAD':return
                checked=time.monotonic();header=self.headers.get('Authorization','')
                while first<=last:
                    if time.monotonic()-checked>5:
                        # Stop when access was taken back or the recording was
                        # deleted: its place on the disk may be used again.
                        checked=time.monotonic()
                        if not rooms.allowed(header) or [volume.open(value).runs for value in files]!=[file.runs for file in opened]:return
                    data=recording.read(first,min(524288,last-first+1));self.wfile.write(data);first+=len(data)
    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads=True
    request_queue_size=16


def serve(rooms,stop,port=MEDIA_PORT):
    threading.Thread(target=rooms.run,args=(stop,),name='Multi-room search',daemon=True).start()
    try:server=Server(('0.0.0.0',port),handler(rooms))
    except OSError as error:print('OPENTIVO_ROOM_PORT_BUSY '+type(error).__name__,flush=True);return None
    threading.Thread(target=server.serve_forever,name='Multi-room media',daemon=True).start()
    return server


# ---- used by TiVo Central and Settings, in the media service ----------------
def local(path='',value=None):
    request=Request(f'http://127.0.0.1:{API_PORT}/native/rooms{path}',data=None if value is None else json.dumps(value).encode(),
                    headers={} if value is None else {'Content-Type':'application/json'})
    with build_opener(ProxyHandler({})).open(request,timeout=5) as response:return json.loads(response.read(65536))


def question(data):
    """(key, notice, name) of the open question, or None."""
    try:lines=(Path(data)/'system-info/room-request.tsv').read_text(encoding='utf-8').splitlines()
    except (OSError,ValueError):return None
    return tuple(lines[:3]) if len(lines)>=3 and re.fullmatch('[0-9a-f]{64}',lines[0]) else None


def prompt(row):
    """Title, text and the two buttons of the question on TiVo Central."""
    name=row[2]
    return (f'Allow {name} to see My Shows?',
            f'{name} is another MIPSdvr in your home. If you allow it, it can list and play the recordings on this box. '
            'It cannot change or delete them. You can change your answer in Settings, Remote Control Setup, Multi-Room Access.',
            'Allow',"Don't Allow")
