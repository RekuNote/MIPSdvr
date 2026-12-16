"""Android frames and controls through the existing single-owner app surface."""
import json,os,socket,stat,subprocess,time,threading
from pathlib import Path
import android_runtime as runtime
from android_apps import Registry,PACKAGE,DESTINATIONS,data_root
from youtube_app import Surface as BaseSurface,process_start

def viewer_ready(data=None):
    folder=Path(data or data_root())/'android'
    from android_access import production,folder as public_folder
    if production(folder.parent):folder=public_folder(folder.parent)
    try:
        state=json.loads((folder/'control/ready.json').read_text())
        started=process_start(state['pid'])
        return state['protocol']==1 and started is not None and state['start']==started and \
            stat.S_ISSOCK((folder/('requests.sock' if production(folder.parent) else 'input.sock')).stat().st_mode)
    except (OSError,ValueError,KeyError,TypeError):return False

def request_start(package,data=None):
    if not isinstance(package,str) or not PACKAGE.fullmatch(package):return False
    return _request({'package':package},data)

def request_setup(data=None):
    return _request({'setup':True},data)

def _request(value,data=None):
    from usb_update_state import active
    if active() or not runtime.available() or not viewer_ready(data):return False
    registry=Registry(data)
    if not registry.enabled or 'package' in value and value['package'] not in registry.read()['apps']:return False
    from android_access import production
    if production(registry.folder.parent):return _service_request(dict(value,action='launch'),data)
    path=registry.folder/'launch';temporary=path.with_suffix('.new')
    temporary.write_text(json.dumps(dict(value,not_before=time.time_ns()+650_000_000)))
    temporary.chmod(0o600);temporary.replace(path);return True

def route_button(button,data=None):
    folder=Path(data or data_root())/'android'
    from android_access import production,folder as public_folder
    if production(folder.parent):
        public=public_folder(folder.parent)
        if not (public/'control/active').is_file() or not viewer_ready(data):return False
        return _service_request({'action':'button','key':button},data)
    if not (folder/'control/active').is_file() or not viewer_ready(data):return False
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as client:
            client.settimeout(.1)
            client.sendto(button.encode('ascii'),str(folder/'input.sock'))
        return True
    except (OSError,UnicodeError):return False

def _service_request(value,data):
    from android_access import folder
    raw=json.dumps(value).encode()
    if len(raw)>4096:return False
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as client:
            client.settimeout(.1);client.sendto(raw,str(folder(data or data_root())/'requests.sock'))
        return True
    except OSError:return False

