"""Pace retained replacement-mux packets; discarded overlap has no clock cost."""
import threading
import time
from tuner_overlap import P, WRAP, fields, pcr


class Pacer:
    def __init__(self, stop=None, clock=time.monotonic):
        self.stop = stop if stop is not None else threading.Event()
        self.clock = clock
        self.pending = b''
        self.position = 0
        self.pid = self.last = self.due = None
        self.since_clock = 0
        self.held = b''

    def put(self, data):
        if self.position != len(self.pending) or len(data) % P:
            raise ValueError('Invalid paced transport boundary')
        self.pending, self.position = data, 0

    def take(self):
        if self.stop.is_set():
            return b''
        start = self.position
        while self.position < len(self.pending):
            packet = self.pending[self.position:self.position + P]
            pid, _ = fields(packet)
            self.position += P
            self.since_clock += P
            value = pcr(packet)
            if value is not None and (self.pid is None or pid == self.pid):
                if self.pid is None:
                    self.pid, self.due = pid, self.clock()
                else:
                    delta = (value - self.last + WRAP // 2) % WRAP - WRAP // 2
                    if not 0 <= delta <= 22500:
                        raise ValueError('Replacement mux PCR cadence changed')
                    # Never catch up after a slow read by bursting old debt.
                    self.due = max(self.due, self.clock() - .02) + delta / 90000
                self.last, self.since_clock = value, 0
                delay = self.due - self.clock()
                if delay > 0 and self.stop.wait(delay):
                    return b''
                result = self.held + self.pending[start:self.position]
                self.held = b''
                return result
            if self.since_clock > 2 * 1024 * 1024:
                raise ValueError('Replacement mux lacks bounded PCR cadence')
        self.held += self.pending[start:self.position]
        return None

    def finish(self):
        if self.stop.is_set():
            return b''
        if self.held and self.pid is None:
            raise ValueError('Replacement mux ended without PCR')
        result, self.held = self.held, b''
        return result

    @property
    def empty(self):
        return self.position == len(self.pending)
