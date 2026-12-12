"""Payload-free, bounded observations from an existing FFmpeg stderr pipe.

No reader, proxy, playlist request or media process is created here. Segment
opens prove requested input overlap, not that identical pictures were shown.
URLs/headers/raw stderr never enter snapshots; only canonical path hashes and
numeric process/clock information are retained. Query tokens are discarded.
"""
from collections import OrderedDict, deque
import hashlib
import math
import re
import threading
import time
from urllib.parse import urlsplit

MAX_EVENTS = 128
MAX_GENERATIONS = 16
MAX_LINE = 16384
OPEN = re.compile(r"Opening '([^'\r\n]{1,8192})' for reading")
START = re.compile(r'\bDuration: [^,\r\n]{1,40}, start: ([-+]?\d+(?:\.\d+)?), bitrate:')
SEGMENTS = ('.ts', '.m4s', '.mp4', '.m4a', '.aac', '.cmfv', '.cmfa')


def segment_identity(value):
    """Keep no origin, query, fragment, username, password or path text."""
    try:
        path = urlsplit(value).path
        if not path.lower().endswith(SEGMENTS):
            return None
        return hashlib.sha256(path.encode('utf-8')).hexdigest()[:16]
    except (ValueError, UnicodeError):
        return None


class Registry:
    def __init__(self, clock=time.monotonic):
        self.clock = clock; self.lock = threading.Lock()
        self.generations = OrderedDict(); self.events = deque(maxlen=MAX_EVENTS)
        self.serial = 0; self.event_serial = 0

    def open(self, identity, offset, context=None):
        with self.lock:
            self.serial += 1; generation = self.serial
            source = hashlib.sha256(str(identity).encode()).hexdigest()[:16]
            context = context if type(context) is int and 0 <= context < 64 else None
            self.generations[generation] = {'generation': generation, 'source_identity': source,
                'tuner': context, 'opened_at': self.clock(), 'closed_at': None,
                'timestamp_offset': float(offset), 'process_id': None, 'exit_code': None,
                'input_start_seconds': None, 'first_output_time_seconds': None,
                'last_output_time_seconds': None, 'first_segment_event': None,
                'last_segment_event': None, 'segment_opens': 0}
            while len(self.generations) > MAX_GENERATIONS:
                retired = next((key for key, row in self.generations.items() if row['closed_at'] is not None), None)
                if retired is None:retired = next(iter(self.generations))
                self.generations.pop(retired)
            return Profile(self, generation)


class Profile:
    def __init__(self, registry, generation):
        self.registry = registry; self.generation = generation

    def process(self, pid):
        with self.registry.lock:
            row = self.registry.generations.get(self.generation)
            if row is not None and type(pid) is int and pid > 0:row['process_id'] = pid

    def observe(self, line):
        if not isinstance(line, str) or len(line) > MAX_LINE:return
        identity = None; start = None
        if 'Opening ' in line:
            match = OPEN.search(line)
            if match:identity = segment_identity(match[1])
        elif 'Duration:' in line:
            match = START.search(line)
            if match:
                try:start = float(match[1])
                except ValueError:pass
        if identity is None and start is None:return
        with self.registry.lock:
            row = self.registry.generations.get(self.generation)
            if row is None:return
            if start is not None and math.isfinite(start) and abs(start) < 2**53:
                if row['input_start_seconds'] is None:row['input_start_seconds'] = start
            if identity is not None:
                self.registry.event_serial += 1; number = self.registry.event_serial
                row['segment_opens'] += 1
                if row['first_segment_event'] is None:row['first_segment_event'] = number
                row['last_segment_event'] = number
                self.registry.events.append({'event': number, 'generation': self.generation,
                    'at': self.registry.clock(), 'segment_identity': identity})

    def output(self, microseconds):
        try:
            if len(str(microseconds)) > 24:return
            value = int(microseconds)
        except (ValueError, TypeError):return
        if abs(value) >= 2**63:return
        with self.registry.lock:
            row = self.registry.generations.get(self.generation)
            if row is None:return
            seconds = value/1_000_000
            if row['first_output_time_seconds'] is None:row['first_output_time_seconds'] = seconds
            row['last_output_time_seconds'] = seconds

    def close(self, exit_code=None):
        with self.registry.lock:
            row = self.registry.generations.get(self.generation)
            if row is None:return
            if row['closed_at'] is None:row['closed_at'] = self.registry.clock()
            if type(exit_code) is int:row['exit_code'] = exit_code

    def snapshot(self):
        with self.registry.lock:
            current = self.registry.generations.get(self.generation)
            if current is None:return {'schema': 1, 'generation': self.generation, 'expired': True}
            rows = [dict(row) for row in self.registry.generations.values()
                    if (row['source_identity'], row['tuner']) == (current['source_identity'], current['tuner'])]
            generations = {row['generation'] for row in rows}
            events = [dict(row) for row in self.registry.events if row['generation'] in generations]
            return {'schema': 1, 'generation': self.generation, 'generations': rows,
                    'segment_open_events': events, 'event_limit': MAX_EVENTS,
                    'observation': 'Segment requests only; no media payload or displayed-picture identity'}


REGISTRY = Registry()
