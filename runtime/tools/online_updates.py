"""Optional WiFi release discovery and consent-only signed software download.

GitHub's stable release/tag is an availability hint, never installation trust.
The installed Ed25519 key authenticates software before the existing USB
transaction sees it. No Windows executable or embedded installer is run.
"""
import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from desktop_updates import atomic, private
from mct_update_resources import MAX_MCT, extract_software
from usb_update_manifest import InvalidRelease, PUBLIC_KEY, newer

LATEST = 'https://api.github.com/repos/RekuNote/MIPSdvr/releases/latest'
ASSET_NAME = 'MIPSdvr.Media.Creation.Tool.exe'
INTERVAL = 6*60*60
OFFLINE_RETRY = 30*60
MAX_STALE = 24*60*60
MAX_API = 1024*1024
TIMEOUT = 15
METADATA_DEADLINE = 45
DOWNLOAD_DEADLINE = 30*60
ASSET_HOSTS = {'api.github.com', 'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}


class OfferChanged(InvalidRelease):
    """The consented release was replaced or withdrawn; require new consent."""
    def __init__(self, release, etag=''):
        super().__init__('The available WiFi update changed. Reopen WiFi Update to review it.')
        self.release=cache_release(release)
        self.etag=clean_etag(etag)


class OfferUnavailable(InvalidRelease):
    """The metadata or asset disappeared before installation began."""


def available_call(operation, *args):
    try:
        return operation(*args)
    except urllib.error.HTTPError as error:
        if error.code not in (404, 410):
            raise
        error.close()
        raise OfferUnavailable('That WiFi update is no longer available.') from None


def safe_url(url, asset=False):
    if not isinstance(url, str) or len(url) > 16384 or any(ord(c) < 33 for c in url):
        raise InvalidRelease('Invalid update download URL')
    value = urllib.parse.urlsplit(url)
    if (value.scheme != 'https' or value.username or value.password or value.fragment or
            value.port not in (None, 443)):
        raise InvalidRelease('Invalid update download URL')
    if not asset:
        if url != LATEST:
            raise InvalidRelease('Invalid update metadata host')
    elif value.hostname not in ASSET_HOSTS:
        raise InvalidRelease('Invalid update download host')
    elif value.hostname == 'api.github.com' and (value.query or not re.fullmatch(r'/repos/RekuNote/MIPSdvr/releases/assets/[1-9]\d*', value.path)):
        raise InvalidRelease('Invalid update asset API path')
    elif value.hostname == 'github.com' and (value.query or not value.path.startswith('/RekuNote/MIPSdvr/releases/download/')):
        raise InvalidRelease('Invalid update asset path')
    return url


class Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, asset):
        super().__init__(); self.asset = asset

    def redirect_request(self, request, response, code, message, headers, new_url):
        safe_url(new_url, self.asset)
        return super().redirect_request(request, response, code, message, headers, new_url)


class GitHub:
    """Unauthenticated fixed-host HTTPS; no cookies, proxy credentials or tokens."""
    def open(self, url, headers=None, *, asset=False):
        safe_url(url, asset)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), Redirects(asset))
        request = urllib.request.Request(url, headers={
            'User-Agent': 'MIPSdvr-Software-Update/1', 'Accept': 'application/octet-stream' if asset else 'application/vnd.github+json',
            'Accept-Encoding': 'identity', **(headers or {})})
        return opener.open(request, timeout=TIMEOUT)

    def latest(self, etag=''):
        headers = {'If-None-Match': etag} if etag else {}
        try:
            with self.open(LATEST, headers) as response:
                chunks = []; length = 0; deadline = time.monotonic()+METADATA_DEADLINE
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Update metadata took too long')
                    chunk = response.read1(min(65536, MAX_API+1-length))
                    if not chunk:break
                    length += len(chunk)
                    if length > MAX_API:
                        raise InvalidRelease('Update metadata is too large')
                    chunks.append(chunk)
                value = json.loads(b''.join(chunks))
                if not isinstance(value, dict):
                    raise InvalidRelease('Invalid update metadata')
                return value, clean_etag(response.headers.get('ETag', '')), False
        except urllib.error.HTTPError as error:
            if error.code != 304:
                raise
            error.close()
            return None, etag, True

    def download(self, offer, destination, progress):
        length = offer['size']; done = 0; deadline = time.monotonic()+DOWNLOAD_DEADLINE
        if shutil.disk_usage(destination.parent).free < length+512*1024**2:
            raise OSError('Insufficient update download space')
        # Asset IDs are immutable. The browser URL can be replaced in place
        # while the native confirmation is open, so never download by tag URL.
        asset_url = 'https://api.github.com/repos/RekuNote/MIPSdvr/releases/assets/'+str(offer['asset_id'])
        with self.open(asset_url, asset=True) as response, destination.open('xb') as output:
            declared = response.headers.get('Content-Length')
            if response.status != 200 or declared is not None and int(declared) != length:
                raise InvalidRelease('Update download size differs')
            while True:
                if time.monotonic() > deadline:
                    raise TimeoutError('Update download took too long')
                chunk = response.read1(min(1024*1024, length-done+1))
                if not chunk:
                    break
                done += len(chunk)
                if done > length or done > MAX_MCT:
                    raise InvalidRelease('Update download is too large')
                output.write(chunk); progress(done, length)
            output.flush(); os.fsync(output.fileno())
        if done != length:
            raise InvalidRelease('Update download was interrupted')
        destination.chmod(0o600)


