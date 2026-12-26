"""Accelerated presentation of the emulated firmware's original framebuffer."""
import ctypes
import ctypes.util
import errno
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from firmware_audio import receive,LOW_END
from tivo_remote import RemoteControl
from remote_input import RemoteInput
from video_plane import VideoPlane, composite, transparent_bounds, presentation_rect

ROOT = Path(__file__).resolve().parents[1]


def reexec_kiosk_viewer():
    """Replace the viewer without joining SDL's native audio/GL workers."""
    # A private descriptor table prevents other native threads opening an
    # inheritable descriptor between this operation and exec. The kernel
    # closes old X11/GL/audio connections when it replaces this process.
    library=ctypes.CDLL(None,use_errno=True)
    close_range=getattr(library,'close_range',None)
    closed=False
    if close_range is not None:
        close_range.argtypes=[ctypes.c_uint,ctypes.c_uint,ctypes.c_int]
        close_range.restype=ctypes.c_int
        closed=close_range(3,0xffffffff,6)==0  # UNSHARE | CLOEXEC
        if not closed and ctypes.get_errno() not in (errno.ENOSYS,errno.EINVAL):
            raise OSError(ctypes.get_errno(),'Unable to isolate viewer descriptors')
    if not closed:
        for descriptor in list(Path('/proc/self/fd').iterdir()):
            if descriptor.name.isdigit() and int(descriptor.name)>2:
                try:os.set_inheritable(int(descriptor.name),False)
                except OSError as error:
                    if error.errno!=errno.EBADF:raise
    os.execv(sys.executable,[sys.executable,*sys.argv])


class RendererInfo(ctypes.Structure):
    _fields_ = [('name',ctypes.c_char_p),('flags',ctypes.c_uint),('count',ctypes.c_uint),
                ('formats',ctypes.c_uint*16),('max_width',ctypes.c_int),('max_height',ctypes.c_int)]

class Rect(ctypes.Structure):
    _fields_=[('x',ctypes.c_int),('y',ctypes.c_int),('w',ctypes.c_int),('h',ctypes.c_int)]


def fit_kiosk_window(sdl, window):
    """A borderless kiosk has no window manager to resize it after RandR changes."""
    bounds = Rect()
    available = sdl.SDL_GetDisplayBounds(0, ctypes.byref(bounds)) == 0
    if sys.platform == 'linux':
        from display_policy import root_size
        size = root_size()
        if size:
            bounds = Rect(0, 0, *size)
            available = True
    if available and bounds.w > 0 and bounds.h > 0:
        width, height = ctypes.c_int(), ctypes.c_int()
        sdl.SDL_GetWindowSize(window, ctypes.byref(width), ctypes.byref(height))
        if (width.value, height.value) != (bounds.w, bounds.h):
            sdl.SDL_SetWindowSize(window, bounds.w, bounds.h)
            sdl.SDL_SetWindowPosition(window, bounds.x, bounds.y)
            return True
    return False


def renderer_flags(modules=Path('/sys/module')):
    """SDL_CreateRenderer flags: accelerated, with vsync where it works.

    On nouveau a vsynced picture reached the screen about 1.4 seconds after
    it was presented, so every menu press looked that late.
    """
    return 2 if sys.platform == 'linux' and (modules/'nouveau').is_dir() else 6


SERVER_BUFFER_MS=140


def play_separately(stop, report, tcp_port=None, mute_media=None):
    """Run audio_player.py, pass on media muting, and restart it if it ends."""
    # SDL alone keeps about one 43 ms period at the audio server, so a single
    # late refill was an audible gap. It would also swallow SIGTERM.
    environment=dict(os.environ,PULSE_LATENCY_MSEC=str(SERVER_BUFFER_MS),SDL_NO_SIGNAL_HANDLERS='1')
    while not stop.is_set():
        player=subprocess.Popen([sys.executable,'-u',str(Path(__file__).with_name('audio_player.py')),'--tcp-port',str(tcp_port)],stdin=subprocess.PIPE,text=True,env=environment)
        report('Firmware audio plays in its own process');muted=None
        try:
            while player.poll() is None and not stop.wait(.1):
                now=bool(mute_media and mute_media())
                if now!=muted:player.stdin.write('1\n' if now else '0\n');player.stdin.flush();muted=now
        except OSError:pass
        try:player.stdin.close();player.wait(2)
        except (OSError,subprocess.TimeoutExpired):player.kill()
        stop.wait(1)


