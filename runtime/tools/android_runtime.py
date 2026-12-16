"""Owned Waydroid integration. Importing this module starts no services.

Android images, APKs, native bridges, DRM implementations and account state
belong to the device. None is a runtime-source or factory-media resource.
"""
import configparser,contextlib,errno,json,os,shutil,signal,socket as sockets,stat,subprocess,tempfile,time,sys
from pathlib import Path,PurePosixPath

INSTALL=Path(__file__).resolve().parents[1]
SOCKET='opentivo-android'
SIZE=(1280,720)
IMAGE_DIRS=(Path('/var/lib/waydroid/images'),Path('/etc/waydroid-extra/images'))
LXC='/var/lib/waydroid/lxc'

def images_present(config=Path('/var/lib/waydroid/waydroid.cfg')):
    """Recognize only initialized standard or explicitly supported image roots."""
    config=Path(config)
    try:
        if config.is_symlink() or not config.is_file() or config.stat().st_size>65536:return False
        with config.open('rb') as stream:raw=stream.read(65537)
        if len(raw)>65536:return False
        values=configparser.ConfigParser(interpolation=None)
        values.read_string(raw.decode('utf-8-sig'))
        if not values.has_section('waydroid'):return False
        path=Path(values.get('waydroid','images_path',fallback=str(IMAGE_DIRS[0])))
        if path not in IMAGE_DIRS:return False
        # A symlink at any parent would turn an approved spelling into an
        # unrelated image tree. Never follow one or alter an existing runtime.
        if any(part.is_symlink() for part in (path,*path.parents)):return False
        for name in ('system.img','vendor.img'):
            image=path/name
            if image.is_symlink() or not image.is_file() or image.stat().st_size==0:return False
        return True
    except (OSError,ValueError,UnicodeError,configparser.Error):return False

def identity():
    # The appliance session's real login account, not a remote API parameter.
    import pwd
    from debian_config import host_settings
    try:
        name=host_settings().get('user')
        if not isinstance(name,str) or not name or len(name)>255 or '\0' in name:
            raise ValueError('Invalid appliance account')
        user=pwd.getpwnam(name)
        if user.pw_uid<=0 or not PurePosixPath(user.pw_dir).is_absolute():
            raise ValueError('Android needs the appliance login account')
    except (OSError,ValueError,KeyError,TypeError,AttributeError) as error:
        raise RuntimeError('The configured appliance login account is unavailable') from error
    return user,Path('/run/user')/str(user.pw_uid)

def user_command(arguments):
    user,runtime=identity()
    pulse=os.environ.get('OPENTIVO_ANDROID_PULSE_RUNTIME_PATH',str(runtime/'pulse'))
    if not PurePosixPath(pulse).is_absolute() or len(pulse)>4096 or '\0' in pulse:
        raise ValueError('Invalid Android audio runtime path')
    values=['env','XDG_RUNTIME_DIR='+str(runtime),'DBUS_SESSION_BUS_ADDRESS=unix:path='+str(runtime/'bus'),
            'WAYLAND_DISPLAY='+SOCKET,'PULSE_RUNTIME_PATH='+pulse,'HOME='+user.pw_dir,*map(str,arguments)]
    if os.geteuid()==user.pw_uid:return values
    if os.geteuid()!=0:raise RuntimeError('Android requires the appliance session account')
    return ['runuser','-u',user.pw_name,'--',*values]

def run(arguments,timeout=20):
    if len(arguments)<2 or arguments[0]!='waydroid':raise ValueError('Invalid Android command')
    if arguments[1:3]==['app','install']:
        if len(arguments)!=4:raise ValueError('Choose one standalone Android TV APK')
        from android_install import install
        return install(arguments[3],timeout=timeout)
    if arguments[1:3]==['app','remove']:
        if len(arguments)!=4:raise ValueError('Choose one registered Android TV app')
        from android_install import uninstall
        return uninstall(arguments[3],timeout=timeout)
    command=arguments if arguments[1] in ('shell','container') else user_command(arguments)
    result=subprocess.run(command,capture_output=True,text=True,timeout=timeout)
    if result.returncode:raise RuntimeError('Android operation failed')
    return result.stdout

def available():
    if sys.platform!='linux':return False
    return all(shutil.which(name) for name in ('waydroid','weston','gst-launch-1.0','pw-dump')) and \
        images_present()

def command():return ['/usr/bin/python3',str(INSTALL/'tools/android_child.py')]

def service_unit():
    return (INSTALL/'packaging/debian/opentivo-android.service').read_text()

