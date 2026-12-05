"""Bounded payload-free diagnostics for native tuner source failures."""
from pathlib import Path
import re
import time
from urllib.error import HTTPError

_FILES = frozenset(('tuner_feeder.py', 'jellyfin_media.py', 'jellyfin_source.py',
                    'jellyfin_catalog.py', 'jellyfin_live.py', 'request.py',
                    'error.py', 'tuner_failure_diagnostics.py'))


def _identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]{0,79}', value) else 'unknown'


def summarize(error):
    """Do not stringify an exception: provider errors can contain credentials."""
    errors, frames, seen = [], [], set()
    while isinstance(error, BaseException) and id(error) not in seen and len(errors) < 4:
        seen.add(id(error))
        entry = {'type': _identifier(type(error).__name__)}
        if isinstance(error, HTTPError) and type(error.code) is int and 100 <= error.code <= 599:
            entry['http_status'] = error.code
        errors.append(entry)
        trace = error.__traceback__
        while trace is not None:
            code = trace.tb_frame.f_code
            filename = Path(code.co_filename).name
            if filename in _FILES:
                frames.append({'file': filename, 'function': _identifier(code.co_name),
                               'line': int(trace.tb_lineno)})
            trace = trace.tb_next
        error = error.__cause__ if error.__cause__ is not None else (
            None if error.__suppress_context__ else error.__context__)
    return {'exceptions': errors, 'traceback': frames[-8:]}


class FailureStats:
    """The owner already holds its tuner lock; no new locking or networking."""
    def __init__(self, interval=30):
        self.count = 0
        self.suppressed = 0
        self.last = None
        self.next_log = 0
        self.interval = interval

    def record(self, error, now=None):
        now = time.monotonic() if now is None else now
        self.count += 1
        self.last = summarize(error)
        if now < self.next_log:
            self.suppressed += 1
            return None
        self.next_log = now + self.interval
        return self.snapshot()

    def snapshot(self):
        return {'count': self.count, 'suppressed': self.suppressed, 'last': self.last}
