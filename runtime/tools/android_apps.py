"""Optional user-supplied Android TV packages; no runtime or APKs are bundled.

Importing this module starts nothing. The feature is off until explicitly
enabled. A provisioned, running Waydroid session is required for mutations.
Native TiVo launchpoints additionally need a working presentation adapter;
they remain hidden until its caller supplies presentation_ready=True.
"""
import argparse
import contextlib
import functools
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

ANDROID = '{http://schemas.android.com/apk/res/android}'
PACKAGE = re.compile(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+')
AREAS = ('appsMenu', 'showcasesAndAppsRightPaneOptions')
KEYS = {'UP':19, 'DOWN':20, 'LEFT':21, 'RIGHT':22, 'SELECT':23, 'ENTER':23,
        'BACK':4, 'CLEAR':4, 'PLAY':126, 'PAUSE':127, 'PLAYPAUSE':85, 'STOP':86,
        'FORWARD':90, 'REVERSE':89, 'REPLAY':88, 'ADVANCE':87, 'INFO':165,
        'CHANNELUP':166, 'CHANNELDOWN':167, 'BACKSPACE':67, 'TAB':61,
        'SUBTITLE':175, 'SUBTITLES':175, 'CC':175, 'FPSTOP':86}
DESTINATIONS = {'TIVO', 'HOME', 'NOWSHOWING', 'GUIDE', 'LIVETV', 'EXIT'}
INSTALL_CONFIRM_SECONDS=15
_registry_mutex=threading.RLock()
_registry_ownership=threading.local()


def data_root():
    from youtube_app import data_root as root
    return root()


def _chunk(data, offset, limit=None):
    limit = len(data) if limit is None else limit
    if offset + 8 > limit:
        raise ValueError('Truncated Android resource chunk')
    kind, header, size = struct.unpack_from('<HHI', data, offset)
    if header < 8 or size < header or offset + size > limit:
        raise ValueError('Invalid Android resource chunk')
    return kind, header, size


def _strings(data, start):
    kind, header, size = _chunk(data, start)
    if kind != 1 or header < 28:
        raise ValueError('Invalid Android string pool')
    count, _, flags, strings_start, _ = struct.unpack_from('<IIIII', data, start + 8)
    if count > 100000 or header + 4 * count > size:
        raise ValueError('Invalid Android string count')
    result = [];decoded_bytes=0
    def length(cursor, utf8):
        if cursor + (1 if utf8 else 2) > start + size:
            raise ValueError('Truncated Android string')
        first = data[cursor] if utf8 else struct.unpack_from('<H', data, cursor)[0]
        cursor += 1 if utf8 else 2
        mask = 0x80 if utf8 else 0x8000
        if first & mask:
            if cursor + (1 if utf8 else 2) > start + size:
                raise ValueError('Truncated Android string')
            second = data[cursor] if utf8 else struct.unpack_from('<H', data, cursor)[0]
            cursor += 1 if utf8 else 2
            first = ((first & (mask-1)) << (8 if utf8 else 16)) | second
        return first, cursor
    for index in range(count):
        offset = struct.unpack_from('<I', data, start + header + 4*index)[0]
        cursor = start + strings_start + offset
        if flags & 0x100:
            _, cursor = length(cursor, True)
            count_bytes, cursor = length(cursor, True)
            codec = 'utf-8'
        else:
            units, cursor = length(cursor, False)
            count_bytes = units * 2
            codec = 'utf-16le'
        if count_bytes > 1_000_000 or cursor + count_bytes > start + size:
            raise ValueError('Invalid Android string length')
        decoded_bytes+=count_bytes
        if decoded_bytes>16*1024*1024:raise ValueError('Android string table exceeds limit')
        # Android resources can encode UTF-16 surrogate code units in their
        # UTF-8 pool (including paired emoji), as emitted by real TV APKs.
        # Combine valid pairs while retaining individual Java UTF-16 units;
        # unrelated malformed UTF-8 still raises instead of being replaced.
        value=data[cursor:cursor+count_bytes].decode(codec,'surrogatepass')
        if codec=='utf-8':
            value=value.encode('utf-16le','surrogatepass').decode('utf-16le','surrogatepass')
        result.append(value)
    return result


def manifest_xml(data):
    """Read text fixture manifests and Android's compiled binary XML."""
    if data.lstrip().startswith(b'<'):
        if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
            raise ValueError('Manifest declarations are unsupported')
        return ET.fromstring(data)
    kind, header, size = _chunk(data, 0)
    if kind != 3:
        raise ValueError('Expected Android binary XML')
    strings, stack, root = [], [], None
    offset = header
    while offset < size:
        kind, child_header, child_size = _chunk(data, offset, size)
        if kind == 1:
            strings = _strings(data, offset)
        elif kind == 0x102:
            if child_header < 16 or child_size < 36:
                raise ValueError('Invalid manifest element')
            namespace, name, attribute_start, attribute_size, count = struct.unpack_from('<IIHHH', data, offset+16)
            tag = strings[name]
            attributes = {}
            if attribute_size < 20 or offset + 16 + attribute_start + count*attribute_size > offset+child_size:
                raise ValueError('Invalid manifest attributes')
            for index in range(count):
                cursor = offset + 16 + attribute_start + index*attribute_size
                namespace, name, raw, _, _, value_type, value = struct.unpack_from('<IIIHBBI', data, cursor)
                key = ('{' + strings[namespace] + '}' if namespace != 0xffffffff else '') + strings[name]
                if raw != 0xffffffff:
                    text = strings[raw]
                elif value_type == 3:
                    text = strings[value]
                elif value_type == 1:
                    text = '@%08x' % value
                elif value_type == 0x12:
                    text = 'true' if value else 'false'
                else:
                    text = str(value)
                attributes[key] = text
            element = ET.Element(tag, attributes)
            if stack:
                stack[-1].append(element)
            elif root is None:
                root = element
            else:
                raise ValueError('Multiple manifest roots')
            stack.append(element)
        elif kind == 0x103:
            if not stack:
                raise ValueError('Unbalanced manifest')
            stack.pop()
        offset += child_size
    if root is None or stack:
        raise ValueError('Incomplete manifest')
    return root


def resource_values(data):
    """Resolve simple resource values, including default labels/bitmap paths.

    Complex styles and vector/adaptive XML icons stay unresolved. This is an
    inspector, not an Android resource renderer.
    """
    kind, header, size = _chunk(data, 0)
    if kind != 2:
        raise ValueError('Expected Android resource table')
    strings, values = [], {}
    offset = header
    while offset < size:
        kind, chunk_header, chunk_size = _chunk(data, offset, size)
        if kind == 1:
            strings = _strings(data, offset)
        elif kind == 0x200:
            if chunk_header < 284:
                raise ValueError('Invalid Android resource package')
            package_id = struct.unpack_from('<I', data, offset+8)[0]
            type_offset = struct.unpack_from('<I', data, offset+284)[0] if chunk_header >= 288 else 0
            child = offset+chunk_header
            while child < offset+chunk_size:
                child_kind, child_header, child_size = _chunk(data, child, offset+chunk_size)
                if child_kind == 0x201:
                    if child_header < 24:
                        raise ValueError('Invalid Android resource type')
                    type_id, flags, _, count, entries = struct.unpack_from('<BBHII', data, child+8)
                    if count > 65536 or entries > child_size:
                        raise ValueError('Invalid Android resource entries')
                    # Sparse and compact offset arrays occur in optimized APKs.
                    width = 4 if flags & 1 or not flags & 2 else 2
                    if child_header + count*width > entries:
                        raise ValueError('Invalid Android resource offsets')
                    for index in range(count):
                        cursor = child+child_header+index*width
                        if flags & 1:
                            entry_index, entry_offset = struct.unpack_from('<HH', data, cursor)
                            entry_offset *= 4
                        elif flags & 2:
                            entry_index = index
                            entry_offset = struct.unpack_from('<H', data, cursor)[0]
                            entry_offset = 0xffffffff if entry_offset == 0xffff else entry_offset*4
                        else:
                            entry_index = index
                            entry_offset = struct.unpack_from('<I', data, cursor)[0]
                        if entry_offset == 0xffffffff:
                            continue
                        entry = child+entries+entry_offset
                        if entry+8 > child+child_size:
                            raise ValueError('Truncated Android resource entry')
                        entry_size, entry_flags, _ = struct.unpack_from('<HHI', data, entry)
                        if entry_flags & 1 or entry_flags & 8:  # complex / compact value
                            continue
                        cursor = entry+entry_size
                        if entry_size < 8 or cursor+8 > child+child_size:
                            raise ValueError('Truncated Android resource value')
                        _, _, value_type, value = struct.unpack_from('<HBBI', data, cursor)
                        identity = (package_id << 24) | ((type_id+type_offset) << 16) | entry_index
                        if value_type == 3 and value < len(strings):
                            value = strings[value]
                        elif value_type == 1:
                            value = '@%08x' % value
                        else:
                            continue
                        # ResTable_config starts at +20 with its four-byte
                        # length; MCC/MNC begin at +24 and affect defaults too.
                        default = not any(data[child+24:child+child_header])
                        if identity not in values or default:
                            values[identity] = value
                child += child_size
        offset += chunk_size
    return values


def _resolve(value, resources):
    seen = set()
    while isinstance(value, str) and re.fullmatch(r'@[0-9a-fA-F]{8}', value):
        if value in seen:
            return None
        seen.add(value)
        value = resources.get(int(value[1:], 16))
    return value


def inspect_apk(path):
    """Inspect a single APK without executing, extracting, or trusting it."""
    path = Path(path)
    if path.suffix.lower() != '.apk' or path.stat().st_size > 2*1024**3:
        raise ValueError('Select one APK file smaller than 2 GiB')
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            names = [item.filename for item in members]
            if len(members) > 50000 or len(set(names)) != len(names):
                raise ValueError('Invalid APK file index')
            for item in members:
                parts = PurePosixPath(item.filename).parts
                if item.filename.startswith('/') or '..' in parts or '\\' in item.filename or item.flag_bits & 1:
                    raise ValueError('Unsafe APK member')
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise ValueError('APK symlinks are unsupported')
            def read(name, limit):
                item = archive.getinfo(name)
                if item.file_size > limit:
                    raise ValueError('APK metadata exceeds size limit')
                return archive.read(item)
            root = manifest_xml(read('AndroidManifest.xml', 4*1024**2))
            package = root.get('package', '')
            if root.tag != 'manifest' or len(package)>223 or not PACKAGE.fullmatch(package):
                raise ValueError('Invalid Android package name')
            if root.get('split') or root.get(ANDROID+'isSplitRequired') == 'true':
                raise ValueError('Split APKs need a complete bundle; single-file installation is unsupported')
            application = root.find('application')
            if application is None or application.get(ANDROID+'enabled', 'true') == 'false':
                raise ValueError('APK has no enabled application')
            resources = resource_values(read('resources.arsc', 64*1024**2)) if 'resources.arsc' in names else {}
            launchers = []
            for activity in list(application):
                if activity.tag not in ('activity', 'activity-alias') or activity.get(ANDROID+'enabled', 'true') == 'false' or activity.get(ANDROID+'exported', 'true') == 'false':
                    continue
                for intent in activity.findall('intent-filter'):
                    actions = {item.get(ANDROID+'name') for item in intent.findall('action')}
                    categories = {item.get(ANDROID+'name') for item in intent.findall('category')}
                    if 'android.intent.action.MAIN' in actions and 'android.intent.category.LEANBACK_LAUNCHER' in categories:
                        launchers.append(activity)
                        break
            if not launchers:
                raise ValueError('APK has no Android TV launcher activity')
            activity = launchers[0]
            name = activity.get(ANDROID+'name', '')
            if name.startswith('.'):
                name = package+name
            elif '.' not in name:
                name = package+'.'+name
            if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.$]*', name):
                raise ValueError('Invalid Android launcher activity')
            label = _resolve(activity.get(ANDROID+'label', application.get(ANDROID+'label')), resources)
            if not label or label.startswith('@'):
                label = package
            label = ''.join(c for c in label if c.isprintable()).strip()[:128] or package
            icon = _resolve(activity.get(ANDROID+'icon', application.get(ANDROID+'icon')), resources)
            icon = icon if icon in names and PurePosixPath(icon).suffix.lower() in ('.png', '.webp', '.jpg', '.jpeg') else None
            if icon and archive.getinfo(icon).file_size > 2*1024**2:
                icon = None
            abis = sorted({PurePosixPath(name).parts[1] for name in names
                           if len(PurePosixPath(name).parts) == 3 and name.startswith('lib/') and name.endswith('.so')})
            sdk = root.find('uses-sdk')
            return {'package':package, 'label':label, 'activity':name, 'abis':abis,
                    'abi_kind':'native' if abis else 'noarch', 'icon_member':icon,
                    'version_name':root.get(ANDROID+'versionName', ''),
                    'version_code':root.get(ANDROID+'versionCode', ''),
                    'min_sdk':sdk.get(ANDROID+'minSdkVersion', '') if sdk is not None else '',
                    'signature_verified':False}
    except (zipfile.BadZipFile, KeyError, IndexError, struct.error, UnicodeError, ET.ParseError) as exc:
        raise ValueError('Invalid or unsupported APK metadata') from exc