def presenter_service_unit():
    return (INSTALL/'packaging/debian/opentivo-android-presenter.service').read_text()

def compositor_command(config):
    return user_command(['weston','--backend=pipewire','--renderer=gl',
        '--shell=desktop-shell.so','--socket='+SOCKET,'--width=1280','--height=720',
        '--idle-time=0','--config='+str(config)])

def compositor_config():
    # Weston14 kiosk-shell crashed while moving a Waydroid view between
    # layers. Keep the supported desktop shell on our PipeWire-only output;
    # its client paints a black background and creates no panel/launchers.
    return ('[core]\nidle-time=0\nrequire-input=false\n'
        '[shell]\npanel-position=none\nbackground-color=0xff000000\n'
        'locking=false\nanimation=none\nclose-animation=none\n'
        'startup-animation=none\nfocus-animation=none\nbinding-modifier=none\n'
        'allow-zap=false\nnum-workspaces=1\n')

def check_compositor_socket(path,uid):
    """Reject live/foreign endpoints; let libwayland reclaim proven staleness.

    We never unlink a socket or lock file. Weston uses the explicit fixed name
    and libwayland's exclusive lock, so a competing compositor makes it fail.
    """
    path=Path(path)
    if not path.is_absolute() or path.name!=SOCKET:raise ValueError('Invalid Android compositor socket')
    parent=path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=uid or parent.st_mode&0o022:
        raise RuntimeError('Android compositor runtime directory is not private')
    def check_lock():
        try:lock=path.with_name(path.name+'.lock').lstat()
        except FileNotFoundError:return
        if not stat.S_ISREG(lock.st_mode) or lock.st_uid!=uid:
            raise RuntimeError('Android compositor lock belongs to another owner')
    check_lock()
    try:before=path.lstat()
    except FileNotFoundError:return 'missing'
    if not stat.S_ISSOCK(before.st_mode) or before.st_uid!=uid:
        raise RuntimeError('Android compositor path is not an owned socket')
    with sockets.socket(sockets.AF_UNIX,sockets.SOCK_STREAM) as probe:
        probe.settimeout(.1)
        try:probe.connect(str(path))
        except OSError as error:
            if error.errno not in (errno.ECONNREFUSED,errno.ENOENT):
                raise RuntimeError('Android compositor socket may still be active') from error
        else:raise RuntimeError('Android compositor socket is already owned')
    check_lock()
    try:after=path.lstat()
    except FileNotFoundError:return 'missing'
    if (not stat.S_ISSOCK(after.st_mode) or after.st_uid!=uid or
        (after.st_dev,after.st_ino)!=(before.st_dev,before.st_ino)):
        raise RuntimeError('Android compositor socket changed during its ownership check')
    return 'stale'

def pipewire_node(group,runner=subprocess.run):
    result=runner(user_command(['pw-dump']),capture_output=True,text=True,timeout=5)
    if result.returncode:raise RuntimeError('Android display server is not available')
    nodes=json.loads(result.stdout)
    if not isinstance(nodes,list):raise RuntimeError('Android display server returned invalid nodes')
    owned=set()
    for row in nodes:
        props=row.get('info',{}).get('props',{})
        if row.get('type')!='PipeWire:Interface:Client' or props.get('application.process.binary')!='weston':continue
        try:
            if os.getpgid(int(props['application.process.id']))==group:owned.add(row['id'])
        except (KeyError,ValueError,TypeError,OSError):pass
    matches=[row for row in nodes if row.get('type')=='PipeWire:Interface:Node' and
        row.get('info',{}).get('props',{}).get('node.name')=='weston.pipewire' and
        row.get('info',{}).get('props',{}).get('client.id') in owned]
    if len(matches)!=1:raise RuntimeError('Android compositor output is not ready')
    return str(matches[0]['info']['props']['object.serial'])

def capabilities(data=None,*,timeout=5):
    from android_apps import capabilities as probe
    result=probe(lambda arguments:run(arguments,timeout=timeout))
    if result.get('container_frozen'):
        # Dormant Android has no property-service work. Reuse only the ABI,
        # bridge and SDK observed by our still-live session owner at startup.
        cached=session_state(data)
        if cached:
            abis=cached.get('runtime_abis',[])
            if isinstance(abis,list) and len(abis)<=16 and all(isinstance(value,str) and len(value)<=32 for value in abis):
                result['runtime_abis']=abis
            result['native_bridge']=cached.get('native_bridge') is True
            sdk=cached.get('sdk','')
            if isinstance(sdk,(str,int)) and str(sdk).isdecimal():result['sdk']=str(sdk)
    result.update(presentation_installed=available(),
        images_present=images_present())
    return result

