"""A small native window displaying pixels drawn by the original TiVo binary."""
import json
import os
from pathlib import Path
import queue
import struct
import threading
import time
import tkinter as tk
from PIL import Image, ImageTk
from guest_console import execute
from tivo_remote import RemoteControl
from frame_receiver import HEADER, PIXEL_OFFSET, SIZE


def read_live_frame(path, previous):
    with Path(path).open('rb') as source:
        header = source.read(HEADER.size)
        if len(header) != HEADER.size:
            return previous, None
        magic, width, height, generation, timestamp = HEADER.unpack(header)
        if magic != b'OTFB' or generation & 1 or generation == previous or (width, height) != (1280, 720):
            return previous, None
        source.seek(PIXEL_OFFSET)
        pixels = source.read(SIZE - PIXEL_OFFSET)
        source.seek(0)
        if source.read(HEADER.size) != header or len(pixels) != SIZE - PIXEL_OFFSET:
            return previous, None
        return generation, Image.frombytes('RGBA', (width, height), pixels, 'raw', 'ARGB')


def read_frame(path):
    with Path(path).open('rb') as source:
        header = source.read(12 + 2048 * 12 + 1024 * 60)
        if len(header) < 86028 or struct.unpack_from('>I', header)[0] != 1:
            return None
        candidates = []
        start = 12 + 2048 * 12
        for index in range(1024):
            offset = start + index * 60
            if not header[offset + 56] or header[offset + 57]:
                continue
            fmt, _, width, height = struct.unpack_from('>IIHH', header, offset)
            if (width, height) != (1280, 720) or fmt not in (10, 11):
                continue
            pixels, _, pitch = struct.unpack_from('>III', header, offset + 44)
            if pixels and pixels + pitch * height <= os.fstat(source.fileno()).st_size:
                candidates.append((index + 1, pixels, pitch))
        if not candidates:
            return None
        # The primary client framebuffer is an external-memory alias. Stock
        # full-screen backgrounds own their pixel allocation and are excluded.
        number, pixels, pitch = max(candidates)
        source.seek(pixels)
        raw = source.read(pitch * 720)
        if len(raw) != pitch * 720:
            return None
        return Image.frombytes('RGBA', (1280, 720), raw, 'raw', 'ARGB', pitch, 1)