def compatibility(metadata, capabilities):
    """An absent lib/ directory means no declared ABI, not proven app support."""
    abis = set(metadata.get('abis', []))
    runtime = set(capabilities.get('runtime_abis', []))
    try:
        if int(metadata.get('min_sdk') or 0)>int(capabilities.get('sdk') or 10000):
            return {'supported':False,'reason':'application requires a newer Android version'}
    except ValueError:pass
    if not abis:
        return {'supported':True, 'reason':'no native libraries declared; application behavior remains untested'}
    matching = abis & runtime
    if capabilities.get('machine') in ('x86_64', 'i686', 'i386'):
        matching -= {'arm64-v8a', 'armeabi-v7a', 'armeabi'} if not capabilities.get('native_bridge') else set()
    if matching:
        return {'supported':True, 'reason':'runtime declares compatible ABI: '+', '.join(sorted(matching))}
    return {'supported':False, 'reason':'no compatible runtime ABI; ARM packages on x86 require a provisioned native bridge'}


def _run(args, timeout=20):
    if platform.system()=='Linux':
        # app/status/prop belong to the login account's session bus; only
        # bounded shell/container operations use the privileged broker.
        from android_runtime import run
        return run(args,timeout=timeout)
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError('Waydroid command failed')
    return result.stdout


