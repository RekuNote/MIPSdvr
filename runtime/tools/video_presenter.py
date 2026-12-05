"""Bounded decoded-frame handoff; the callback owns presentation timing.

Frames retain their decoder planes until presented. No RGBA conversion or
pixel copy takes place in this queue. In-flight frames count against both
limits, so a slow display cannot create an unbounded decode backlog.
"""
from collections import deque
import threading


def frame_bytes(frame):
    sizes = [int(plane.buffer_size) for plane in frame.planes]
    size = sum(sizes)
    if not sizes or any(value < 0 for value in sizes) or size <= 0:
        raise ValueError('Invalid decoded frame storage')
    return size


class VideoPresenter:
    def __init__(self, present, *, max_frames=32, max_bytes=64 * 1024 * 1024):
        if max_frames < 1 or max_bytes < 1:
            raise ValueError('Invalid presentation queue limits')
        self.present = present
        self.max_frames, self.max_bytes = max_frames, max_bytes
        self.condition = threading.Condition()
        self.pending = deque()
        self.bytes = self.frames = self.inflight = 0
        self.peak_bytes = self.peak_frames = 0
        self.epoch = 0
        self.closed = self.finished = False
        self.error = None
        self.thread = threading.Thread(target=self.run, name='Nexus video clock', daemon=True)
        self.thread.start()

    def generation(self):
        with self.condition:
            return self.epoch

    def valid(self, generation):
        with self.condition:
            return not self.closed and generation == self.epoch

    def submit(self, frame, fps, sar, generation):
        size = frame_bytes(frame)
        if size > self.max_bytes:
            raise ValueError('Decoded frame exceeds presentation storage limit')
        with self.condition:
            while (not self.closed and not self.finished and generation == self.epoch
                   and (self.frames >= self.max_frames or self.bytes + size > self.max_bytes)):
                self.condition.wait()
            if self.closed or self.finished or generation != self.epoch:
                return False
            self.pending.append((frame, fps, sar, generation, size))
            self.frames += 1
            self.bytes += size
            self.peak_frames = max(self.peak_frames, self.frames)
            self.peak_bytes = max(self.peak_bytes, self.bytes)
            self.condition.notify_all()
            return True

    def _discard(self):
        while self.pending:
            self.bytes -= self.pending.popleft()[4]
            self.frames -= 1

    def reset(self):
        """Invalidate queued and in-flight pictures without ending this input."""
        with self.condition:
            self.epoch += 1
            self._discard()
            self.condition.notify_all()

    def finish(self):
        """Mark compressed-input EOF; present the final queued picture first."""
        with self.condition:
            self.finished = True
            self.condition.notify_all()

    def close(self, timeout=.25):
        with self.condition:
            self.closed = True
            self.epoch += 1
            self._discard()
            self.condition.notify_all()
        if self.thread is not threading.current_thread():
            self.thread.join(timeout)
        return not self.thread.is_alive()

    def wait(self, timeout):
        self.thread.join(timeout)
        return not self.thread.is_alive()

    def snapshot(self):
        with self.condition:
            return dict(queued_frames=len(self.pending), inflight_frames=self.inflight,
                        retained_frames=self.frames, retained_bytes=self.bytes,
                        peak_frames=self.peak_frames, peak_bytes=self.peak_bytes,
                        max_frames=self.max_frames, max_bytes=self.max_bytes,
                        failed=self.error is not None)

    def run(self):
        while True:
            with self.condition:
                while not self.pending and not self.closed and not self.finished:
                    self.condition.wait()
                if self.closed or not self.pending:
                    return
                frame, fps, sar, generation, size = self.pending.popleft()
                self.inflight = 1
            try:
                if self.valid(generation):
                    self.present(frame, fps, sar, generation=generation)
            except Exception as error:
                with self.condition:
                    if not self.closed:self.error = error
                    self.closed = True
                    self.epoch += 1
                    self._discard()
            finally:
                with self.condition:
                    self.frames -= 1
                    self.bytes -= size
                    self.inflight = 0
                    self.condition.notify_all()
                # Drop decoder-plane references before taking another frame.
                del frame