def owned_session_token(data=None):
    state=session_state(data)
    return (state['pid'],state['start']) if state else None

def lxc_info(flag,*,timeout=2):
    if flag not in ('-sH','-pH'):raise ValueError('Invalid Android container query')
    result=subprocess.run(['lxc-info','-P',str(LXC),'-n','waydroid',flag],
        capture_output=True,text=True,timeout=timeout)
    if result.returncode:raise RuntimeError('Android container state is unavailable')
    return result.stdout.strip()

def container_state(*,timeout=2):
    state=lxc_info('-sH',timeout=timeout)
    if state not in ('STOPPED','RUNNING','FROZEN'):raise RuntimeError('Android container is transitioning')
    return state

def container_identity(*,timeout=2):
    from youtube_app import process_start
    raw=lxc_info('-pH',timeout=timeout)
    if not raw.isascii() or not raw.isdecimal() or int(raw)<=0:return None
    pid=int(raw);started=process_start(pid)
    return (pid,started) if started is not None else None

def set_container_frozen(frozen,expected_container,*,timeout=8):
    """Use bounded LXC clients; Waydroid's D-Bus freeze can spin forever."""
    command=['lxc-freeze' if frozen else 'lxc-unfreeze','-P',str(LXC),'-n','waydroid']
    deadline=time.monotonic()+timeout
    def remaining():
        value=deadline-time.monotonic()
        if value<=0:raise subprocess.TimeoutExpired(command,timeout)
        return min(value,2)
    if expected_container is None or container_identity(timeout=remaining())!=expected_container:return False
    desired='FROZEN' if frozen else 'RUNNING'
    if container_state(timeout=remaining())!=desired:
        result=subprocess.run(command,capture_output=True,text=True,timeout=max(.01,deadline-time.monotonic()))
        if result.returncode:raise RuntimeError('Android container suspension failed')
    while True:
        if container_identity(timeout=remaining())!=expected_container:return False
        if container_state(timeout=remaining())==desired:return True
        time.sleep(min(.05,remaining()))

def stop_owned_session(data,token):
    """A failed idle suspension must not leave our Android worker running."""
    if owned_session_token(data)!=token:return False
    from android_apps import data_root
    (Path(data or data_root())/'android/session.json').unlink(missing_ok=True)
    try:os.kill(token[0],signal.SIGTERM)
    except ProcessLookupError:pass
    return True

def unfreeze_session(data=None,*,expected_session=None):
    """Resume only the session named by our still-live private ownership marker."""
    token=owned_session_token(data)
    if token is None or expected_session is not None and token!=expected_session:return False
    state=session_state(data)
    container=tuple(state.get('container',())) if state else None
    try:
        if set_container_frozen(False,container) and owned_session_token(data)==token:return True
        stop_owned_session(data,token)
        return False
    except (OSError,RuntimeError,subprocess.TimeoutExpired):
        stop_owned_session(data,token)
        raise

def freeze_session(data=None,*,expected_session=None):
    token=owned_session_token(data)
    if token is None or expected_session is not None and token!=expected_session:return False
    state=session_state(data)
    container=tuple(state.get('container',())) if state else None
    try:
        if set_container_frozen(True,container):return True
        stop_owned_session(data,token)
        return False
    except (OSError,RuntimeError,subprocess.TimeoutExpired):
        stop_owned_session(data,token)
        raise

@contextlib.contextmanager
def package_operation(data=None):
    """Wake dormant owned Android only for a serialized install/removal.

    Controller holds the registry transaction lock while this is active;
    app launch takes the same lock before unfreezing and launching.
    """
    token=owned_session_token(data)
    if token is None:raise RuntimeError('An owned Android session is required')
    dormant=container_state()=='FROZEN'
    if dormant and not unfreeze_session(data,expected_session=token):
        raise RuntimeError('Android session changed before package operation')
    try:yield
    finally:
        if dormant:freeze_session(data,expected_session=token)

def boot_complete(*,timeout=3):
    return run(['waydroid','prop','get','sys.boot_completed'],timeout=timeout).strip()=='1'

