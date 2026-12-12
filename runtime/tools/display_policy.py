"""Mirror the appliance on connected displays and keep HDMI awake on lid close."""
import argparse
import ctypes
import ctypes.util
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import time


@lru_cache(maxsize=1)
def x11_library():
    library = ctypes.CDLL(ctypes.util.find_library('X11') or 'libX11.so.6')
    library.XOpenDisplay.argtypes = [ctypes.c_char_p]
    library.XOpenDisplay.restype = ctypes.c_void_p
    library.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    library.XDefaultRootWindow.restype = ctypes.c_ulong
    library.XGetGeometry.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                    ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                                    *([ctypes.POINTER(ctypes.c_uint)] * 4)]
    library.XGetGeometry.restype = ctypes.c_int
    library.XCloseDisplay.argtypes = [ctypes.c_void_p]
    return library


def root_size():
    """Ask X directly: SDL can cache pre-hotplug bounds in a WM-free session."""
    try:
        library = x11_library()
        display = library.XOpenDisplay(None)
        if not display:
            return None
        try:
            root, x, y = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_int()
            width, height, border, depth = (ctypes.c_uint() for _ in range(4))
            ok = library.XGetGeometry(display, library.XDefaultRootWindow(display), ctypes.byref(root),
                ctypes.byref(x), ctypes.byref(y), ctypes.byref(width), ctypes.byref(height),
                ctypes.byref(border), ctypes.byref(depth))
            return (width.value, height.value) if ok and width.value and height.value else None
        finally:
            library.XCloseDisplay(display)
    except OSError:
        return None


def outputs(text):
    result = []
    current = None
    for line in text.splitlines():
        match = re.match(r'^(\S+) (connected|disconnected)\b(.*)', line)
        if match:
            current = None
            if match[2] == 'connected':
                geometry = re.search(r'(\d+x\d+)\+(-?\d+)\+(-?\d+)', match[3])
                current = dict(name=match[1], primary=' primary ' in ' '+match[3]+' ',
                               mode=geometry[1] if geometry else None,
                               position=tuple(map(int, geometry.groups()[1:])) if geometry else None,
                               modes=[], preferred=None)
                result.append(current)
        elif current:
            mode = re.match(r'^\s+(\d+x\d+)\s+(.+)', line)
            if mode:
                current['modes'].append(mode[1])
                if '+' in mode[2]:
                    current['preferred'] = mode[1]
    return result


def mirror_command(displays, uhd=False):
    hdmi = [item for item in displays if item['name'].upper().startswith('HDMI')]
    if not hdmi or any(not item['modes'] for item in displays):
        return None
    primary = next((item for item in hdmi if item['primary']), hdmi[0])
    common = set.intersection(*(set(item['modes']) for item in displays))
    def pixels(mode):
        width, height = map(int, mode.split('x'))
        return width * height
    largest = max(primary['modes'], key=pixels)
    if uhd and pixels(largest) >= 3840 * 2160 and largest not in common:
        # 4K Support (Experimental): keep the HDMI display at 4K and scale
        # the mirrored panel instead of dropping both to a shared mode.
        common = set()
        logical = largest
    elif primary['mode'] in common:
        logical = primary['mode']
    elif common:
        def rank(mode):
            width, height = map(int, mode.split('x'))
            return (-abs(width / height - 16 / 9), width * height)
        logical = max(common, key=rank)
    else:
        logical = primary['mode'] or primary['preferred'] or primary['modes'][0]
    command = ['xrandr', '--fb', logical]
    changed = not common
    for item in displays:
        mode = logical if logical in item['modes'] else item['mode'] or item['preferred'] or item['modes'][0]
        command += ['--output', item['name'], '--mode', mode, '--pos', '0x0',
                    '--scale-from', logical, '--panning', '0x0']
        if item is primary:
            command.append('--primary')
        changed |= item['mode'] != mode or item['position'] != (0, 0) or item['primary'] != (item is primary)
    # Non-common modes need transforms; reapply only after a topology/mode change.
    return command if changed else None


def connectors(root=Path('/sys/class/drm')):
    """What the kernel already knows is plugged in, without asking a display."""
    result = []
    for folder in sorted(root.glob('card*-*')):
        try:
            result.append((folder.name, (folder / 'status').read_text().strip(),
                           hashlib.sha256((folder / 'edid').read_bytes()).hexdigest()))
        except OSError:
            continue
    return result


def query(probe=True):
    """Probing reads every display's EDID and stops all drawing for about 70 ms.

    Doing that every two seconds made films hitch. Probe after a connection
    change only; otherwise ask X for the configuration it already has.
    """
    command = ['xrandr', '--query'] if probe else ['xrandr', '--current', '--query']
    result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=5)
    return outputs(result.stdout)


def hdmi_audio_commands(text, *, refresh=False):
    """Enable audio only on connected external digital outputs that support it."""
    commands=[]
    output=None
    audio=None
    for line in text.splitlines():
        header=re.match(r'^(\S+) (connected|disconnected)\b',line)
        if header:
            output=header[1] if header[2]=='connected' and re.match(r'^(?:HDMI|DP|DisplayPort)(?:[-0-9]|$)',header[1],re.I) else None
            audio=None
            continue
        if output is None:continue
        prop=re.match(r'^\s+audio:\s*(\S+)\s*$',line)
        if prop:
            audio=prop[1]
            continue
        supported=re.match(r'^\s+supported:\s*(.*)$',line)
        if audio is not None and supported:
            values=re.split(r'[,\s]+',supported[1].strip())
            if (audio!='on' or refresh) and 'on' in values:
                commands.append(['xrandr','--output',output,'--set','audio','on'])
            audio=None
        elif re.match(r'^\s+\S[^:]*:',line):
            audio=None
    return commands


