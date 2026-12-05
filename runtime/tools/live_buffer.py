"""Bounded compressed Live TV capture, independent of a paused/seeked reader."""
from collections import deque
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time

WINDOW_MS = 30 * 60 * 1000
MAX_BYTES = 1024 ** 3
BYTES_PER_MS = 4000
HTTP_DURATION_MS = 2_147_483_647


class BufferError(RuntimeError):
    pass


class TransportClock:
    """Read the remuxed transport PCR, including 33-bit wrap and split packets."""
    def __init__(self):
        self.tail = b''
        self.pid = None
        self.previous = self.origin = None
        self.ticks = 0

    def feed(self, data):
        data = self.tail + data
        count = len(data) // 188 * 188
        for at in range(0, count, 188):
            packet = data[at:at+188]
            if packet[0] != 0x47:
                raise BufferError('Invalid captured MPEG transport')
            pid = ((packet[1] & 31) << 8) | packet[2]
            if not packet[3] & 0x20 or packet[4] < 7 or not packet[5] & 0x10:
                continue
            if self.pid is None:
                self.pid = pid
            if pid != self.pid:
                continue
            p = packet[6:12]
            value = (p[0] << 25) | (p[1] << 17) | (p[2] << 9) | (p[3] << 1) | (p[4] >> 7)
            if self.previous is not None:
                delta = (value - self.previous + (1 << 32)) % (1 << 33) - (1 << 32)
                if 0 <= delta <= 90_000 * 60:
                    self.ticks += delta
            self.previous = value
        self.tail = data[count:]
        return data[:count], self.ticks // 90


class Capture:
    def __init__(self, directory, window_ms=WINDOW_MS, max_bytes=MAX_BYTES):
        self.directory = Path(tempfile.mkdtemp(prefix='capture-', dir=directory))
        self.condition = threading.Condition()
        self.clock = TransportClock()
        self.segments = deque()
        self.sequence = self.size = self.end_ms = 0
        self.window_ms, self.max_bytes = window_ms, max_bytes
        self.ended = False
        self.error = None

    @property
    def start_ms(self):
        return self.segments[0]['start'] if self.segments else 0

    def append(self, data):
        with self.condition:
            data, end_ms = self.clock.feed(data)
            if not data:
                return
            if not self.segments or end_ms - self.segments[-1]['start'] >= 2000:
                self.sequence += 1
                path = self.directory / str(self.sequence)
                file = path.open('x+b', buffering=0)
                path.chmod(0o600)
                self.segments.append(dict(sequence=self.sequence, path=path, file=file,
                                          start=self.end_ms, end=end_ms, size=0))
            segment = self.segments[-1]
            segment['file'].seek(0, 2)
            segment['file'].write(data)
            segment['size'] += len(data)
            segment['end'] = end_ms
            self.end_ms = end_ms
            self.size += len(data)
            while len(self.segments) > 1 and (self.end_ms - self.segments[0]['end'] > self.window_ms
                                             or self.size > self.max_bytes):
                old = self.segments.popleft()
                self.size -= old['size']
                old['file'].close()
                old['path'].unlink()
            self.condition.notify_all()

    def finish(self, error=None):
        with self.condition:
            self.ended, self.error = True, error
            self.condition.notify_all()

    def reader(self, milliseconds=0):
        return Reader(self, milliseconds)

    def close(self):
        self.finish()
        with self.condition:
            for segment in self.segments:
                segment['file'].close()
                segment['path'].unlink(missing_ok=True)
            self.segments.clear()
            self.directory.rmdir()


