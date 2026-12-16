"""Full-screen application surface inside the existing TiVo SDL presenter.

Electron never maps a window. Its bounded BGRA stream is composed by the same
SDL renderer that owns firmware pixels. Native destination keys first stop the
whole application process group and then navigate in the original firmware.
"""
import collections,io,json,os,queue,re,signal,socket,stat,struct,subprocess,sys,tempfile,threading,time
from pathlib import Path
from youtube_package import INSTALL,available

FRAME=struct.Struct('<4sIII')
DESTINATIONS={'TIVO','HOME','NOWSHOWING','GUIDE','LIVETV','EXIT'}
AREAS={'appsMenu':'2147482989','showcasesAndAppsRightPaneOptions':'2147482988',
       'myShowsPartnerApps':'2147482987','myShowsOptionalFolders':'2147482986'}
KEYS={'UP':'Up','DOWN':'Down','LEFT':'Left','RIGHT':'Right','SELECT':'Return',
      'ENTER':'Return','BACK':'Escape','CLEAR':'Escape','INFO':'I',
      'CHANNELUP':'PageUp','CHANNELDOWN':'PageDown'}
SEEK={'FORWARD':10,'REVERSE':-10,'REPLAY':-8,'ADVANCE':30}

def data_root():
    from setup_linux_translation import data_root as root
    installed=Path('/var/lib/opente3')
    if not os.environ.get('OPENTE3_TRANSLATION_DATA') and (installed/'viewer-session.json').is_file():return installed
    return root()

def process_start(pid):
    try:
        fields=(Path('/proc')/str(int(pid))/'stat').read_text().rsplit(')',1)[1].split()
        return fields[19] if fields[0]!='Z' else None
    except (OSError,ValueError,IndexError):return None

def viewer_ready(data=None):
    folder=Path(data or data_root())/'youtube'
    try:
        ready=json.loads((folder/'control/ready.json').read_text())
        return (ready.get('protocol')==1 and ready.get('start') is not None and
            ready['start']==process_start(ready.get('pid',0)) and
            stat.S_ISSOCK((folder/'input.sock').stat().st_mode))
    except (OSError,ValueError,TypeError):return False

def updating():
    from usb_update_state import active
    return active()

def request_start(data=None):
    if updating() or not available() or not viewer_ready(data):return False
    folder=Path(data or data_root())/'youtube';folder.mkdir(mode=0o700,exist_ok=True)
    request=folder/'launch';temporary=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',prefix='.launch-',dir=folder,delete=False) as stream:
            temporary=Path(stream.name)
            stream.write(str(time.time_ns()+650_000_000)+'\n');stream.flush()
            # The Desktop API runs as root; the SDL presenter runs as the
            # account which published ready.json. Keep the request private
            # and readable by that presenter across either launch route.
            if os.geteuid()==0:
                owner=(folder/'control/ready.json').stat()
                os.fchown(stream.fileno(),owner.st_uid,owner.st_gid)
        temporary.replace(request)
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
    return True

def route_button(button,data=None):
    """Common keyboard/IR/TCP helper path; an inactive app consumes nothing."""
    if sys.platform!='linux':return False
    from android_surface import route_button as android_button
    if android_button(button,data):return True
    from netflix_app import route_button as netflix_button
    if netflix_button(button,data):return True
    folder=Path(data or data_root())/'youtube'
    if not (folder/'control/active').is_file() or not viewer_ready(data):return False
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as client:
            client.settimeout(.1);client.sendto(button.encode('ascii'),str(folder/'input.sock'))
        return True
    except (OSError,UnicodeError):return False

