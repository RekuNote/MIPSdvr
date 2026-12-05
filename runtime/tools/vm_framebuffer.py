"""Read this runtime's original Nexus framebuffer directly from QEMU RAM.

Windows fast path: QMP identifies RAM owned by the selected QEMU process; the
guest publishes only its Nexus file's page map. Reads are bounded to that heap.
"""
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import re
import socket
import struct
import sys
import zlib
from PIL import Image


def qmp_ram(port):
    with socket.create_connection(('127.0.0.1', port), timeout=3) as connection:
        stream = connection.makefile('rb')
        if 'QMP' not in json.loads(stream.readline()):
            raise ValueError('Invalid QMP greeting')

        def request(command, arguments=None):
            message = {'execute': command, 'id': command}
            if arguments:
                message['arguments'] = arguments
            connection.sendall(json.dumps(message).encode() + b'\n')
            while True:
                reply = json.loads(stream.readline())
                if reply.get('id') == command:
                    if 'error' in reply:
                        raise ValueError('QMP command failed')
                    return reply['return']

        request('qmp_capabilities')
        text = request('human-monitor-command', {'command-line': 'info ramblock'})
    for line in text.splitlines():
        if line.split() and line.split()[0] == 'mips_malta.ram':
            values = [int(value, 16) for value in re.findall(r'0x[0-9a-fA-F]+', line)]
            if len(values) == 4:
                return values[3], values[1]
    raise ValueError('QEMU did not expose the Malta RAM block')


class VmFramebuffer:
    def __init__(self, session):
        if sys.platform != 'win32':
            raise OSError('Direct QEMU framebuffer reads currently support Windows')
        info = json.loads(Path(session['process_info']).read_text())
        self.base, self.size = qmp_ram(info['qmp_port'])
        with Path(session['scratch_disk']).open('rb') as source:
            magic, version, self.page_size, count = struct.unpack('>4sIII', source.read(16))
            if (magic, version, self.page_size, count) != (b'OTPM', 1, 4096, 12288):
                raise ValueError('Waiting for the Nexus page map')
            source.seek(64)
            self.pages = list(struct.unpack(f'>{count}Q', source.read(count * 8)))
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                        wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        self.kernel.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                                  ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        self.kernel.ReadProcessMemory.restype = wintypes.BOOL
        self.handle = self.kernel.OpenProcess(0x10 | 0x1000, False, info['pid'])
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            name, length = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
            if not self.kernel.QueryFullProcessImageNameW(self.handle, 0, name, ctypes.byref(length)):
                raise ctypes.WinError(ctypes.get_last_error())
            expected = Path(__file__).resolve().parents[1] / 'research/brf/boot/qemu/qemu-system-mips64.exe'
            if Path(name.value).resolve() != expected.resolve():
                raise ValueError('The runtime PID does not identify MIPSdvr QEMU')
            self.pages = [self.ram_offset(address) for address in self.pages]
        except Exception:
            self.close()
            raise
        self.previous = None
        self.span_cache = {}
        self.completed_frames = None

    def ram_offset(self, physical):
        if physical >= 0x80000000:
            physical -= 0x80000000
        if not 0 <= physical <= self.size - self.page_size:
            raise ValueError('Nexus page lies outside guest RAM')
        return physical

    def read_ram(self, offset, length):
        if not 0 <= offset <= offset + length <= self.size:
            raise ValueError('Read outside guest RAM')
        target = ctypes.create_string_buffer(length)
        received = ctypes.c_size_t()
        if not self.kernel.ReadProcessMemory(self.handle, self.base + offset, target, length,
                                             ctypes.byref(received)) or received.value != length:
            raise ctypes.WinError(ctypes.get_last_error())
        return target.raw

    def read_heap(self, offset, length):
        if not 0 <= offset <= offset + length <= len(self.pages) * self.page_size:
            raise ValueError('Read outside Nexus heap')
        key = (offset, length)
        spans = self.span_cache.get(key)
        remaining = length
        if spans is None:
            spans = []
        while remaining and key not in self.span_cache:
            page, inside = divmod(offset, self.page_size)
            size = min(remaining, self.page_size - inside)
            address = self.pages[page] + inside
            if spans and spans[-1][0] + spans[-1][1] == address:
                spans[-1] = (spans[-1][0], spans[-1][1] + size)
            else:
                spans.append((address, size))
            offset += size
            remaining -= size
        if key not in self.span_cache:
            if len(self.span_cache) >= 12:
                self.span_cache.clear()
            self.span_cache[key] = spans
        # Read directly into one output buffer, avoiding one allocation and
        # bytes copy per physical span plus the final join.
        target = ctypes.create_string_buffer(length)
        at = 0
        received = ctypes.c_size_t()
        for address, size in spans:
            if not self.kernel.ReadProcessMemory(self.handle, self.base + address,
                    ctypes.addressof(target) + at, size, ctypes.byref(received)) or received.value != size:
                raise ctypes.WinError(ctypes.get_last_error())
            at += size
        return target.raw

    def capture_pixels(self):
        present = self.read_heap(86356, 28)
        magic, sequence, pixels, pitch, width, height, count = struct.unpack('>7I', present)
        if magic == 0x4f544650 and (width, height) == (1280, 720):
            self.completed_frames = count
            token = ('present', sequence)
            if sequence & 1 or token == self.previous or not 5120 <= pitch <= 8192:
                return None
            raw = self.read_heap(pixels, pitch * height)
            if self.read_heap(86356, 28) != present:
                return None
            self.previous = token
            return raw, pitch
        header = self.read_heap(0, 86028)
        if struct.unpack_from('>I', header)[0] != 1:
            return None
        sequence = struct.unpack_from('>I', header, 8)[0]
        candidate = None
        for index in range(1024):
            at = 24588 + index * 60
            fmt, _, width, height = struct.unpack_from('>IIHH', header, at)
            if header[at + 56] and not header[at + 57] and (width, height) == (1280, 720) and fmt in (10, 11):
                pixels, _, pitch = struct.unpack_from('>III', header, at + 44)
                if pixels and pitch >= 5120:
                    candidate = (index, pixels, pitch)
        if not candidate:
            return None
        token = (sequence, *candidate)
        _, pixels, pitch = candidate
        raw = self.read_heap(pixels, pitch * 720)
        if struct.unpack('>I', self.read_heap(8, 4))[0] != sequence:
            return None
        # CPU-drawn DirectFB updates need not issue a Graphics2D checkpoint.
        # Check the native bytes as well, so those updates appear immediately.
        token = (*candidate, zlib.crc32(raw))
        if token == self.previous:
            return None
        self.previous = token
        return raw, pitch

    def capture(self):
        result = self.capture_pixels()
        if result:
            raw, pitch = result
            return Image.frombytes('RGBA', (1280, 720), raw, 'raw', 'ARGB', pitch, 1)

    def close(self):
        if getattr(self, 'handle', None):
            self.kernel.CloseHandle(self.handle)
            self.handle = None