class Settle:
    """Repaint a few times after the last change.

    Some graphics drivers (nouveau on a Mac mini) show a buffer only once
    another has been presented after it. With no video playing, a still menu
    then stayed one or more pictures behind the firmware indefinitely.
    """
    DELAYS=(.1,.3)  # longer than one picture, so playing video is drawn once
    def __init__(self):self.due=[]
    def changed(self,now):self.due=[now+delay for delay in self.DELAYS]
    def repaint(self,now):
        if not self.due or now<self.due[0]:return False
        self.due=[at for at in self.due if at>now]
        return True


class Viewer:
    def __init__(self, start, stop, fps=140, audio=True,video=True,audio_tcp_port=None,fullscreen=False,kiosk=False,boot_image=None):
        self.start_runtime, self.stop_runtime = start, stop
        self.fps = fps
        self.audio=audio
        self.audio_tcp_port=audio_tcp_port
        self.video_enabled=video
        self.video_received=0
        self.video_overwritten=0
        self.fullscreen=fullscreen
        self.kiosk=kiosk
        self.boot_image=boot_image
        self.closed = threading.Event()
        self.images = queue.Queue(maxsize=1)
        self.videos=queue.Queue(maxsize=1)
        self.wake=threading.Event()  # a new UI or video frame is queued
        self.messages = queue.SimpleQueue()
        self.keys = RemoteInput()
        self.session = None
        self.youtube = None

    def produce_linux_video(self):
        if sys.platform=='linux':
            from setup_linux_translation import data_root
            plane=VideoPlane(data_root()/'native-video.live')
        else:
            from linux_video import LinuxVideoPlane
            plane=LinuxVideoPlane()
        try:
            while not self.closed.is_set():
                if not self.session or not self.session.get('linux_user'):
                    self.closed.wait(.1);continue
                frame=plane.capture()
                if frame is not None:
                    self.video_received+=1
                    try:self.videos.put_nowait(frame)
                    except queue.Full:
                        self.video_overwritten+=1
                        try:self.videos.get_nowait()
                        except queue.Empty:pass
                        self.videos.put_nowait(frame)
                    self.wake.set()
                else:self.closed.wait(.005)
        finally:plane.close()

    def produce(self):
        direct = None
        try:
            self.session = self.start_runtime(self.messages.put)
            if not self.session.get('direct_framebuffer'):
                raise ValueError('SDL viewer currently requires the Windows direct framebuffer path')
            self.messages.put('Arrows nav / Enter select / E enter / Esc or Backspace back / Home or T TiVo / M My Shows / G Guide / I Info / L Live TV / 0-9 tune / PgUp/PgDn channel / P play / Space pause/resume / X stop / R record / F/V/S/N transport / U thumbs up / J thumbs down / A-D actions / F1-F4 colors / F5 Clear / F6 Exit / F11 fullscreen / F12 capture')
            deadline = time.perf_counter()
            session_check = 0
            health_check = 0
            was_running = None
            while not self.closed.is_set():
                try:
                    if time.monotonic() >= session_check:
                        active = Path(self.session.get('session_file',ROOT / 'research/brf/boot/active-session.json'))
                        if active.is_file():
                            current = json.loads(active.read_text())
                            if current != self.session:
                                self.keys.reset()
                                if direct: direct.close()
                                direct, self.session = None, current
                                self.messages.put('Attached to the restarted firmware')
                        session_check = time.monotonic() + .5
                    if time.monotonic() >= health_check:
                        from runtime_health import running
                        alive = running(self.session)
                        if alive is False and was_running is not False:
                            self.keys.reset()
                            self.messages.put('Firmware stopped; last frame retained. See '+self.session.get('serial_log','runtime log'))
                        elif alive is True and was_running is False:
                            self.messages.put('Firmware restarted')
                        was_running = alive
                        health_check = time.monotonic() + 2
                    if direct is None:
                        if self.session.get('frame_tcp_port'):
                            from linux_frames import LinuxFramebuffer
                            direct=LinuxFramebuffer(self.session['frame_tcp_port'])
                        elif self.session.get('completed_frame_file'):
                            from present_server import CompletedFramebuffer
                            direct = CompletedFramebuffer(self.session['completed_frame_file'])
                        else:
                            from vm_framebuffer import VmFramebuffer
                            direct = VmFramebuffer(self.session)
                    frame = direct.capture_pixels()
                    if frame:
                        if self.images.full():
                            try:
                                self.images.get_nowait()
                            except queue.Empty:
                                pass
                        self.images.put_nowait((frame, direct.completed_frames,
                                                (getattr(direct,'width',1280), getattr(direct,'height',720))))
                        self.wake.set()
                except (OSError, ValueError, ConnectionError, TimeoutError):
                    if direct:
                        direct.close()
                        direct = None
                    active = Path(self.session.get('session_file',ROOT / 'research/brf/boot/active-session.json'))
                    if active.is_file():
                        current = json.loads(active.read_text())
                        if current != self.session:
                            self.keys.reset()
                            self.session = current
                            self.messages.put('Attached to the restarted firmware')
                    self.closed.wait(.25)
                deadline += 1 / self.fps
                now = time.perf_counter()
                if deadline < now:
                    deadline = now
                self.closed.wait(max(0, deadline - now))
        except Exception as exc:
            self.messages.put(f'Could not start firmware: {exc}')
        finally:
            if direct:
                direct.close()

    def dispatch(self):
        remote = None
        last = 0
        generation = None
        while not self.closed.is_set():
            try:
                button = self.keys.get(timeout=.1)
            except queue.Empty:
                if remote and time.monotonic() - last > .5:
                    remote.close()
                continue
            try:
                if self.session and self.keys.current(button):
                    if remote and generation != button.generation:
                        remote.close()
                        remote = None
                    if remote is None:
                        remote = RemoteControl(self.session.get('remote_port', 31339), timeout=.2)
                        generation = button.generation
                    remote.press(button.key)
                    last = time.monotonic()
            except OSError as exc:
                self.keys.reset()
                self.messages.put(f'Remote: {exc}')
        if remote:
            remote.close()

    def run(self):
        if sys.platform == 'linux':
            from audio_output_policy import start as start_audio_output_policy
            start_audio_output_policy()
        if self.kiosk and sys.platform == 'linux':
            from display_policy import start as start_display_policy
            start_display_policy()
        dll = ROOT / 'vendor/SDL2-2.32.10/lib/x64/SDL2.dll'
        sdl = ctypes.CDLL(str(dll) if sys.platform == 'win32' else (ctypes.util.find_library('SDL2') or ctypes.util.find_library('SDL2-2.0')))
        signatures = {
            'SDL_StartTextInput': (None, []),
            'SDL_StopTextInput': (None, []),
            'SDL_Init': (ctypes.c_int, [ctypes.c_uint]),
            'SDL_ShowCursor': (ctypes.c_int, [ctypes.c_int]),
            'SDL_GetError': (ctypes.c_char_p, []),
            'SDL_GetWindowFlags': (ctypes.c_uint32, [ctypes.c_void_p]),
            'SDL_GetDisplayBounds': (ctypes.c_int, [ctypes.c_int, ctypes.POINTER(Rect)]),
            'SDL_GetWindowSize': (None, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]),
            'SDL_SetWindowSize': (None, [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]),
            'SDL_SetWindowPosition': (None, [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]),
            'SDL_CreateWindow': (ctypes.c_void_p, [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]),
            'SDL_CreateRenderer': (ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint]),
            'SDL_CreateTexture': (ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_int]),
            'SDL_GetRendererInfo': (ctypes.c_int, [ctypes.c_void_p, ctypes.POINTER(RendererInfo)]),
            'SDL_GetCurrentDisplayMode': (ctypes.c_int, [ctypes.c_int, ctypes.c_void_p]),
            'SDL_UpdateTexture': (ctypes.c_int, [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]),
            'SDL_SetTextureBlendMode': (ctypes.c_int, [ctypes.c_void_p, ctypes.c_int]),
            'SDL_RenderClear': (ctypes.c_int, [ctypes.c_void_p]),
            'SDL_RenderCopy': (ctypes.c_int, [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]),
            'SDL_RenderPresent': (None, [ctypes.c_void_p]),
            'SDL_RenderSetLogicalSize': (ctypes.c_int, [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]),
            'SDL_PollEvent': (ctypes.c_int, [ctypes.c_void_p]),
            'SDL_SetWindowTitle': (None, [ctypes.c_void_p, ctypes.c_char_p]),
            'SDL_SetWindowFullscreen': (ctypes.c_int, [ctypes.c_void_p, ctypes.c_uint]),
            'SDL_DestroyTexture': (None, [ctypes.c_void_p]),
            'SDL_DestroyRenderer': (None, [ctypes.c_void_p]),
            'SDL_DestroyWindow': (None, [ctypes.c_void_p]),
            'SDL_Quit': (None, []),
        }
        for name, (result, arguments) in signatures.items():
            fn = getattr(sdl, name)
            fn.restype, fn.argtypes = result, arguments
        # Smooth scaling (SDL >= 2.0.12). Missing functions keep the old path.
        sharp_api = True
        for name, result, arguments in (
                ('SDL_SetTextureScaleMode', ctypes.c_int, [ctypes.c_void_p, ctypes.c_int]),
                ('SDL_SetRenderTarget', ctypes.c_int, [ctypes.c_void_p, ctypes.c_void_p]),
                ('SDL_SetRenderDrawColor', ctypes.c_int, [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8]),
                ('SDL_GetRendererOutputSize', ctypes.c_int, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)])):
            try:fn = getattr(sdl, name)
            except AttributeError:sharp_api = False;continue
            fn.restype, fn.argtypes = result, arguments
        if sdl.SDL_Init(0x21):
            raise OSError(sdl.SDL_GetError().decode())
        window = renderer = texture = video_texture = None
        backdrop=None
        status_texture=None;central_status=None;app_texture=None
        if sys.platform=='linux':
            from central_status import CentralStatus
            from setup_linux_translation import data_root
            central_status=CentralStatus(data_root())
            from app_surfaces import Surfaces
            try:self.youtube=Surfaces(data_root(),self.messages.put,mute=not self.audio)
            except BlockingIOError:self.messages.put('YouTube presentation belongs to the active viewer')
        video_plane=VideoPlane(ROOT/'research/brf/boot/native-video.live')
        video=None;video_size=None;osd_aperture=None
        try:
            if self.kiosk:
                desktop_mode=ctypes.create_string_buffer(32)
                if sdl.SDL_GetCurrentDisplayMode(0,desktop_mode):raise OSError(sdl.SDL_GetError().decode())
                desktop_w=ctypes.c_int.from_buffer(desktop_mode,4).value
                desktop_h=ctypes.c_int.from_buffer(desktop_mode,8).value
                # With no window manager, fullscreen EWMH requests are ignored.
                # A borderless window sized to the display covers the X root.
                window=sdl.SDL_CreateWindow(b'OpenTiVo - Original TiVo UI',0,0,desktop_w,desktop_h,0x2010)
            else:
                window = sdl.SDL_CreateWindow(b'OpenTiVo - Original TiVo UI', 0x2fff0000, 0x2fff0000, 1280, 720, 0x2020 | (0x1001 if self.fullscreen else 0))
            sdl.SDL_ShowCursor(0 if self.fullscreen else 1)
            print('Fullscreen pointer hidden' if self.fullscreen else 'Windowed pointer visible',flush=True)
            vsync = renderer_flags()
            renderer = sdl.SDL_CreateRenderer(window, -1, vsync) if window else None
            if not renderer:
                raise OSError(sdl.SDL_GetError().decode())
            if sys.platform=='linux' and not self.kiosk:
                from linux_backdrop import Backdrop
                backdrop=Backdrop(sdl,window)
                backdrop.update(self.fullscreen)
            info = RendererInfo()
            mode = ctypes.create_string_buffer(32)
            sdl.SDL_GetRendererInfo(renderer,ctypes.byref(info))
            if not sdl.SDL_GetCurrentDisplayMode(0,mode):
                refresh = ctypes.c_int.from_buffer(mode,12).value
                print(f'Presentation: {info.name.decode()}, {"vsync" if vsync & 4 else "immediate"}, display {refresh} Hz, capture limit {self.fps} Hz',flush=True)
            sdl.SDL_RenderSetLogicalSize(renderer, 1280, 720)
            # Native big-endian ARGB bytes have BGRA packed-word order on x86.
            texture = sdl.SDL_CreateTexture(renderer, 0x16862004, 1, 1280, 720)
            texture_size = (1280,720)
            latest_size = texture_size
            # Original UI planes can be 720x480 or 1280x720. A nearest-neighbour
            # enlargement before filtering preserves visible blocks, especially
            # on SD Settings/Guide. Sample the original pixels directly with
            # linear filtering instead of magnifying each pixel into a block.
            if sharp_api:sdl.SDL_SetTextureScaleMode(texture,1)
            print('OPENTE3_VIEWER_UI_SCALE filter=linear',flush=True)
            if not texture:
                raise OSError(sdl.SDL_GetError().decode())
            sdl.SDL_SetTextureBlendMode(texture,1)
            if self.boot_image and Path(self.boot_image).is_file():
                from PIL import Image
                # The firmware's splash screens are 720x480 SD OSD art that
                # osdwriter puts on the graphics plane, which the display
                # scales to the whole 16:9 output. Fill 1280x720 the same way
                # (it was letterboxed to 1080x720 with side bars).
                from boot_art import load as load_boot_art
                startup=load_boot_art(self.boot_image).resize((1280,720),Image.LANCZOS)
                r,g,b,a=startup.split()
                pixels=Image.merge('RGBA',(a,r,g,b)).tobytes()
                self.images.put_nowait(((pixels,1280*4),None,(1280,720)))
            threading.Thread(target=self.produce, daemon=True).start()
            threading.Thread(target=self.dispatch, daemon=True).start()
            if self.video_enabled:threading.Thread(target=self.produce_linux_video,daemon=True).start()
            if self.audio:
                threading.Thread(target=play_separately if LOW_END else receive, args=(self.closed, self.messages.put),kwargs={
                    'tcp_port':self.audio_tcp_port,'mute_media':lambda:bool(self.youtube and self.youtube.active)},daemon=True).start()
            else:self.messages.put('Audio muted for decoder testing')
            from first_run_input import Input as SetupInput
            setup_input=SetupInput();sdl.SDL_StartTextInput()
            from binding_input import BindingInput
            binding_input=BindingInput();input_heartbeat=0
            event = ctypes.create_string_buffer(64)
            mapping = {1073741906: 'UP', 1073741905: 'DOWN', 1073741904: 'LEFT', 1073741903: 'RIGHT',
                       13: 'SELECT', 1073741912: 'SELECT', ord('e'): 'ENTER',
                       27: 'LEFT', 8: 'LEFT', 1073741898: 'TIVO',
                       ord('t'): 'TIVO', ord('m'): 'NOWSHOWING', ord('g'): 'GUIDE', ord('i'): 'INFO',
                       ord('l'): 'LIVETV', 32: 'PAUSE', ord('p'): 'PLAY', ord('r'): 'RECORD',
                       ord('a'): 'ACTION_A', ord('b'): 'ACTION_B', ord('c'): 'ACTION_C', ord('d'): 'ACTION_D',
                       ord('f'): 'FORWARD', ord('v'): 'REVERSE', ord('s'): 'REPLAY', ord('n'): 'ADVANCE',
                       ord('u'): 'THUMBSUP', ord('j'): 'THUMBSDOWN',
                       ord('x'): 'FPSTOP',
                       1073741899: 'CHANNELUP', 1073741902: 'CHANNELDOWN'}
            mapping.update({ord(str(number)): f'NUM{number}' for number in range(10)})
            mapping.update({1073741952:'VOLUMEUP',1073741953:'VOLUMEDOWN',
                            1073741951:'MUTE',1073742086:'MUTE'})
            mapping.update({1073741882: 'RED', 1073741883: 'GREEN',
                            1073741884: 'YELLOW', 1073741885: 'BLUE',
                            1073741886: 'CLEAR', 1073741887: 'EXIT'})
            fullscreen = self.fullscreen
            last = time.perf_counter()
            frames = 0
            status = 'Starting firmware'
            received_previous=0
            presentation_times=[]
            complete = None
            latest_pixels = None
            repeat_at = 0
            settle = Settle()
            release_file=Path('/etc/opentivo/version.json')
            try:loaded_release=release_file.read_bytes()
            except OSError:loaded_release=None
            release_check=0;reload_viewer=False;display_check=0
            if self.kiosk and sys.platform=='linux':
                from setup_linux_translation import data_root
                path=data_root()/'viewer-presentation-stats.json'
                temporary=path.with_suffix('.'+str(os.getpid())+'.tmp')
                temporary.write_text(json.dumps({'observed_at':time.monotonic(),
                    'viewer_pid':os.getpid(),'viewer_release_sha256':hashlib.sha256(loaded_release or b'').hexdigest(),
                    'window_fullscreen':fullscreen,'ui_completed_count':None}))
                temporary.replace(path)
            app_report_at=time.perf_counter();app_frames=0;app_samples=[];app_generation=None;app_presented_total=0
            while not self.closed.is_set():
                repaint_display = False
                if self.kiosk and time.monotonic() >= display_check:
                    display_check = time.monotonic() + .5
                    repaint_display = fit_kiosk_window(sdl, window)
                if self.kiosk and sys.platform=='linux' and time.monotonic()>=release_check:
                    release_check=time.monotonic()+1
                    try:current_release=release_file.read_bytes()
                    except OSError:current_release=loaded_release
                    if loaded_release and current_release!=loaded_release:
                        from usb_update_state import read,active
                        update=read()
                        if not active(update) or update.get('phase')=='restarting':
                            reload_viewer=True;break
                if backdrop:backdrop.update(fullscreen)
                binding_input.update()
                if sys.platform=='linux' and time.monotonic()>=input_heartbeat:
                    input_heartbeat=time.monotonic()+.5
                    from setup_linux_translation import data_root
                    (data_root()/'viewer-input-active').write_text('1' if sdl.SDL_GetWindowFlags(window)&0x200 else '0')
                while sdl.SDL_PollEvent(event):
                    kind = ctypes.c_uint32.from_buffer(event).value
                    if kind == 0x100:
                        self.closed.set()
                    elif kind == 0x200 and event.raw[12] in (3, 5, 6, 18):
                        # Exposed, resized, size changed or moved to another display.
                        # A paused frame or a static menu may have no new pixels.
                        repaint_display = True
                    elif kind == 0x200 and event.raw[12] == 13:  # SDL_WINDOWEVENT_FOCUS_LOST
                        self.keys.reset()
                    elif kind == 0x303:
                        text=event.raw[12:44].split(b'\0',1)[0].decode('utf-8',errors='ignore')
                        if self.youtube and self.youtube.active and self.youtube.text(text):continue
                        if setup_input.active():setup_input.send('text',text)
                    elif kind == 0x300:
                        key = ctypes.c_int32.from_buffer(event, 20).value
                        # My Shows is an appliance shortcut, including from a
                        # player/app. Editable fields retain ordinary typing.
                        if (key==ord('m') and not setup_input.active() and
                            not (self.youtube and self.youtube.active and self.youtube.text_entry_active())):
                            if binding_input.capture(key,event.raw[13]!=0):continue
                            if self.session:self.keys.put('NOWSHOWING',repeated=event.raw[13]!=0)
                            continue
                        if self.youtube and self.youtube.active and self.youtube.keypress(key):continue
                        if self.youtube and self.youtube.active and key in (27,8):
                            self.youtube.button('BACK');continue
                        if setup_input.active():
                            setup_input.keypress(key,self.keys,repeated=event.raw[13]!=0)
                            continue
                        if binding_input.capture(key,event.raw[13]!=0):continue
                        if key in binding_input.mapping:
                            self.keys.put(binding_input.mapping[key],repeated=event.raw[13]!=0);continue
                        if key == 1073741892 and not self.kiosk:  # F11
                            fullscreen = not fullscreen
                            sdl.SDL_ShowCursor(0 if fullscreen else 1)
                            sdl.SDL_SetWindowFullscreen(window, 0x1001 if fullscreen else 0)
                        elif key == 1073741893 and latest_pixels:  # F12
                            raw, pitch = latest_pixels
                            if sys.platform=='linux':
                                from setup_linux_translation import data_root
                                directory=data_root()/'previews'
                            else:directory = ROOT / 'research/previews'
                            directory.mkdir(parents=True,exist_ok=True)
                            path = directory / time.strftime('firmware-%Y%m%d-%H%M%S.png')
                            composite(raw,latest_size,pitch,video).save(path)
                            print(f'Captured original OSD and decoded video: {path}',flush=True)
                        elif key in mapping:
                            repeated = event.raw[13] != 0
                            if repeated and time.monotonic()-repeat_at < .1:
                                continue
                            if self.session:
                                self.keys.put(mapping[key], repeated=repeated)
                            repeat_at = time.monotonic()
                while not self.messages.empty():
                    status = self.messages.get()
                    print(status, flush=True)
                if self.youtube:
                    app_changed=self.youtube.update()
                    for button in self.youtube.native_buttons():self.keys.put(button)
                    if self.youtube.active:
                        # An application is a full-screen surface, never a
                        # decoded-video plane or an OSD/miniplayer texture.
                        if app_generation!=self.youtube.generation:
                            if app_texture:sdl.SDL_DestroyTexture(app_texture);app_texture=None
                            app_generation=self.youtube.generation;app_report_at=time.perf_counter();app_frames=0;app_samples.clear();app_presented_total=0
                        if app_changed or repaint_display:
                            if app_changed and self.youtube.pixels:
                                if not app_texture:
                                    app_texture=sdl.SDL_CreateTexture(renderer,0x16362004,1,1280,720)
                                    if not app_texture:raise OSError(sdl.SDL_GetError().decode())
                                    if sharp_api:sdl.SDL_SetTextureScaleMode(app_texture,1)
                                sdl.SDL_UpdateTexture(app_texture,None,ctypes.c_char_p(self.youtube.pixels),1280*4)
                            if sharp_api:sdl.SDL_SetRenderDrawColor(renderer,0,0,0,255)
                            sdl.SDL_RenderClear(renderer)
                            if app_texture:sdl.SDL_RenderCopy(renderer,app_texture,None,None)
                            app_started=time.perf_counter();sdl.SDL_RenderPresent(renderer)
                            app_samples.append((time.perf_counter()-app_started)*1000);app_frames+=1;app_presented_total+=1
                        app_now=time.perf_counter()
                        if app_now-app_report_at>=1:
                            statistics={**self.youtube.stats(),'display_updates_per_second':app_frames/(app_now-app_report_at),
                                'presentation_metric_monotonic':time.monotonic(),'display_report_window_seconds':app_now-app_report_at,
                                'presented_frames_total':app_presented_total,
                                'render_present_mean_ms':sum(app_samples)/max(1,len(app_samples)),
                                'canvas':[1280,720],'viewer_pid':os.getpid()}
                            target=self.youtube.folder/'presentation.json';temporary=target.with_suffix('.new')
                            temporary.write_text(json.dumps(statistics));temporary.chmod(0o600);temporary.replace(target)
                            app_report_at=app_now;app_frames=0;app_samples.clear()
                        self.closed.wait(.001);continue
                    if app_texture:sdl.SDL_DestroyTexture(app_texture);app_texture=None
                redraw=repaint_display
                fresh_video=video_plane.capture() if self.video_enabled and not (self.session and self.session.get('linux_user')) else None
                if self.video_enabled and self.session and self.session.get('linux_user'):
                    try:fresh_video=self.videos.get_nowait()
                    except queue.Empty:pass
                if fresh_video is not None:
                    video=fresh_video;redraw=True
                    if video['visible']:
                        if video_size!=video['size']:
                            if video_texture:sdl.SDL_DestroyTexture(video_texture)
                            video_texture=sdl.SDL_CreateTexture(renderer,0x16362004,1,*video['size'])
                            if not video_texture:raise OSError(sdl.SDL_GetError().decode())
                            # Decoded video is photographic: smooth scaling.
                            if sharp_api:sdl.SDL_SetTextureScaleMode(video_texture,1)
                            video_size=video['size']
                        sdl.SDL_UpdateTexture(video_texture,None,ctypes.c_char_p(video['pixels']),video['pitch'])
                try:
                    (raw, pitch), complete, size = self.images.get_nowait()
                except queue.Empty:
                    # New frames wake this loop at once. Otherwise look for input
                    # 125 times a second; polling every millisecond used a third
                    # of a slow processor while nothing changed.
                    if not redraw:
                        self.wake.wait(.008);self.wake.clear()
                else:
                    latest_pixels = (raw, pitch)
                    latest_size = size
                    if self.video_enabled:osd_aperture=transparent_bounds(raw,size,pitch)
                    if size != texture_size:
                        sdl.SDL_DestroyTexture(texture)
                        texture = sdl.SDL_CreateTexture(renderer, 0x16862004, 1, *size)
                        if not texture: raise OSError(sdl.SDL_GetError().decode())
                        sdl.SDL_SetTextureBlendMode(texture,1)
                        if sharp_api:sdl.SDL_SetTextureScaleMode(texture,1)
                        texture_size = size
                    if sdl.SDL_UpdateTexture(texture, None, ctypes.c_char_p(raw), pitch):
                        raise OSError(sdl.SDL_GetError().decode())
                    redraw=True
                if central_status and central_status.update(latest_size):
                    if status_texture:sdl.SDL_DestroyTexture(status_texture);status_texture=None
                    if central_status.pixels:
                        status_texture=sdl.SDL_CreateTexture(renderer,0x16362004,1,1280,720)
                        if not status_texture:raise OSError(sdl.SDL_GetError().decode())
                        sdl.SDL_SetTextureBlendMode(status_texture,1)
                        if sharp_api:sdl.SDL_SetTextureScaleMode(status_texture,1)
                        sdl.SDL_UpdateTexture(status_texture,None,ctypes.c_char_p(central_status.pixels),1280*4)
                    redraw=True
                if redraw:settle.changed(time.monotonic())
                elif settle.repaint(time.monotonic()):redraw=True
                if redraw:
                    if sharp_api:sdl.SDL_SetRenderDrawColor(renderer,0,0,0,255)
                    sdl.SDL_RenderClear(renderer)
                    if video and video['visible'] and video_texture:
                        rect=Rect(*presentation_rect(video,osd_aperture,latest_size))
                        sdl.SDL_RenderCopy(renderer,video_texture,None,ctypes.byref(rect))
                    sdl.SDL_RenderCopy(renderer, texture, None, None)
                    if status_texture:sdl.SDL_RenderCopy(renderer,status_texture,None,None)
                    present_started=time.perf_counter()
                    sdl.SDL_RenderPresent(renderer)
                    presentation_times.append((time.perf_counter()-present_started)*1000)
                    frames += 1
                now = time.perf_counter()
                if now - last >= 1:
                    fence = 'completed UI draws' if complete is not None else 'unfenced capture'
                    engine='Linux translation' if self.session and self.session.get('linux_user') else 'Emulated TiVo'
                    title = f'OpenTiVo - {engine} | {frames / (now-last):.1f} display updates/s | {status}'
                    sdl.SDL_SetWindowTitle(window, title.encode())
                    if sys.platform=='linux':
                        from setup_linux_translation import data_root
                        report={'observed_at':time.monotonic(),'viewer_pid':os.getpid(),'window_fullscreen':fullscreen,
                            'viewer_release_sha256':hashlib.sha256(loaded_release or b'').hexdigest(),
                            'video_aperture':osd_aperture,
                            'presentation_video_rect':presentation_rect(video,osd_aperture,latest_size) if video else None,
                            'present_updates_per_second':frames/(now-last),
                            'received_video_frames_per_second':(self.video_received-received_previous)/(now-last),
                            'video_frames_overwritten_total':self.video_overwritten,
                            'render_present_mean_ms':sum(presentation_times)/max(1,len(presentation_times)),
                            'video_frame_counter':video.get('frames') if video else None,
                            'video_rect':video.get('rect') if video else None,
                            'source_fps':video.get('fps') if video else None,'ui_completed_count':complete}
                        path=data_root()/'viewer-presentation-stats.json';temporary=path.with_suffix('.'+str(os.getpid())+'.tmp')
                        temporary.write_text(json.dumps(report,indent=2));temporary.replace(path)
                    received_previous=self.video_received;presentation_times.clear()
                    last, frames = now, 0
            if reload_viewer:
                self.closed.set()
                if self.youtube:self.youtube.close()
                from setup_linux_translation import data_root
                (data_root()/'viewer-input-active').write_text('0')
                # exec succeeds before entering finally. SDL_Quit can block
                # indefinitely joining its Pulse hotplug thread; it is needed
                # for normal close, never for replacing this whole process.
                reexec_kiosk_viewer()
        finally:
            self.closed.set()
            if self.youtube:self.youtube.close()
            if sys.platform=='linux':
                from setup_linux_translation import data_root
                (data_root()/'viewer-input-active').write_text('0')
            video_plane.close()
            if backdrop:backdrop.close()
            if status_texture:sdl.SDL_DestroyTexture(status_texture)
            if app_texture:sdl.SDL_DestroyTexture(app_texture)
            if video_texture:sdl.SDL_DestroyTexture(video_texture)
            if texture:
                sdl.SDL_DestroyTexture(texture)
            if renderer:
                sdl.SDL_DestroyRenderer(renderer)
            if window:
                sdl.SDL_DestroyWindow(window)
            sdl.SDL_ShowCursor(1)
            sdl.SDL_Quit()
            self.stop_runtime(self.session)