class ActiveSurface(BaseSurface):
    def __init__(self,data=None,report=print,mute=False):
        self.package=None;self.setup=False;self.session_token=None;self.launch_received=0
        super().__init__(data,report,mute,application='android',package=runtime,magic=b'OTAD')

    def start(self,package=None,*,setup=False):
        if not self.available() or not setup and (not package or not PACKAGE.fullmatch(package)):return False
        registry=Registry(self.folder.parent)
        if not registry.enabled or not setup and package not in registry.read()['apps']:return False
        self.stop();self.package=None if setup else package;self.setup=setup;self.native.clear();self.generation+=1
        self.launch_received=self.received
        state=runtime.session_state(self.folder.parent)
        self.session_token=(state['pid'],state['start']) if state else None
        self.transition_seen=self._read_state(self.transition)
        self.runtime_seen=self._read_state(self.folder.parent/'viewer-session.json')
        parent,child=socket.socketpair();child.set_inheritable(True)
        environment=os.environ.copy();environment['OPENTIVO_ANDROID_FRAME_FD']=str(child.fileno())
        environment['OPENTE3_TRANSLATION_DATA']=str(self.folder.parent)
        try:
            with (self.folder/'application.log').open('wb') as log:
                os.fchmod(log.fileno(),0o600)
                self.process=subprocess.Popen([*runtime.command(),'--setup' if setup else package],stdin=subprocess.PIPE,stdout=log,stderr=log,
                    env=environment,pass_fds=(child.fileno(),),start_new_session=True)
            self.stream=parent;child.close()
            self.marker.write_text(str(self.process.pid)+'\n');self.marker.chmod(0o600)
            threading.Thread(target=self._read,args=(parent,self.generation),daemon=True,name='Android completed frames').start()
            return True
        except OSError:
            child.close();parent.close();self.stop();return False

    def launch_due(self):
        try:
            if self.launch.is_symlink() or self.launch.stat().st_size>4096:return False
            value=json.loads(self.launch.read_text())
            target=isinstance(value,dict) and (value.get('setup') is True and 'package' not in value or
                isinstance(value.get('package'),str) and 'setup' not in value and PACKAGE.fullmatch(value['package']) is not None)
            return target and type(value.get('not_before')) is int and value['not_before']<=time.time_ns()
        except (OSError,ValueError,TypeError):return False

    def update(self):
        if self.launch.exists():
            try:
                value=json.loads(self.launch.read_text())
                if self.launch_due():self.launch.unlink();self.start(value.get('package'),setup=value.get('setup') is True)
            except (OSError,ValueError,KeyError,TypeError):self.launch.unlink(missing_ok=True)
        # The original launching task can finish its native transition after
        # the child starts. It is not an exit from the Android picture, which
        # has not arrived yet. Explicit TiVo/My Shows buttons still stop it.
        if self.active and self.received==self.launch_received:self.transition_seen=self._read_state(self.transition)
        return super().update()

    def owned_processes(self):return [] # The frame worker's group; never scan/kill other Waydroid sessions.

    def stop(self):
        package=self.package;self.package=None;setup=self.setup;self.setup=False
        session_token=self.session_token;self.session_token=None
        if (package or setup) and session_token is None:session_token=runtime.owned_session_token(self.folder.parent)
        super().stop()
        stopped_generation=self.generation
        if (package or setup) and session_token:
            # Normal worker cleanup handles the app. A killed worker still
            # needs a fallback, without making the SDL/native return wait for
            # Android shell/container operations. The shared registry lock
            # prevents this cleanup racing a new managed app launch.
            def cleanup():
                with Registry(self.folder.parent).locked():
                    if self.generation!=stopped_generation:return
                    try:
                        pid=int(self.marker.read_text())
                        if process_start(pid) is not None:return
                    except (OSError,ValueError):pass
                    try:
                        if setup:runtime.freeze_session(self.folder.parent,expected_session=session_token)
                        else:runtime.stop_package(package,self.folder.parent,expected_session=session_token)
                    except (OSError,RuntimeError,subprocess.TimeoutExpired):pass
            threading.Thread(target=cleanup,daemon=True,name='Android owned app cleanup').start()

    def send(self,value):
        if not self.active:return False
        try:self.process.stdin.write(json.dumps(value).encode()+b'\n');self.process.stdin.flush();return True
        except (OSError,BrokenPipeError):self.stop();return True

    def button(self,key):
        if not self.active:return False
        if key in DESTINATIONS:
            # An already queued delayed launch must not reopen Android after
            # this explicit exit. A later new request remains a valid launch.
            self.launch.unlink(missing_ok=True)
            self.stop();self.native.append((time.monotonic(),'HOME' if key in ('TIVO','EXIT') else key));return True
        if key.startswith('NUM') and len(key)==4:key=key[-1]
        if key=='PAUSE':key='PLAYPAUSE'
        self.send({'action':'button','key':key});return True

    def text(self,value):return self.send({'action':'text','text':value})


class Surface:
    """Keep a disabled Android feature free of sockets, workers and services.

    The viewer watches only the opt-in marker once a second until enabled.
    Actual control ownership is acquired lazily and released on disable.
    """
    application='android'
    def __new__(cls,data=None,report=print,mute=False,*,factory=ActiveSurface):
        from android_access import production
        if production(data or data_root()) and hasattr(os,'geteuid') and os.geteuid()!=0:
            from android_bridge import Surface as Bridge
            return Bridge(data or data_root(),report,mute)
        return super().__new__(cls)
    def __init__(self,data=None,report=print,mute=False,*,factory=ActiveSurface):
        self.data=Path(data or data_root());self.folder=self.data/'android'
        self.launch=self.folder/'launch';self._factory=factory
        self.report=report;self.mute=mute;self.delegate=None;self.epoch=0;self.next_probe=0

    @property
    def active(self):return bool(self.delegate and self.delegate.active)

    @property
    def generation(self):return self.epoch+(self.delegate.generation if self.delegate else 0)

    def __getattr__(self,name):
        if self.delegate is not None:return getattr(self.delegate,name)
        if name in ('pixels','size'):return None
        raise AttributeError(name)

    def update(self):
        now=time.monotonic();changed=False
        if now>=self.next_probe:
            self.next_probe=now+1
            try:enabled=Registry(self.data).enabled
            except (OSError,ValueError):enabled=False
            if enabled and self.delegate is None:
                self.delegate=self._factory(self.data,self.report,self.mute);self.epoch+=1;changed=True
            elif not enabled and self.delegate is not None:
                self.delegate.close();self.epoch+=self.delegate.generation+1;self.delegate=None;changed=True
        if self.delegate:changed=self.delegate.update() or changed
        return changed

    def launch_due(self):return bool(self.delegate and self.delegate.launch_due())
    def stop(self):
        if self.delegate:self.delegate.stop()
    def button(self,key):return self.delegate.button(key) if self.delegate else False
    def native_buttons(self):return self.delegate.native_buttons() if self.delegate else []
    def text(self,value):return self.delegate.text(value) if self.delegate else False
    def send(self,value):return self.delegate.send(value) if self.delegate else False
    def close(self):
        if self.delegate:self.delegate.close();self.delegate=None
