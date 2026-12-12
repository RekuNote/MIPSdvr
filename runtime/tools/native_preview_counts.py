"""Optional counts for the existing native My Shows preview text setter."""
from pathlib import Path
import os
import tempfile
import time
import uuid


def episode_media_state(item):
    """Missing cached media facts are unknown, not proof of unavailability."""
    if (item.get('_metadata_only') or item.get('CanPlay') is False or
            item.get('PlayAccess') in ('None','Denied') or item.get('LocationType')=='Virtual' or
            any(item.get(key) is True for key in ('IsMissing','IsVirtualItem','IsPlaceHolder'))):
        return 'blocked'
    sources=item.get('MediaSources')
    if not isinstance(sources,list) or not sources:return 'unknown'
    incomplete=False
    for media in sources:
        if not isinstance(media,dict):incomplete=True;continue
        kind=str(media.get('VideoType') or '').lower()
        if kind in ('dvd','bluray') or kind=='iso' and str(media.get('IsoType') or '').lower()!='bluray':continue
        if media.get('SupportsDirectPlay') is False and media.get('SupportsTranscoding') is False:continue
        streams=media.get('MediaStreams') or item.get('MediaStreams')
        if not isinstance(streams,list) or not streams:incomplete=True;continue
        if any(isinstance(stream,dict) and stream.get('Type')=='Video' and not stream.get('IsAttachedPic') for stream in streams):return 'ready'
        incomplete=True
    return 'unknown' if incomplete else 'blocked'


def available_episodes(catalog, item):
    """Count a complete, authenticated episode page only after media checks."""
    if item.get('Type') != 'Series' or item.get('_metadata_only'):
        return -1, -1
    # A series is a directory; CanPlay=False can describe the container while
    # its authenticated episode rows remain playable.
    if (item.get('PlayAccess') in ('None', 'Denied') or
            any(item.get(key) is True for key in ('IsMissing', 'IsVirtualItem', 'IsPlaceHolder'))):
        return -1, -1
    listing = getattr(catalog, 'series_episodes', None)
    playable = getattr(catalog, 'episode_guide_availability', None)
    if not callable(listing) or not callable(playable):
        return -1, -1
    try:
        from native_preview_scan import request
        background=request(catalog,item)
        if background is not None:return background
        source = getattr(catalog, 'source', None)
        # MultiSource.source_for can probe every server when ownership is
        # unknown. This optional summary uses only an already known owner.
        series = uuid.UUID(item['Id']).hex
        if hasattr(source, 'sources') and series not in getattr(source, 'owner', {}):
            return -1, -1
        rows = listing(item)
        if getattr(rows, 'pending', False) or getattr(rows, 'total', 0) > len(rows) or len(rows) > 2000:
            return -1, -1
        return count_episode_rows(catalog,item,rows)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return -1, -1


def count_episode_rows(catalog,item,rows):
    """Pure final-count predicate, shared by complete pages and background scan."""
    from myshows_metadata import _hd
    try:
        series=uuid.UUID(item['Id']).hex;seen=set();high_definition=[];unknown=False
        for row in rows:
            if not isinstance(row, dict) or uuid.UUID(row.get('SeriesId', '')).hex != series:
                unknown=True;continue
            if item.get('_server') and row.get('_server', item['_server']) != item['_server']:
                unknown=True;continue
            if not catalog.episode_guide_availability(row):
                if episode_media_state(row)!='blocked':unknown=True
                continue
            key = row.get('_server', item.get('_server', '')), uuid.UUID(row['Id']).hex
            if key in seen:
                continue
            seen.add(key)
            high_definition.append(_hd(row))
        if unknown:return -1,-1
        hd = sum(value is True for value in high_definition) if all(type(value) is bool for value in high_definition) else -1
        return len(seen), hd
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return -1, -1


def write_counts(number, counts, directory=None):
    """Publish presentation facts; never change a Trio row or its title count."""
    if type(number) is not int or not 0 < number < 0x60000000:
        return
    if directory is None:
        from setup_linux_translation import data_root
        directory = data_root() / 'jellyfin/native-myshows-previews'
    directory = Path(directory)
    target = directory / f'{number}.counts'
    try:
        if target.is_symlink():
            return
        if counts is None:
            target.unlink(missing_ok=True)
            return
        recordings, available, hd = counts
        if (type(recordings) is not int or not 0 <= recordings <= 100000 or
                type(available) is not int or not -1 <= available <= 2000 or
                type(hd) is not int or not -1 <= hd <= recordings + max(0,available)):
            return
        if available==-1 and target.is_file() and target.stat().st_size<=128:
            # Keep a recently verified positive fact until its original
            # expiry. A pending refresh must not extend stale availability.
            try:
                prior=list(map(int,target.read_text().split()))
                if (len(prior)==4 and prior[0]==recordings and 0<prior[1]<=2000 and
                        -1<=prior[2]<=recordings+prior[1] and time.time()<prior[3]<=time.time()+300):return
            except (OSError,ValueError):pass
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        raw = f'{recordings} {available} {hd} {int(time.time()) + 120}\n'
        with tempfile.NamedTemporaryFile(mode='w', prefix='.counts-', dir=directory, delete=False) as output:
            pending = Path(output.name)
            output.write(raw)
        try:
            pending.chmod(0o600)
            os.replace(pending, target)
        finally:
            pending.unlink(missing_ok=True)
    except (OSError, ValueError, TypeError):
        pass