def capabilities(runner=_run):
    result = {'machine':platform.machine(), 'waydroid':bool(shutil.which('waydroid')),
              'runtime_abis':[], 'native_bridge':False, 'session_running':False,
              'container_state':'STOPPED', 'container_frozen':False,
              'widevine':'not verified', 'netflix_playback':'not verified'}
    if not result['waydroid']:
        return result
    try:
        status = runner(['waydroid', 'status'])
        container=re.search(r'^\s*Container:\s*(RUNNING|FROZEN|STOPPED)\s*$',status,re.MULTILINE)
        result['container_state']=container[1] if container else 'UNKNOWN'
        result['container_frozen']=result['container_state']=='FROZEN'
        result['session_running'] = bool(re.search(r'^\s*Session:\s*RUNNING\s*$', status,re.MULTILINE)) and result['container_state'] in ('RUNNING','FROZEN')
        # Property calls require IPlatform, which cannot answer while frozen.
        # runtime.capabilities merges its live owned marker's cached values;
        # status inspection alone must never wake an idle Android session.
        if result['session_running'] and not result['container_frozen']:
            result['sdk']=runner(['waydroid','prop','get','ro.build.version.sdk']).strip()
            result['runtime_abis'] = [value for value in runner(['waydroid', 'prop', 'get', 'ro.product.cpu.abilist']).strip().split(',') if value]
            bridge = runner(['waydroid', 'prop', 'get', 'ro.dalvik.vm.native.bridge']).strip()
            result['native_bridge'] = bool(bridge and bridge not in ('0', 'false', 'null'))
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        result['probe_error'] = True
    return result


