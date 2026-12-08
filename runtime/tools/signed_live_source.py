"""Refresh expiring Pluto URLs from the owner's explicitly configured feed.

Jellyfin hashes M3U URLs into channel IDs. Replacing the playlist whenever a
signature expires would therefore replace channels, guide references and DVR
associations. Resolve the transport only; keep Jellyfin's original identity.
Feed URLs and server associations live in private runtime data, never code.
"""
import base64
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

_LOCK = threading.Lock()
_CACHE = {}
_MAX_FEED = 2 * 1024 * 1024


def remember_feeds(server, playlists, *, data=None):
    """Called by the curator after publishing its verified configured tuners.

    This private map is generated on the user's installation. It is neither a
    default provider nor part of an installer payload.
    """
    if data is None:
        from setup_linux_translation import data_root
        data = data_root()
    target = Path(data) / 'live-source-feeds.private.json'
    try:
        prior = json.loads(target.read_text()).get('feeds', [])
    except FileNotFoundError:
        prior = []
    if not isinstance(prior, list) or len(prior) > 16:
        raise ValueError('Invalid private feed map')
    feeds = [feed for feed in prior if feed.get('server', '').rstrip('/') != server.rstrip('/')]
    for url in dict.fromkeys(playlists):
        value = urlsplit(url)
        if value.scheme == 'https' and value.hostname and not value.username and not value.password:
            feeds.append({'server': server.rstrip('/'), 'playlist': url})
    if len(feeds) > 16:
        raise ValueError('Feed map bound exceeded')
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix='.live-source-feeds-', dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
            json.dump({'feeds': feeds}, output)
        temporary.chmod(0o600)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def channel_id(path):
    value = urlsplit(path)
    if value.scheme != 'https' or value.hostname != 'ipv4.pluto.tv' or value.username or value.password:
        return None
    match = re.search(r'/channel/([0-9a-f]{24})/', value.path)
    return match.group(1) if match else None


def expires(path):
    token = parse_qs(urlsplit(path).query).get('jwt', [''])[0]
    if not token or len(token) > 8192:
        return None
    try:
        part = token.split('.')[1]
        value = json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4))).get('exp')
        return value if type(value) is int else None
    except (ValueError, IndexError, UnicodeError):
        return None


def link_id(path):
    """Channel of a stable short link that redirects to a freshly signed URL."""
    value = urlsplit(path)
    if value.scheme != 'https' or not value.hostname or value.username or value.password or value.query:
        return None
    match = re.fullmatch(r'/plu-([0-9a-f]{24})\.m3u8', value.path)
    return match.group(1) if match else None


class _Stay(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def follow_link(path, timeout):
    """Read one redirect without opening it. The caller checks channel and expiry."""
    try:
        with build_opener(_Stay).open(Request(path, headers={'User-Agent': 'Mozilla/5.0'}), timeout=timeout):
            return None
    except HTTPError as reply:
        with reply:
            return reply.headers.get('Location') if reply.code in (301, 302, 303, 307, 308) else None


def _feed_urls(body):
    result = {}
    for line in body.decode('utf-8-sig').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        identity = channel_id(line) or link_id(line)
        if identity:
            if identity in result and result[identity] != line:
                # An ambiguous mapping cannot safely identify a rendition.
                result[identity] = None
            else:
                result[identity] = line
        if len(result) > 4096:
            raise ValueError('Feed channel bound exceeded')
    return result


def refresh_source(path, server, *, data=None):
    identity = channel_id(path)
    expiry = expires(path)
    if not identity or expiry is None or expiry > time.time() + 120:
        return path
    if data is None:
        from setup_linux_translation import data_root
        data = data_root()
    try:
        feeds = json.loads((Path(data) / 'live-source-feeds.private.json').read_text()).get('feeds', [])
        if not isinstance(feeds, list) or len(feeds) > 16:
            return path
        matched = [feed for feed in feeds if feed.get('server', '').rstrip('/') == server.rstrip('/')]
        deadline = time.monotonic() + 8
        for feed in matched:
            url = feed.get('playlist', '')
            value = urlsplit(url)
            if value.scheme != 'https' or not value.hostname or value.username or value.password:
                continue
            key = (server.rstrip('/'), url)
            # Serialize the bounded download so concurrent tuner/player opens
            # share one refresh rather than flooding the configured provider.
            if not _LOCK.acquire(timeout=max(0, deadline - time.monotonic())):
                return path
            try:
                cached = _CACHE.get(key)
                if not cached or cached[0] <= time.monotonic():
                    try:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            return path
                        request = Request(url, headers={'User-Agent': 'MIPSdvr/0.1'})
                        with urlopen(request, timeout=remaining) as response:
                            body = response.read(_MAX_FEED + 1)
                        if len(body) > _MAX_FEED:
                            raise ValueError('Feed byte bound exceeded')
                        entries = _feed_urls(body)
                        cached = (time.monotonic() + 300, entries)
                    except (OSError, ValueError):
                        cached = (time.monotonic() + 30, {})
                    if len(_CACHE) >= 16:
                        _CACHE.clear()
                    _CACHE[key] = cached
                candidate = cached[1].get(identity)
            finally:
                _LOCK.release()
            if candidate and link_id(candidate):
                remaining = deadline - time.monotonic()
                candidate = follow_link(candidate, remaining) if remaining > 0 else None
                if not candidate or channel_id(candidate) != identity:
                    continue
            candidate_expiry = expires(candidate) if candidate else None
            if candidate_expiry is not None and candidate_expiry > time.time() + 120:
                print('OPENTE3_SIGNED_SOURCE_REFRESH matched=1', flush=True)
                return candidate
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return path