def clean_etag(value):
    return value if isinstance(value, str) and len(value) <= 200 and all(32 <= ord(c) < 127 for c in value) else ''


def release_offer(release, current):
    """Conservatively compare stable tag semver+sequence, with no build pin."""
    if not isinstance(release, dict) or release.get('draft') is not False or release.get('prerelease') is not False:
        return None
    tag = release.get('tag_name', '')
    match = re.fullmatch(r'v?((?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))-R([1-9]\d*)', tag) if isinstance(tag, str) and len(tag) <= 128 else None
    if not match:
        return None
    offer = {'version': match[1], 'release_sequence': int(match[2]), 'source': 'wifi'}
    if not newer(offer, current):
        return None
    assets = release.get('assets')
    if not isinstance(assets, list) or len(assets) > 100:
        return None
    matches = [a for a in assets if isinstance(a, dict) and a.get('name') == ASSET_NAME and a.get('state') == 'uploaded']
    if len(matches) != 1:
        return None
    asset = matches[0]; size = asset.get('size'); asset_id = asset.get('id')
    if type(size) is not int or not 0 < size <= MAX_MCT or type(asset_id) is not int or asset_id <= 0:
        return None
    expected = 'https://github.com/RekuNote/MIPSdvr/releases/download/'+tag+'/'+ASSET_NAME
    if asset.get('browser_download_url') != expected:
        return None
    offer.update(url=safe_url(expected, True), size=size, asset_id=asset_id, tag=tag,
                 updated_at=str(asset.get('updated_at', ''))[:64])
    offer['release_id'] = hashlib.sha256(json.dumps(offer, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return offer


def cache_release(value):
    """Persist only the public metadata used by the checker, never release prose."""
    fields = ('tag_name', 'draft', 'prerelease')
    result = {key: value.get(key) for key in fields}
    assets = value.get('assets')
    result['assets'] = [{key: row.get(key) for key in ('id', 'name', 'state', 'size', 'browser_download_url', 'updated_at')}
                        for row in assets[:100] if isinstance(row, dict)] if isinstance(assets, list) and len(assets) <= 100 else []
    return result


class Checker:
    """One nonblocking metadata request at startup, then every six hours."""
    def __init__(self, work, client=None, clock=time.time):
        self.work = Path(work); self.client = client or GitHub(); self.clock = clock
        self.lock = threading.Lock(); self.thread = None; self.next_check = 0; self.generation = 0
        self.cached = {}
        try:
            path = self.work/'online-check.json'; info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_API or
                    hasattr(os, 'geteuid') and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
                return
            value = json.loads(path.read_text())
            if isinstance(value, dict) and isinstance(value.get('release'), dict):
                self.cached = value
        except (OSError, ValueError, TypeError):
            pass

    def poll(self):
        with self.lock:
            if self.clock() < self.next_check or self.thread and self.thread.is_alive():
                return
            self.next_check = self.clock()+INTERVAL
            self.thread = threading.Thread(target=self.check, name='WiFi update metadata', daemon=True)
            try:
                self.thread.start()
            except RuntimeError:
                self.thread = None
                self.next_check = self.clock()+OFFLINE_RETRY

    def check(self):
        try:
            with self.lock:
                cached = dict(self.cached);generation=self.generation
            value, etag, unchanged = self.client.latest(clean_etag(cached.get('etag', '')))
            if unchanged:
                if not isinstance(cached.get('release'), dict):
                    raise InvalidRelease('Update cache is unavailable')
                value = cached['release']
            else:
                value = cache_release(value)
            self.remember(value,etag,generation)
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            # Network failure cannot withdraw USB media or prevent startup.
            # Do not log URLs, machine configuration or HTTP error bodies.
            with self.lock:
                if generation==self.generation:self.next_check = self.clock()+OFFLINE_RETRY

    def remember(self, release, etag='', generation=None):
        """An explicit fresh check supersedes an older background response."""
        with self.lock:
            if generation is not None and generation!=self.generation:return
            if generation is None:self.generation+=1
            updated={'checked_at':self.clock(),'etag':clean_etag(etag),'release':cache_release(release)}
            atomic(private(self.work)/'online-check.json',updated)
            self.cached=updated;self.next_check=self.clock()+INTERVAL

    def invalidate(self):
        with self.lock:
            self.generation+=1;self.cached={};self.next_check=0
            atomic(private(self.work)/'online-check.json',{})

    def candidate(self, current):
        with self.lock:
            value = dict(self.cached)
        try:
            age = self.clock()-value.get('checked_at', 0)
            if not 0 <= age <= MAX_STALE:
                return None
            return release_offer(value.get('release'), current)
        except (ValueError, TypeError, OverflowError):
            return None


def cleanup_downloads(work):
    """Remove abandoned owned UUID scratch only while update.lock is held."""
    work = Path(work); root = work/'online-downloads'
    try:
        for path in (work, root):
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or path.is_symlink():
                return
            if hasattr(os, 'geteuid') and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
                return
        resolved_root = root.resolve(strict=True)
        for folder in root.iterdir():
            if not re.fullmatch('[0-9a-f]{32}', folder.name):
                continue
            info = folder.lstat()
            if not stat.S_ISDIR(info.st_mode) or folder.is_symlink():
                continue
            if hasattr(os, 'geteuid') and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
                continue
            # Check the final absolute target before a recursive removal.
            # No cache, transaction, USB mount or user-media path is eligible.
            if folder.resolve(strict=True) != resolved_root/folder.name:
                continue
            shutil.rmtree(folder)
    except OSError:
        pass  # Optional scratch cleanup must not prevent USB recovery/startup.


@contextlib.contextmanager
def prepare(offer, current, firmware, report, *, work, client=None, public_key=PUBLIC_KEY):
    """Called only after native confirmation; feed verified software to Installer."""
    if offer.get('source') != 'wifi' or not newer(offer, current):
        raise InvalidRelease('The WiFi update is no longer newer')
    # Recreate the exact metadata identity before using a private offer.
    original = dict(offer); identity = original.pop('release_id', None)
    if hashlib.sha256(json.dumps(original, sort_keys=True, separators=(',', ':')).encode()).hexdigest() != identity:
        raise InvalidRelease('The confirmed WiFi update changed')
    safe_url(offer['url'], True)
    client=client or GitHub()
    report('validating',0,'Checking the latest available WiFi update')
    # The background offer may be hours old. A withdrawn/replaced release
    # must not be downloaded, and consent never transfers to its replacement.
    latest,etag,unchanged=available_call(client.latest,'')
    if unchanged or not isinstance(latest,dict):raise InvalidRelease('The latest WiFi update could not be verified')
    fresh=release_offer(latest,current)
    if fresh is None or fresh['release_id']!=offer['release_id']:raise OfferChanged(latest,etag)
    root = private(private(work)/'online-downloads')
    folder = root/uuid.uuid4().hex; folder.mkdir(mode=0o700)
    try:
        report('downloading', 0, 'Downloading the WiFi update')
        exe = folder/'media-tool.exe'
        available_call(client.download,offer,exe,
            lambda done, total: report('downloading', 85*done/max(1, total), 'Downloading the WiFi update'))
        report('validating', 0, 'Verifying the downloaded WiFi update')
        media = folder/'payload'
        release = extract_software(exe, media, current, firmware, expected=offer, public_key=public_key)
        exe.unlink()
        yield media, release
    finally:
        # Only this newly created private scratch folder is removed.
        if folder.parent == root:
            shutil.rmtree(folder)