class Registry:
    def __init__(self, data=None):
        self.folder = Path(data if data is not None else data_root())/'android'
        from android_access import production,folder as public_folder
        if production(self.folder.parent) and hasattr(os,'geteuid') and os.geteuid()!=0:
            self.folder=public_folder(self.folder.parent)
        self.path = self.folder/'registry.json'

    @contextlib.contextmanager
    def locked(self):
        """Serialize a whole install/remove/enable transaction, also across
        Linux helper processes. Atomic rename alone cannot prevent lost rows.
        Nested writes reuse this thread's already-held advisory file lock.
        """
        with _registry_mutex:
            if self.folder.is_symlink():raise ValueError('Android data folder cannot be a symlink')
            self.folder.mkdir(parents=True,mode=0o700,exist_ok=True)
            key=str(self.folder.resolve())
            held=getattr(_registry_ownership,'held',None)
            if held is None:held=_registry_ownership.held=set()
            if key in held:
                yield
                return
            descriptor=os.open(self.folder/'.registry.lock',os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):raise ValueError('Invalid Android registry lock')
                if os.name=='posix':
                    import fcntl
                    fcntl.flock(descriptor,fcntl.LOCK_EX)
                held.add(key)
                try:yield
                finally:held.remove(key)
            finally:os.close(descriptor)

    def read(self):
        try:
            if self.path.is_symlink():
                raise ValueError('Android registry cannot be a symlink')
            if self.path.stat().st_size > 1024**2:
                raise ValueError('Android registry exceeds size limit')
            value = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {'schema':1, 'enabled':False, 'apps':{}}
        if not isinstance(value, dict) or value.get('schema') != 1 or not isinstance(value.get('apps'), dict) or len(value['apps']) > 128:
            raise ValueError('Invalid Android registry')
        for package, app in value['apps'].items():
            if not PACKAGE.fullmatch(package) or not isinstance(app, dict) or app.get('package') != package or not isinstance(app.get('slot'), int) or not 0 <= app['slot'] < 128:
                raise ValueError('Invalid Android registry app')
            if not isinstance(app.get('label'), str) or len(app['label']) > 128:
                raise ValueError('Invalid Android app label')
            if app.get('icon') and (PurePosixPath(app['icon']).parent != PurePosixPath('icons') or
                                    not re.fullmatch(re.escape(package)+r'\.(?:png|webp|jpg|jpeg)',PurePosixPath(app['icon']).name)):
                raise ValueError('Invalid Android app icon')
        if len({app['slot'] for app in value['apps'].values()}) != len(value['apps']):
            raise ValueError('Duplicate Android app slot')
        return value

    def write(self, value):
        with self.locked():self._write(value)

    def _write(self,value):
        if self.folder.is_symlink():
            raise ValueError('Android data folder cannot be a symlink')
        self.folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        descriptor, name = tempfile.mkstemp(prefix='.registry-', dir=self.folder)
        pending = Path(name)
        try:
            with os.fdopen(descriptor, 'w') as target:
                json.dump(value, target, indent=2)
                target.write('\n')
            pending.chmod(0o600)
            pending.replace(self.path)
            from android_access import catalogue
            catalogue(self.folder.parent,value)
            # Only after both readers' registries are current: the original
            # Apps pane re-queries as soon as the native poll sees this.
            from native_apps import publish_revision
            publish_revision(self.folder.parent,value)
        finally:
            pending.unlink(missing_ok=True)

    @property
    def enabled(self):
        return self.read().get('enabled') is True

    def enable(self, enabled=True):
        with self.locked():
            value = self.read()
            value['enabled'] = bool(enabled)
            self.write(value)