_audio_link_attempts={}


def missing_audio_eld(root=Path('/proc/asound')):
    """False for any working audio handshake; unknown devices are left alone."""
    paths=list(root.glob('card*/eld*'))
    if not paths or len(paths)>128:return False
    for path in paths:
        try:lines=path.read_text().splitlines()
        except OSError:return False
        if any(line.startswith('eld_valid') and line.split()[-1:] == ['1'] for line in lines):return False
    return True


def display_has_audio(output, root=Path('/sys/class/drm')):
    """Require the connected display's own valid CEA audio capability."""
    name=re.sub(r'^HDMI-', 'HDMI-A-', output)
    candidates=list(root.glob('card*-'+name))
    if len(candidates)!=1:return False
    try:
        folder=candidates[0]
        if folder.joinpath('status').read_text().strip()!='connected':return False
        raw=folder.joinpath('edid').read_bytes()
    except OSError:return False
    if len(raw)<128 or len(raw)>4096 or raw[:8]!=b'\x00\xff\xff\xff\xff\xff\xff\x00':return False
    for offset in range(128,min(len(raw),128*(1+raw[126])),128):
        block=raw[offset:offset+128]
        if len(block)!=128 or sum(block)%256 or block[0]!=2:continue
        if block[3]&0x40:return True  # CEA basic audio.
        end=block[2] or 4;at=4
        while at<min(end,127):
            count=block[at]&31
            if at+1+count>min(end,127):break
            if block[at]>>5==1 and count>=3:return True
            at+=1+count
    return False


def enable_hdmi_audio(*, recover_missing_eld=False):
    """Repair auto/EDID audio-link selection without toggling a working link."""
    try:
        result=subprocess.run(['xrandr','--current','--prop'],check=True,capture_output=True,text=True,timeout=5)
        for command in hdmi_audio_commands(result.stdout):
            subprocess.run(command,check=True,capture_output=True,timeout=5)
        if recover_missing_eld and missing_audio_eld():
            for command in hdmi_audio_commands(result.stdout,refresh=True):
                output=command[2];now=time.monotonic()
                if now-_audio_link_attempts.get(output,-120)<60 or not display_has_audio(output):continue
                _audio_link_attempts[output]=now
                try:
                    subprocess.run([*command[:-1],'off'],check=True,capture_output=True,timeout=5)
                finally:
                    # Restore audio even if the driver rejected the first step.
                    subprocess.run(command,check=True,capture_output=True,timeout=5)
    except (OSError,ValueError,subprocess.SubprocessError):
        # No X session (or a connector without this property) must not prevent
        # Pulse/PipeWire from selecting an already available audio sink.
        pass


def apply_once(displays=None):
    displays = query() if displays is None else displays
    try:
        from uhd import enabled
        uhd = enabled()
    except (ImportError, OSError, ValueError):
        uhd = False
    command = mirror_command(displays, uhd)
    if command:
        subprocess.run(command, check=True, capture_output=True, timeout=8)
    return displays


def start():
    """Apply before SDL creates its borderless window, then watch hotplug events."""
    try:
        apply_once()
        enable_hdmi_audio()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print('Display policy: '+type(error).__name__, flush=True)
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--watch'],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def watch():
    import fcntl
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR', '/run/user/'+str(os.getuid())))
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    display = re.sub(r'[^a-zA-Z0-9_-]', '_', os.environ.get('DISPLAY', ':0'))
    with (runtime / ('opente3-display-policy-'+display+'.lock')).open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        inhibitor = None
        previous = None
        plugged = None
        try:
            while True:
                try:
                    now = connectors()
                    # Without kernel connector information, keep probing.
                    displays = query(probe=not now or now != plugged)
                    plugged = now
                    try:
                        from uhd import enabled
                        uhd = enabled()
                    except (ImportError, OSError, ValueError):
                        uhd = False
                    if (displays, uhd) != previous:
                        apply_once(displays)
                        enable_hdmi_audio()
                        displays = query()
                        previous = (displays, uhd)
                    hdmi = any(item['name'].upper().startswith('HDMI') for item in displays)
                    if hdmi and (inhibitor is None or inhibitor.poll() is not None):
                        inhibitor = subprocess.Popen([
                            'systemd-inhibit', '--what=handle-lid-switch', '--mode=block',
                            '--who=OpenTiVo', '--why=Keep HDMI playback running with lid closed',
                            'sleep', 'infinity'], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    elif not hdmi and inhibitor is not None:
                        inhibitor.terminate()
                        inhibitor.wait(timeout=3)
                        inhibitor = None
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass
                time.sleep(2)
        finally:
            if inhibitor is not None and inhibitor.poll() is None:
                inhibitor.terminate()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--watch', action='store_true')
    if parser.parse_args().watch:
        watch()
    else:
        apply_once()