class Surface:
    def __init__(self,data=None,report=print,mute=False,*,application='youtube',package=None,magic=b'OTYT'):
        self.application=application;self.magic=magic
        self.install=package.INSTALL if package else INSTALL
        self.available=package.available if package else available
        self.command=package.command if package else lambda:[str(INSTALL/'youtube-tv')]
        self.env_prefix='OPENTIVO_'+application.upper()
        self.folder=Path(data or data_root())/application;self.folder.mkdir(mode=0o700,exist_ok=True)
        import fcntl
        self.owner=(self.folder/'viewer.lock').open('a+b')
        try:fcntl.flock(self.owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:self.owner.close();raise
        self.report=report;self.mute=mute;self.process=None;self.stream=None;self.control=None;self.stopping=False
        self.frames=queue.Queue(maxsize=1);self.pixels=None;self.size=None;self.generation=0
        self.frame_lock=threading.Lock()
        self.received=0;self.consumed=0;self.replaced=0;self.arrivals=collections.deque(maxlen=360)
        self.native=[];self.control_folder=self.folder/'control';self.control_folder.mkdir(mode=0o700,exist_ok=True)
        self.marker=self.control_folder/'active';self.launch=self.folder/'launch'
        self.ready=self.control_folder/'ready.json'
        self.transition=self.control_folder/'native-transition';self.transition_seen=b'';self.runtime_seen=b''
        self.launch.unlink(missing_ok=True);self.marker.unlink(missing_ok=True)
        self.address=self.folder/'input.sock';self.address.unlink(missing_ok=True)
        self.control=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
        self.control.bind(str(self.address));self.address.chmod(0o600);self.control.setblocking(False)
        self.ready.write_text(json.dumps({'protocol':1,'pid':os.getpid(),'start':process_start(os.getpid())}))
        self.ready.chmod(0o600)
        self.last_active=False

    @property
    def active(self):return self.stopping or self.process is not None and self.process.poll() is None

    def launch_due(self):
        if not self.launch.exists():return False
        try:return int(self.launch.read_text())<=time.time_ns()
        except (OSError,ValueError):return False

    def _read(self,stream,generation):
        def exact(length):
            result=bytearray()
            while len(result)<length:
                part=stream.recv(length-len(result))
                if not part:raise EOFError
                result.extend(part)
            return bytes(result)
        try:
            while generation==self.generation:
                magic,width,height,size=FRAME.unpack(exact(FRAME.size))
                if magic!=self.magic or (width,height)!=(1280,720) or size!=width*height*4:
                    raise ValueError('Invalid application frame')
                pixels=exact(size)
                with self.frame_lock:
                    if generation!=self.generation:break
                    self.received+=1;self.arrivals.append(time.monotonic())
                    try:self.frames.put_nowait((pixels,(width,height)))
                    except queue.Full:
                        try:self.frames.get_nowait();self.replaced+=1
                        except queue.Empty:pass
                        self.frames.put_nowait((pixels,(width,height)))
        except (OSError,EOFError,ValueError):pass
        finally:stream.close()

    def start(self):
        if self.active:return True
        if not self.available():self.report(self.application+' runtime is not prepared');return False
        self.stop();self.native.clear();self.generation+=1
        profile=self.folder/'profile';profile.mkdir(mode=0o700,exist_ok=True)
        self.transition_seen=self._read_state(self.transition)
        self.runtime_seen=self._read_state(self.folder.parent/'viewer-session.json')
        parent,child=socket.socketpair();child.set_inheritable(True)
        environment=os.environ.copy();environment[self.env_prefix+'_FRAME_FD']=str(child.fileno())
        environment[self.env_prefix+'_PROFILE']=str(profile)
        environment[self.env_prefix+'_MUTED']='1' if self.mute else '0'
        environment[self.env_prefix+'_METRICS']=str(self.folder/'video-metrics.json')
        environment[self.env_prefix+'_INPUT_GENERATION']=str(self.generation)
        (self.folder/'keyboard-focus.json').unlink(missing_ok=True)
        (self.folder/'video-metrics.json').unlink(missing_ok=True)
        self.received=0;self.consumed=0;self.replaced=0;self.arrivals.clear()
        try:
            with (self.folder/'application.log').open('wb') as log:
                self.process=subprocess.Popen([sys.executable,str(Path(__file__).with_name('youtube_child.py')),
                    *self.command(),'--disable-gpu-shader-disk-cache'],
                    cwd=self.install,env=environment,stdin=subprocess.PIPE,stdout=log,stderr=log,
                    pass_fds=(child.fileno(),),start_new_session=True)
            self.stream=parent;child.close()
            self.marker.write_text(str(self.process.pid)+'\n');self.marker.chmod(0o600)
            threading.Thread(target=self._read,args=(parent,self.generation),daemon=True,name=self.application+' offscreen frames').start()
            self.report(self.application+' started in TiVo presentation');return True
        except OSError:
            child.close();parent.close();self.stop();raise

    def stop(self):
        process=self.process;self.stopping=process is not None;self.process=None
        with self.frame_lock:self.generation+=1
        detached=self.owned_processes() if process else []
        if process:
            if process.poll() is None and process.stdin:
                try:
                    process.stdin.write(b'{"action":"quit"}\n');process.stdin.flush()
                    process.wait(timeout=.5)
                except (OSError,subprocess.TimeoutExpired):pass
            try:os.killpg(process.pid,signal.SIGTERM)
            except ProcessLookupError:pass
            try:process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                process.wait(timeout=2)
            if process.stdin:process.stdin.close()
        # Chromium's crash reporter may detach itself into another process
        # group. Match only this installed runtime and this private profile,
        # validating start times so unrelated/reused PIDs are never signalled.
        for pid,started in detached:
            if process_start(pid)==started:
                try:os.kill(pid,signal.SIGTERM)
                except ProcessLookupError:pass
        deadline=time.monotonic()+.5
        while time.monotonic()<deadline and any(process_start(pid)==started for pid,started in detached):time.sleep(.02)
        for pid,started in detached:
            if process_start(pid)==started:
                try:os.kill(pid,signal.SIGKILL)
                except ProcessLookupError:pass
        self.marker.unlink(missing_ok=True);self.stopping=False
        if self.stream:
            try:self.stream.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            self.stream.close();self.stream=None
        self.pixels=None;self.size=None
        while True:
            try:self.frames.get_nowait()
            except queue.Empty:break

    def owned_processes(self):
        result=[];profile=os.fsencode(self.folder/'profile')
        for node in Path('/proc').iterdir():
            if not node.name.isdigit():continue
            try:
                if node.stat().st_uid!=os.getuid():continue
                executable=(node/'exe').resolve()
                if not executable.is_relative_to(self.install):continue
                arguments=(node/'cmdline').read_bytes()
                if profile not in arguments:continue
                started=process_start(int(node.name))
                if started is not None:result.append((int(node.name),started))
            except (OSError,RuntimeError):continue
        return result

    def button(self,key):
        if not self.active:return False
        # Remote Display and the Desktop remote send EXIT for their Back button.
        if self.application=='youtube' and key=='EXIT':key='BACK'
        if key in DESTINATIONS:
            self.stop()
            # The URI task has already returned to its original native page;
            # use the requested destination directly after all app processes
            # stop, without an intermediate player transition.
            destination='TIVO' if key=='EXIT' else key
            if self.application=='youtube' and destination=='TIVO':destination='HOME'
            self.native.append((time.monotonic(),destination))
            return True
        actions={'THUMBSUP':'like','THUMBSDOWN':'dislike','SLOW':'slow','INFO':'description',
                 'SUBTITLE':'subtitles','SUBTITLES':'subtitles','CC':'subtitles','TEXT':'comments','ADVANCE':'advance'}
        if self.application=='youtube' and key in actions:
            request={'action':actions[key]}
            if key=='ADVANCE':request['seconds']=SEEK['ADVANCE']
        elif key in ('PLAY','PAUSE'):
            request={'action':'play' if key=='PLAY' else 'toggle'}
        elif key in SEEK:request={'action':'seek','seconds':SEEK[key]}
        elif key=='FPSTOP':request={'action':'stop'}
        elif key.startswith('NUM') and len(key)==4 and key[-1].isdigit():request={'action':'key','key':key[-1]}
        elif key in KEYS:request={'action':'key','key':KEYS[key]}
        else:return True
        try:self.process.stdin.write(json.dumps(request).encode()+b'\n');self.process.stdin.flush()
        except (OSError,BrokenPipeError):self.stop()
        return True

    def open_video(self,identity):
        """TV deep link, restricted to a YouTube video identifier."""
        if not self.active or not re.fullmatch(r'[A-Za-z0-9_-]{11}',identity):return False
        try:
            self.process.stdin.write(json.dumps({'action':'video','id':identity}).encode()+b'\n')
            self.process.stdin.flush();return True
        except (OSError,BrokenPipeError):self.stop();return False

    def stats(self):
        with self.frame_lock:
            arrivals=list(self.arrivals);received=self.received
            consumed=self.consumed;replaced=self.replaced;queued=self.frames.qsize()
        try:video=json.loads((self.folder/'video-metrics.json').read_text())
        except (OSError,ValueError):video=None
        now=time.monotonic();arrivals=[stamp for stamp in arrivals if stamp>=now-3]
        return {'received_frames':received,'consumed_frames':consumed,'receiver_replaced_frames':replaced,
            'queued_frames':queued,'receiver_metric_monotonic':now,'captured_fps':
            (len(arrivals)-1)/(arrivals[-1]-arrivals[0]) if len(arrivals)>1 and arrivals[-1]>arrivals[0] and now-arrivals[-1]<.25 else 0,
            'video':video}

    def update(self):
        changed=False
        if self.launch_due():
            self.launch.unlink(missing_ok=True)
            try:self.start()
            except OSError as error:self.report(self.application+' start failed: '+type(error).__name__)
        if self.process and not self.active:self.stop()
        if self.active:
            transition=self._read_state(self.transition)
            runtime=self._read_state(self.folder.parent/'viewer-session.json')
            if transition!=self.transition_seen or runtime!=self.runtime_seen:
                self.stop();self.native.clear();self.report(self.application+' exited for native TiVo transition')
        while True:
            try:key=self.control.recv(100).decode('ascii')
            except BlockingIOError:break
            except UnicodeError:continue
            self.button(key)
        with self.frame_lock:
            try:self.pixels,self.size=self.frames.get_nowait();self.consumed+=1;changed=True
            except queue.Empty:pass
        if self.active!=self.last_active:changed=True;self.last_active=self.active
        return changed

    @staticmethod
    def _read_state(path):
        try:return path.read_bytes()[:16384]
        except OSError:return b''

    def native_buttons(self):
        now=time.monotonic();ready=[key for at,key in self.native if at<=now]
        self.native=[(at,key) for at,key in self.native if at>now];return ready

    def close(self):
        self.stop()
        if self.control:self.control.close();self.control=None
        self.address.unlink(missing_ok=True)
        self.ready.unlink(missing_ok=True)
        self.owner.close()

def ui_elements(area):
    from builtin_visibility import visible
    if not visible("youtube"):return []
    # Encore caches these installed-provider rows during startup, before SDL
    # may have published its live input socket. A transient presenter state
    # must not remove the installed app from Apps and My Shows until reboot.
    # request_start still verifies the live presenter before launching.
    if updating() or not available():return []
    if area not in AREAS:return []
    app_area=area in ('appsMenu','showcasesAndAppsRightPaneOptions')
    art,width,height=('wordmark-normal-112.png',112,25) if app_area else ('icon-32.png',32,32)
    return [{'type':'uiElement','uiElementId':'tivo:ue.'+AREAS[area],'displayName':'YouTube',
        'displayRank':1000,'displayArea':area,'buttonType':'simpleRotatingAd',
        'image':[{'type':'image','imageUrl':'http://10.0.2.2:11408/app/youtube/'+art,
                  'imageType':kind,'width':width,'height':height}
                 for kind in ('gridIconProvider','jumpToIcon','partnerSourceLogo')],
        'action':{'type':'uiNavigateAction','uri':'opentivo:youtube'}}]

def icon_png():
    """Bound the supplied package artwork to the native menu icon slot."""
    from PIL import Image
    with Image.open(INSTALL/'youtube.png') as original:
        icon=original.convert('RGBA');icon.thumbnail((32,32),Image.Resampling.LANCZOS)
        output=io.BytesIO();icon.save(output,format='PNG');return output.getvalue()

def wordmark_png(focused=False):
    """Keep the user's supplied logo shape and alpha, with native row contrast."""
    from PIL import Image
    source=Path(__file__).resolve().parents[1]/'resources/youtube-wordmark.png'
    with Image.open(source) as original:
        art=original.convert('RGBA')
        # Only the dark lettering changes. Preserve the red play mark and its
        # white triangle, including their original antialiased transparency.
        lettering=(255,255,255) if focused else (242,242,242)
        art.putdata([(*lettering,a) if max(r,g,b)<100 else (r,g,b,a)
                     for r,g,b,a in art.getdata()])
        art.thumbnail((112,25),Image.Resampling.LANCZOS)
        output=io.BytesIO();art.save(output,format='PNG');return output.getvalue()

def ui_request(request):
    if request.get('displayArea') in AREAS:return True
    wanted=request.get('uiElementId') or []
    if isinstance(wanted,str):wanted=[wanted]
    return bool(wanted) and set(wanted)<={'tivo:ue.'+n for n in AREAS.values()}

def ui_reply(request):
    area=request.get('displayArea')
    if area:return ui_elements(area)
    wanted=request.get('uiElementId') or []
    if isinstance(wanted,str):wanted=[wanted]
    return [row for key in AREAS for row in ui_elements(key) if row['uiElementId'] in wanted]
