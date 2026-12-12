"""Exact native DVR folder artwork receipts; no recording/RFI construction.

The original MyShowsItem schema has no image field. Only the existing native
collection's account-scoped, registered artwork proxy images are supplied to
its original Collection image parser. IDs, title and navigation stay native.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
import unicodedata
from urllib.parse import urlsplit

TTL = 3600
MAX_JSON = 32768


def identity(item):
    if (not isinstance(item, dict) or item.get('type') != 'myShowsItem' or
            item.get('isFolder') is not True or item.get('collectionType') != 'series'):
        return None
    match = re.fullmatch(r'tivo:cl\.([1-9][0-9]{0,9})', str(item.get('myShowsItemId', '')))
    if not match or not 0 < int(match[1]) < 0x20000000 or item.get('collectionId') != match[0]:
        return None
    return int(match[1])


def _atomic(path, raw):
    if path.is_symlink():return False
    if path.is_file() and path.stat().st_size <= MAX_JSON+192 and path.read_bytes() == raw:return True
    with tempfile.NamedTemporaryFile(prefix='.native-art-', dir=path.parent, delete=False) as stream:
        pending = Path(stream.name); stream.write(raw)
    try:
        pending.chmod(0o600); os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)
    return True


def scope(item, owner, directory):
    """Revoke the previous account before any pending/failed metadata return."""
    number = identity(item)
    if number is None:return None
    directory = Path(directory)
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if directory.is_symlink():return None
        marker = directory/f'{number}.native-account'
        receipt = directory/f'{number}.native-art'
        from jellyfin_library_cache import account_key
        account = account_key(owner.client) if owner is not None else None
        if not isinstance(account, str) or not re.fullmatch('[0-9a-f]{64}', account):
            for path in (marker, receipt):
                if not path.is_symlink():path.unlink(missing_ok=True)
            return None
        raw = f'1 {number} {account}\n'.encode('ascii')
        if marker.is_symlink():return None
        previous = marker.read_bytes() if marker.is_file() and marker.stat().st_size <= 128 else None
        if previous != raw:
            if not receipt.is_symlink():receipt.unlink(missing_ok=True)
            if not _atomic(marker, raw):return None
        return account
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def publish(item, collection, owner, artwork, directory, *, metadata_key, lookup_title, proxy_title=None, now=None):
    """Write a fresh image-only receipt from this account's exact lookup key."""
    account = scope(item, owner, directory); number = identity(item)
    if account is None or number is None or not isinstance(collection, dict):return False
    if (collection.get('type') != 'collection' or collection.get('collectionType') != 'series' or
            collection.get('collectionId') != item['collectionId']):return False
    title = re.sub(r'[^\w]+', ' ', unicodedata.normalize('NFKC', str(lookup_title)).casefold()).strip()
    expected_metadata = hashlib.sha256(json.dumps((account, 'Series', title, None)).encode()).hexdigest()
    if metadata_key != expected_metadata:return False
    try:
        # Match Artwork.register_future's existing account-keyed proxy. Do
        # not register/fetch another image or accept an arbitrary proxy key.
        from jellyfin_artwork import profile_version
        proxy = hashlib.md5((profile_version(str(lookup_title if proxy_title is None else proxy_title))+
                            ':native-provider:'+metadata_key).encode()).hexdigest()
        if artwork is None or proxy not in getattr(artwork, 'allowed', ()):
            return False
        images = []
        for picture in (collection.get('image') or [])[:8]:
            if not isinstance(picture, dict):continue
            value = urlsplit(str(picture.get('imageUrl') or ''))
            if (value.scheme != 'http' or value.hostname not in ('10.0.2.2', '127.0.0.1') or
                    value.port != 11405 or value.path != f'/art/{proxy}.jpg' or value.query or
                    value.fragment or value.username or value.password or
                    picture.get('imageType') not in ('showcaseBanner', 'tvShowSeriesLogo', 'moviePoster')):
                continue
            images.append({key: picture[key] for key in ('type', 'imageType', 'imageUrl', 'width', 'height') if key in picture})
        if not images:return False
        payload = {'type': 'collection', 'collectionId': item['collectionId'], 'collectionType': 'series',
                   'title': collection.get('title') or item.get('title', ''), 'image': images}
        raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        if len(raw) > MAX_JSON:return False
        checked_at = int(time.time() if now is None else now)
        expires = checked_at+TTL
        header = f'1 {number} {number} {expires} {account}\n'.encode('ascii')
        target = Path(directory)/f'{number}.native-art'
        # Presentation receipts can be regenerated; retain an identical
        # current one rather than write on every native menu response.
        if target.is_file() and not target.is_symlink() and target.stat().st_size <= MAX_JSON+192:
            old_header, separator, old_payload = target.read_bytes().partition(b'\n')
            fields = old_header.decode('ascii', errors='replace').split()
            if (separator and len(fields)==5 and fields[:3]==['1',str(number),str(number)] and
                    fields[4]==account and fields[3].isdigit() and
                    checked_at+TTL//2 <= int(fields[3]) <= checked_at+TTL and old_payload==raw):
                return True
        return _atomic(target, header+raw)
    except (OSError, ValueError, TypeError, AttributeError):
        return False