class Viewer:
    def __init__(self, start, stop):
        self.root = tk.Tk()
        self.root.title('OpenTiVo — Original TiVo firmware')
        self.root.configure(bg='black')
        self.events = queue.Queue()
        self.closed = threading.Event()
        self.keys = queue.Queue()
        self.session = None
        self.stop_runtime = stop
        toolbar = tk.Frame(self.root)
        toolbar.pack(fill='x')
        for title, key in [('TiVo', 'TIVO'), ('My Shows', 'NOWSHOWING'), ('Guide', 'GUIDE'),
                           ('Back', 'LEFT'), ('Select', 'SELECT')]:
            tk.Button(toolbar, text=title, command=lambda k=key: self.key(k), takefocus=False).pack(side='left')
        self.status = tk.StringVar(value='Starting TiVo firmware…')
        tk.Label(toolbar, textvariable=self.status, anchor='w').pack(side='left', padx=12)
        viewport = tk.Frame(self.root, bg='black', width=1280, height=720)
        viewport.pack()
        viewport.pack_propagate(False)
        self.screen = tk.Label(viewport, bg='black')
        self.screen.pack(fill='both', expand=True)
        bindings = {'Up': 'UP', 'Down': 'DOWN', 'Left': 'LEFT', 'Right': 'RIGHT',
                    'Return': 'SELECT', 'Escape': 'LEFT', 'BackSpace': 'LEFT',
                    'Home': 'TIVO', 't': 'TIVO', 'm': 'NOWSHOWING', 'M': 'NOWSHOWING', 'g': 'GUIDE',
                    'Prior': 'CHANNELUP', 'Next': 'CHANNELDOWN'}
        for event, key in bindings.items():
            self.root.bind(f'<{event}>', lambda e, k=key: self.keyboard_key(e,k))
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.after(100, self.update)
        threading.Thread(target=self.work, args=(start,), daemon=True).start()
        threading.Thread(target=self.dispatch_keys, daemon=True).start()
        from firmware_audio import receive
        threading.Thread(target=receive, args=(self.closed, lambda message: self.events.put(('audio', message))),
                         daemon=True).start()

    def keyboard_key(self,event,key):
        if key=='NOWSHOWING':
            # Native SiTextField input and any host editor keep ordinary M.
            if event.widget.winfo_class().lower() in ('entry','tentry','text','spinbox','tspinbox'):return
            from setup_linux_translation import data_root
            if (data_root()/'first-run-active').is_file():return
        self.key(key)

    def key(self, key):
        if self.session:
            self.keys.put(key)

    def dispatch_keys(self):
        remote = None
        last_key = 0
        while not self.closed.is_set():
            try:
                key = self.keys.get(timeout=0.1)
            except queue.Empty:
                if remote and time.monotonic() - last_key > 0.5:
                    remote.close()
                continue
            try:
                if remote is None:
                    remote = RemoteControl(self.session.get('remote_port', 31339))
                remote.press(key)
                last_key = time.monotonic()
            except OSError:
                self.events.put(('status', 'TiVo is starting…'))
        if remote:
            remote.close()

    def work(self, start):
        try:
            self.session = start(lambda message: self.events.put(('status', message)))
            if self.closed.is_set():
                self.stop_runtime(self.session)
                return
            self.events.put(('status', 'Arrows · Enter · Home/TiVo · M/My Shows · G/Guide'))
            generation = -1
            direct = None
            next_capture = time.monotonic()
            while not self.closed.is_set():
                try:
                    if self.session.get('direct_framebuffer'):
                        if direct is None:
                            if self.session.get('completed_frame_file'):
                                from present_server import CompletedFramebuffer
                                direct = CompletedFramebuffer(self.session['completed_frame_file'])
                            else:
                                from vm_framebuffer import VmFramebuffer
                                direct = VmFramebuffer(self.session)
                        frame = direct.capture()
                        if frame:
                            self.events.put(('image', frame))
                        # Include capture time in the 60 Hz budget. Sleeping
                        # 30 ms after every read capped presentation below 30 Hz.
                        next_capture += 1 / 60
                        now = time.monotonic()
                        if next_capture < now:
                            next_capture = now
                        self.closed.wait(max(0, next_capture - now))
                        continue
                    if self.session.get('frame_file'):
                        generation, frame = read_live_frame(self.session['frame_file'], generation)
                        if frame:
                            self.events.put(('image', frame))
                        self.closed.wait(0.05)
                        continue
                    # Export only the range containing the client framebuffer;
                    # the capture disk is separate from the Premiere image.
                    execute(self.session['console_port'],
                        '/bin/busybox dd if=/run/opente3-nexus-heap of=/dev/sdb bs=65536 count=384 2>/dev/null', 25)
                    frame = read_frame(self.session['scratch_disk'])
                    if frame:
                        self.events.put(('image', frame))
                except (OSError, ValueError, TimeoutError, ConnectionError):
                    self.events.put(('status', 'Waiting for TiVo firmware…'))
                self.closed.wait(0.75)
            if direct:
                direct.close()
        except Exception as exc:
            self.events.put(('status', f'Could not start: {exc}'))

    def update(self):
        latest = None
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == 'audio':
                # Audio readiness must not replace startup/navigation status.
                print(value, flush=True)
            elif kind == 'status':
                self.status.set(value)
            else:
                latest = value
        if latest is not None:
            self.photo = ImageTk.PhotoImage(latest)
            self.screen.configure(image=self.photo, width=1280, height=720)
        if not self.closed.is_set():
            self.root.after(8, self.update)

    def close(self):
        self.closed.set()
        self.root.destroy()
        threading.Thread(target=self.stop_runtime, args=(self.session,), daemon=False).start()

    def run(self):
        self.root.mainloop()