def prepare_surface(application,data=None,*,expected_session=None):
    """Map the single full Android surface, then launch the inspected app.

    App-only active_apps did not create a visible surface on this ATV build.
    Waydroid selects its full surface without expanding Android status bars.
    """
    from android_apps import PACKAGE
    if not isinstance(application,str) or application!='Waydroid' and not PACKAGE.fullmatch(application):
        raise ValueError('Invalid Android presentation target')
    token=owned_session_token(data)
    if token is None or expected_session is not None and token!=expected_session:
        raise RuntimeError('Owned Android session changed before presentation')
    state=session_state(data);container=tuple(state.get('container',())) if state else None
    def owned():
        if owned_session_token(data)!=token or not container or container_identity()!=container:
            raise RuntimeError('Owned Android container changed before presentation')
    owned()
    if container_state()!='RUNNING':raise RuntimeError('Android presentation requires a running container')
    mode=run(['waydroid','prop','get','persist.waydroid.multi_windows'],timeout=5).strip();owned()
    if mode!='false':raise RuntimeError('Android full-screen presentation is not configured')
    target='Waydroid'
    run(['waydroid','prop','set','waydroid.active_apps',target],timeout=5);owned()
    observed=run(['waydroid','prop','get','waydroid.active_apps'],timeout=5).strip();owned()
    if observed!=target:raise RuntimeError('Android did not confirm the presentation target')
    return token

def open_setup(data=None,*,expected_session=None):
    """Show Android's real HOME/setup flow only on explicit Settings request.

    No provisioning flag, account, terms or provider-consent state is changed.
    Remote HOME still leaves this surface for the original TiVo destination.
    """
    token=owned_session_token(data)
    if token is None or expected_session is not None and token!=expected_session:
        raise RuntimeError('Owned Android session changed before setup')
    state=session_state(data);container=tuple(state.get('container',())) if state else None
    if not container or container_identity()!=container or container_state()!='RUNNING':
        raise RuntimeError('Owned Android container is unavailable for setup')
    prepare_surface('Waydroid',data,expected_session=token)
    result=run(['waydroid','shell','--','am','start','--user','0','-W',
        '-a','android.intent.action.MAIN','-c','android.intent.category.HOME'],timeout=15)
    import re
    if (owned_session_token(data)!=token or container_identity()!=container or
        not re.search(r'^Status:\s*ok\s*$',result,re.MULTILINE)):
        raise RuntimeError('Android setup screen did not open')

def enter_dormancy(expected_container,*,timeout=8):
    """Startup must establish idle suspension before publishing readiness."""
    if not set_container_frozen(True,expected_container,timeout=timeout):
        raise RuntimeError('Android did not enter its dormant state')

def stop_container(expected_container,*,timeout=5):
    """Reap only the exact container initialized by this session owner."""
    if expected_container is None or container_identity()!=expected_container:return False
    command=['lxc-stop','-P',str(LXC),'-n','waydroid','-k']
    result=subprocess.run(command,capture_output=True,text=True,timeout=timeout)
    if result.returncode:raise RuntimeError('Owned Android container could not stop')
    return True

def session_state(data=None):
    from android_apps import data_root
    from youtube_app import process_start
    path=Path(data or data_root())/'android/session.json'
    try:
        if path.is_symlink() or path.stat().st_size>65536:return None
        value=json.loads(path.read_text())
        if not isinstance(value,dict) or not isinstance(value.get('pid'),int) or value['pid']<=0:return None
        started=process_start(value['pid'])
        if started is None or value.get('start')!=started:return None
        if not str(value['node']).isdecimal():return None
        if value.get('size')!=list(SIZE):return None
        return value
    except (OSError,ValueError,KeyError,TypeError):return None

def start_session(timeout=140,data=None):
    if session_state(data):return
    subprocess.run(['systemctl','start','opentivo-android.service'],check=True,timeout=15)
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if session_state(data):return
        time.sleep(.5)
    raise RuntimeError('Android did not finish starting; check Android support status')

def stop_session():
    subprocess.run(['systemctl','stop','opentivo-android.service'],check=True,timeout=30)

def stop_package(package,data=None,*,expected_session=None,freeze=True):
    """Stop a managed app only while the same owned session remains live."""
    from android_apps import PACKAGE
    if not isinstance(package,str) or not PACKAGE.fullmatch(package):return False
    current=session_state(data)
    if current is None:return False
    if expected_session is not None and (current['pid'],current['start'])!=expected_session:return False
    try:run(['waydroid','shell','--','am','force-stop',package],timeout=3)
    finally:
        # A failed force-stop must still suspend dormant Android. Re-check
        # the token so a replacement session is never frozen by old cleanup.
        if freeze:freeze_session(data,expected_session=(current['pid'],current['start']))
    return True