def validated_icon(raw, size=256):
    """Decode bounded artwork before the original UI can request it."""
    import io
    try:
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as image:
            if image.width*image.height > 4_194_304 or image.width > 4096 or image.height > 4096:return None
            image.load();image=image.convert('RGBA');image.thumbnail((size,size))
            output=io.BytesIO();image.save(output,format='PNG');return output.getvalue()
    except (ImportError,OSError,ValueError):return None


def _exclusive(method):
    @functools.wraps(method)
    def operation(self,*args,**kwargs):
        with self.registry.locked():return method(self,*args,**kwargs)
    return operation


def _package_mutation(method):
    @functools.wraps(method)
    def operation(self,*args,**kwargs):
        with self.registry.locked():
            if not self.registry.enabled:raise RuntimeError('Android apps are disabled')
            if platform.system()=='Linux':
                from android_runtime import run,package_operation
                if self.runner in (_run,run):
                    with package_operation(self.registry.folder.parent):
                        return method(self,*args,**kwargs)
            return method(self,*args,**kwargs)
    return operation


class Controller:
    def __init__(self, data=None, runner=_run, probe=None):
        self.registry = Registry(data)
        self.runner = runner
        self.probe = probe or self._probe

    def _probe(self):
        if self.runner is _run and platform.system()=='Linux':
            from android_runtime import capabilities as runtime_capabilities
            return runtime_capabilities(self.registry.folder.parent)
        return capabilities(self.runner)

    def ready(self):
        if not self.registry.enabled:
            raise RuntimeError('Android apps are disabled')
        state = self.probe()
        if not state.get('waydroid') or not state.get('session_running'):
            raise RuntimeError('A provisioned running Waydroid session is required')
        return state

    def installed_packages(self,*,timeout=5):
        # Waydroid's app list uses phone LAUNCHER discovery and can omit
        # proper LEANBACK-only TV apps. Query Android's package manager and
        # require the framework package as proof this is a successful reply.
        text=self.runner(['waydroid','shell','--','pm','list','packages','--user','0'],timeout=timeout)
        rows=set(text.splitlines())
        if 'package:android' not in rows:raise RuntimeError('Android package inventory is unavailable')
        return {line[8:] for line in rows if line.startswith('package:') and PACKAGE.fullmatch(line[8:])}

    def installed_apk_digest(self,package,*,timeout=5):
        """The app CLI can return zero after an update failed. Existing package
        presence or version alone does not prove that our APK was accepted.
        Compare Android's actual installed base APK with the private snapshot.
        """
        deadline=time.monotonic()+timeout
        text=self.runner(['waydroid','shell','--','pm','path',package],timeout=timeout)
        paths=[line.removeprefix('package:').strip() for line in text.splitlines() if line.startswith('package:')]
        if len(paths)!=1 or not re.fullmatch(r'/data/app/[A-Za-z0-9_./=+~-]+/base\.apk',paths[0]) or '..' in PurePosixPath(paths[0]).parts:
            raise RuntimeError('Android did not expose the installed standalone APK')
        remaining=deadline-time.monotonic()
        if remaining<=0:raise subprocess.TimeoutExpired('Android installed APK verification',timeout)
        result=self.runner(['waydroid','shell','--','sha256sum',paths[0]],timeout=remaining)
        match=re.fullmatch(r'([0-9a-fA-F]{64})\s+[^\r\n]+\s*',result.strip())
        if not match:raise RuntimeError('Android could not verify the installed APK')
        return match[1].lower()

    def confirm_install(self,package,digest):
        # IPlatform installation may finish after its client returns. Neither
        # a zero CLI exit nor a phone-launcher listing proves a TV install.
        deadline=time.monotonic()+INSTALL_CONFIRM_SECONDS
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise RuntimeError('Android did not install the inspected APK')
            try:
                if self.installed_apk_digest(package,timeout=min(3,remaining))==digest:return
            except (OSError,RuntimeError,subprocess.TimeoutExpired):pass
            time.sleep(min(.2,max(0,deadline-time.monotonic())))

    @_package_mutation
    def install(self, path, *, expected_sha256=None):
        state = self.ready()
        if expected_sha256 is not None and not re.fullmatch(r'[0-9a-f]{64}',expected_sha256):
            raise ValueError('Invalid confirmed APK identity')
        path = Path(path).resolve(strict=True)
        # Inspect and install the same private snapshot, avoiding a changed APK
        # between inspection and Waydroid's copy operation. APK never ships.
        self.registry.folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.install-', dir=self.registry.folder) as stage:
            snapshot = Path(stage)/'package.apk'
            with path.open('rb') as source, snapshot.open('xb') as output:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    raise ValueError('Select a regular APK file')
                if os.fstat(source.fileno()).st_size > 2*1024**3:
                    raise ValueError('APK exceeds size limit')
                total = 0
                while block := source.read(1024*1024):
                    total += len(block)
                    if total > 2*1024**3:raise ValueError('APK exceeds size limit')
                    output.write(block)
            snapshot.chmod(0o600)
            metadata = inspect_apk(snapshot)
            supported = compatibility(metadata, state)
            if not supported['supported']:raise RuntimeError(supported['reason'])
            value = self.registry.read();package = metadata['package']
            previous = value['apps'].get(package)
            used = {app['slot'] for app in value['apps'].values()}
            slot = previous['slot'] if previous else next((slot for slot in range(128) if slot not in used), None)
            if slot is None:raise RuntimeError('Android app registry is full')
            with snapshot.open('rb') as source:
                metadata['sha256'] = hashlib.file_digest(source, 'sha256').hexdigest()
            if expected_sha256 is not None and metadata['sha256']!=expected_sha256:
                raise RuntimeError('APK changed after the install confirmation; select it again')
            self.runner(['waydroid', 'app', 'install', str(snapshot)], timeout=180)
            # Waydroid can log an install failure and still exit successfully.
            self.confirm_install(package,metadata['sha256'])
            metadata['signature_verified']=True
            metadata['signature_verifier']='android-package-manager'
            icon = metadata.pop('icon_member')
            metadata['icon'] = None
            if icon:
                with zipfile.ZipFile(snapshot) as archive:
                    raw = archive.read(icon)
                raw = validated_icon(raw)
                if raw is None:icon = None
            if icon:
                icons = self.registry.folder/'icons'
                if icons.is_symlink():raise ValueError('Android icon folder cannot be a symlink')
                icons.mkdir(mode=0o700, exist_ok=True)
                target = icons/(package+'.png')
                descriptor,pending=tempfile.mkstemp(prefix='.icon-',dir=icons);pending=Path(pending)
                try:
                    with os.fdopen(descriptor,'wb') as output:output.write(raw)
                    pending.chmod(0o600);pending.replace(target)
                finally:pending.unlink(missing_ok=True)
                metadata['icon'] = str(target.relative_to(self.registry.folder))
        metadata['slot'] = slot
        value['apps'][package] = metadata
        self.registry.write(value)
        if previous and previous.get('icon') != metadata['icon']:
            self._remove_icon(previous)
        return metadata
    def _remove_icon(self, app):
        name = app.get('icon')
        if name and PurePosixPath(name).parent == PurePosixPath('icons') and PurePosixPath(name).name.startswith(app['package']+'.'):
            (self.registry.folder/name).unlink(missing_ok=True)

    @_package_mutation
    def remove(self, package):
        self.ready()
        value = self.registry.read()
        if package not in value['apps']:
            raise ValueError('Unknown Android app')
        self.runner(['waydroid', 'app', 'remove', package], timeout=60)
        if package in self.installed_packages():
            raise RuntimeError('Waydroid did not confirm package removal')
        previous = value['apps'].pop(package)
        self.registry.write(value)
        self._remove_icon(previous)

    @_exclusive
    def launch(self, package, *, presentation_ready=False,expected_session=None):
        if not presentation_ready:
            raise RuntimeError('Android presentation adapter is not ready')
        self.ready()
        app=self.registry.read()['apps'].get(package)
        if app is None:
            raise ValueError('Unknown Android app')
        activity=app.get('activity')
        if not isinstance(activity,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.$]*',activity):
            raise ValueError('Invalid Android TV launch activity')
        prepared=None
        if platform.system()=='Linux':
            from android_runtime import run,prepare_surface
            if self.runner in (_run,run):
                prepared=prepare_surface(package,self.registry.folder.parent,expected_session=expected_session)
        # getLaunchIntentForPackage can miss LEANBACK-only applications.
        # Launch the exact exported TV component inspected from this APK.
        result=self.runner(['waydroid','shell','--','am','start','--user','0','-W','-n',package+'/'+activity],timeout=15)
        if prepared:
            from android_runtime import owned_session_token
            if owned_session_token(self.registry.folder.parent)!=prepared:raise RuntimeError('Android session changed during launch')
        if not re.search(r'^Status:\s*ok\s*$',result,re.MULTILINE):
            raise RuntimeError('Android did not confirm the TV application launch')