class Reader:
    def __init__(self, capture, milliseconds):
        self.capture = capture
        self.target = max(0, milliseconds)
        self.sequence = None
        self.offset = 0
        self.closed = False

    def read(self, timeout=30):
        capture = self.capture
        deadline = time.monotonic() + timeout
        with capture.condition:
            while not self.closed:
                segments = list(capture.segments)
                if segments:
                    if self.sequence is None:
                        target = max(capture.start_ms, min(self.target, capture.end_ms))
                        chosen = next((part for part in reversed(segments) if part['start'] <= target), segments[0])
                        self.sequence = chosen['sequence']
                    if self.sequence < segments[0]['sequence']:
                        self.sequence, self.offset = segments[0]['sequence'], 0
                    for segment in segments:
                        if segment['sequence'] < self.sequence:
                            continue
                        if segment['sequence'] > self.sequence:
                            self.sequence, self.offset = segment['sequence'], 0
                        if self.offset < segment['size']:
                            segment['file'].seek(self.offset)
                            data = segment['file'].read(min(188 * 256, segment['size'] - self.offset))
                            self.offset += len(data)
                            return data
                if capture.ended:
                    if capture.error:
                        raise BufferError('Live capture ended: '+type(capture.error).__name__)
                    return b''
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise BufferError('Live capture timed out')
                capture.condition.wait(min(.25, remaining))
        return b''

    def close(self):
        with self.capture.condition:
            self.closed = True
            self.capture.condition.notify_all()


class Producer:
    def __init__(self, pool, identity, client):
        self.pool, self.identity, self.client = pool, identity, client
        self.capture = Capture(pool.directory)
        self.source = None
        self.stream = None
        self.references = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name='Live TV capture', daemon=True)
        self.thread.start()

    def run(self):
        offset, short = 0., 0
        checked = exported = 0.
        try:
            while not self.stop.is_set():
                stream = self.pool.opener(self.client, self.identity, offset)
                self.stream, self.source = stream, stream.source
                try:
                    while not self.stop.is_set():
                        now = time.monotonic()
                        if now - checked >= 2:
                            checked = now
                            if not self.pool.allowed(self.identity):
                                raise BufferError('Channel is no longer available')
                        data = stream.read()
                        if not data:
                            break
                        self.capture.append(data)
                        if now - exported >= .25:
                            exported = now
                            self.pool.publish(self)
                    duration = max(0., float(getattr(stream, 'progress', {}).get('out_time_us', '0')) / 1e6)
                    infinite = (stream.source or {}).get('IsInfiniteStream')
                finally:
                    stream.close()
                    self.stream = None
                if self.stop.is_set() or not infinite:
                    break
                short = short + 1 if duration < 15 else 0
                if not duration or short >= 3:
                    raise BufferError('Live source repeatedly ended')
                offset += duration + .1
            self.capture.finish()
        except Exception as error:
            self.capture.finish(error)
        finally:
            self.pool.publish(self)

    def close(self):
        self.stop.set()
        if self.stream:
            # Interrupt a bounded pipe read without waiting for its timeout.
            try: self.stream._kill()
            except (OSError, AttributeError): pass
        self.capture.finish()


class Pool:
    def __init__(self, directory, opener, allowed=lambda identity: True, export=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.opener, self.allowed, self.export = opener, allowed, export
        self.lock = threading.RLock()
        self.active = None
        self.retired = []

    def get(self, identity, client):
        if not re.fullmatch(r'[0-9a-f]{32}', identity):
            raise BufferError('Invalid live channel')
        with self.lock:
            current = self.active
            # A provider/account change must never reuse another source's cache.
            key = (str(getattr(client, 'url', '')), str(getattr(client, 'user_id', '')))
            if current is None or current.identity != identity or current.key != key or current.capture.error:
                current = Producer(self, identity, client)
                current.key = key
                previous, self.active = self.active, current
                if previous:
                    previous.close()
                    self.retired.append(previous)
            current.references += 1
            self.cleanup()
            return current

    def release(self, producer):
        with self.lock:
            producer.references = max(0, producer.references - 1)
            self.cleanup()

    def cleanup(self):
        for producer in list(self.retired):
            if not producer.references and not producer.thread.is_alive():
                producer.capture.close()
                self.retired.remove(producer)

    def publish(self, producer):
        with self.lock:
            if producer is self.active and self.export:
                try:
                    self.export(producer.identity, producer.capture.start_ms, producer.capture.end_ms)
                except (OSError, ValueError, KeyError):
                    pass

    def close(self):
        with self.lock:
            producers = [*self.retired, *([self.active] if self.active else [])]
            self.active = None
        for producer in producers:
            producer.close()
        for producer in producers:
            producer.thread.join(5)
            if not producer.thread.is_alive():
                producer.capture.close()
