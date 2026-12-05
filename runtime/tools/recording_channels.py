"""The source channel of a Jellyfin DVR recording, for its channel logo (Release52).

Jellyfin keeps no ChannelId, name or number on recordings made from M3U/HLS
tuners (neither the API nor the recording .nfo carries it). The channel is
recovered from the guide instead: a title that currently airs on exactly one
channel name is attributed to that channel. Lookups run off the firmware's
request thread and are cached on disk; an unknown channel keeps the provider
logo rather than guessing.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import threading
import time
import uuid

RETRY_SECONDS = 6 * 3600
# One worker, retained across provider hot reloads.
_pool = globals().get('_pool') or ThreadPoolExecutor(max_workers=1, thread_name_prefix='recording-channel')


def _key(item):
    try:
        return uuid.UUID(str(item.get('Id'))).hex
    except (ValueError, TypeError, AttributeError):
        return None


def _title(item):
    title = item.get('SeriesName') if item.get('Type') == 'Episode' else item.get('Name')
    return str(title or '').strip()


def guide_channel_name(client, title):
    """The single channel name currently listing this exact title, else None."""
    page = client.get('Items', userId=client.user_id, searchTerm=title,
                      includeItemTypes='LiveTvProgram', recursive='true', limit=50,
                      fields='ChannelInfo', enableTotalRecordCount='false')
    wanted = title.casefold()
    names = {str(row.get('ChannelName')).strip() for row in page.get('Items') or []
             if str(row.get('Name') or '').strip().casefold() == wanted and row.get('ChannelName')}
    return names.pop() if len(names) == 1 else None


def logo_major(name, section, rows, has_logo):
    """Native channel number whose logo belongs to this channel name."""
    wanted = str(name or '').strip().casefold()
    if not wanted:
        return None
    majors = []
    for row in rows:
        number = row.get('number') if isinstance(row, dict) else None
        if (str(row.get('name') or '').strip().casefold() != wanted or not isinstance(number, list)
                or not number or type(number[0]) is not int or not 1 <= number[0] <= 65535):
            continue
        majors.append((row.get('provider') != section, number[0]))
    for _, major in sorted(majors):
        if has_logo(major):
            return major
    return None


class RecordingChannels:
    def __init__(self, source, path, clock=time.time, submit=None):
        self.source = source
        self.path = Path(path)
        self.clock = clock
        self.submit = submit or _pool.submit
        self.lock = threading.Lock()
        self.pending = set()
        try:
            value = json.loads(self.path.read_text(encoding='utf-8'))
            self.cache = value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            self.cache = {}

    def client(self, item):
        section = item.get('_server') or 'jellyfin'
        owner = dict(getattr(self.source, 'sources', [])).get(section, self.source)
        return getattr(owner, 'client', None)

    def name(self, item):
        """Cached channel name; schedules one background guide lookup on a miss."""
        if item.get('ChannelName'):
            return str(item['ChannelName'])
        key, title = _key(item), _title(item)
        if not key or not title:
            return None
        with self.lock:
            entry = self.cache.get(key) or {}
            if entry.get('name'):
                return entry['name']
            if key in self.pending or ('checked' in entry and self.clock() - entry['checked'] < RETRY_SECONDS):
                return None
            client = self.client(item)
            if client is None:
                return None
            self.pending.add(key)
        try:
            self.submit(self.lookup, key, title, client)
        except RuntimeError:
            with self.lock:
                self.pending.discard(key)
        return None

    def lookup(self, key, title, client):
        try:
            name = guide_channel_name(client, title)
        except (OSError, ValueError, KeyError, TypeError):
            name = None
        with self.lock:
            self.pending.discard(key)
            self.cache[key] = {'name': name, 'checked': self.clock()} if name else {'checked': self.clock()}
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                pending = self.path.with_suffix('.%d.tmp' % os.getpid())
                pending.write_text(json.dumps(self.cache, sort_keys=True), encoding='utf-8')
                os.chmod(pending, 0o600)
                pending.replace(self.path)
            except OSError:
                pass
        return name