def key_command(button):
    """Privileged broker executes this argv; TiVo destinations stay native.

    Never map HOME to Android HOME: that would expose Android's launcher.
    Callers stop only their owned Android app before forwarding destinations.
    """
    if not isinstance(button,str) or button in DESTINATIONS:
        return None
    code = KEYS.get(button)
    if code is None and isinstance(button, str) and len(button) == 1 and button.isdigit() and button.isascii():
        code = 7+int(button)
    return ['waydroid', 'shell', '--', 'input', 'keyevent', str(code)] if code is not None else None


def ui_elements(area, data=None, *, presentation_ready=False, icon_uri=None):
    """Supply native UiElement data only after actual pixels can be shown."""
    if area not in AREAS or not presentation_ready:
        return []
    registry = Registry(data)
    value = registry.read()
    if value.get('enabled') is not True:
        return []
    result = []
    for package, app in sorted(value['apps'].items(), key=lambda row:row[1]['slot']):
        row = dict(type='uiElement', uiElementId='tivo:ue.'+str(2147450000+AREAS.index(area)*1000+app['slot']),
                   displayName=app['label'], displayRank=1200+app['slot'], displayArea=area,
                   buttonType='simpleRotatingAd', action=dict(type='uiNavigateAction', uri='opentivo:android:'+package))
        if icon_uri and app.get('icon'):
            row['image'] = [dict(type='image', imageUrl=icon_uri(package), imageType=kind, width=32, height=32)
                            for kind in ('gridIconProvider', 'jumpToIcon', 'partnerSourceLogo')]
        result.append(row)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status')
    commands.add_parser('enable')
    commands.add_parser('disable')
    commands.add_parser('list')
    commands.add_parser('inspect').add_argument('apk', type=Path)
    commands.add_parser('install').add_argument('apk', type=Path)
    commands.add_parser('remove').add_argument('package')
    args = parser.parse_args(argv)
    controller = Controller(args.data)
    if args.command == 'inspect':
        result = inspect_apk(args.apk)
    elif args.command == 'status':
        result = dict(enabled=controller.registry.enabled, **capabilities())
    elif args.command in ('enable', 'disable'):
        controller.registry.enable(args.command == 'enable')
        result = {'enabled':controller.registry.enabled}
    elif args.command == 'list':
        result = controller.registry.read()['apps']
    elif args.command == 'install':
        result = controller.install(args.apk)
    elif args.command == 'remove':
        controller.remove(args.package)
        result = {'removed':True}
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(str(exc))
