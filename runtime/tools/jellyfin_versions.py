"""Short version descriptions from the selected Jellyfin media source only."""
import re
import unicodedata

PREFIX = 'Version: '


def _positive(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 < value < 2**63 else None


def length(seconds):
    """1h 42m, 24m or 10s, as short as a menu row needs."""
    if seconds < 60:
        return f'{max(1, seconds)}s'
    hours, minutes = divmod(round(seconds / 60), 60)
    return f'{hours}h {minutes}m' if hours and minutes else f'{hours}h' if hours else f'{minutes}m'


def version_info(item, server=''):
    server = re.sub(r'[^A-Za-z0-9 ()+._-]', '', server)[:30].strip()
    media = next(iter(item.get('MediaSources') or []), {})
    streams = media.get('MediaStreams') or item.get('MediaStreams') or []
    video = next((s for s in streams if s.get('Type') == 'Video'), {})
    audio = [s for s in streams if s.get('Type') == 'Audio']
    selected = next((s for s in audio if s.get('Index') == media.get('DefaultAudioStreamIndex')),
                    audio[0] if audio else {})
    height = _positive(video.get('Height')) or _positive(media.get('Height'))
    parts = []
    edition = str(item.get('EditionName') or '').strip()
    if edition and not any(c in edition for c in '/\\:\r\n'):
        # Labels pass through the original ASCII JSON string reader. Never
        # display server paths, URLs, raw release filenames, or identifiers.
        edition = unicodedata.normalize('NFKD', edition).encode('ascii', 'ignore').decode()
        edition = re.sub(r'[^A-Za-z0-9 ()+._-]', '', edition)[:36].strip()
        if edition:
            parts.append(edition)
    # Menu rows are narrow: length, type and size tell copies apart first.
    ticks=_positive(media.get('RunTimeTicks')) or _positive(item.get('RunTimeTicks'))
    if ticks:
        parts.append(length(ticks//10_000_000))
    if str(media.get('VideoType') or '').lower() == 'iso':
        parts.append('Blu-ray' if str(media.get('IsoType') or '').lower() == 'bluray' else 'ISO')
    else:
        container = str(media.get('Container') or item.get('Container') or '').upper()
        if re.fullmatch(r'[A-Z0-9]{1,8}', container):
            parts.append(container)
    size = _positive(media.get('Size')) or _positive(item.get('Size'))
    if size:
        for divisor, suffix in ((10**9, 'GB'), (10**6, 'MB'), (10**3, 'KB')):
            if size >= divisor:
                parts.append(f'{size / divisor:.1f} {suffix}')
                break
        else:
            parts.append(f'{size} B')
    if server:
        parts.append('on ' + server)
    if height:
        scan = 'i' if video.get('IsInterlaced') is True else 'p' if (
            video.get('IsInterlaced') is False or re.search(r'\b'+str(height)+r'p\b',
                str(video.get('DisplayTitle') or ''), re.IGNORECASE)) else ''
        parts.append(str(height) + scan)
    codec = str(selected.get('Codec') or '').upper()
    channels = _positive(selected.get('Channels'))
    if re.fullmatch(r'[A-Z0-9_-]{1,12}', codec):
        audio_label = codec
        if channels:
            audio_label += f' {channels} ch'
        languages = {str(s.get('Language') or '').lower() for s in audio}
        languages.discard('')
        if len(languages) > 1:
            audio_label += ' multi audio'
        elif len(languages) == 1 and re.fullmatch(r'[a-z]{2,3}', next(iter(languages))):
            audio_label += ' ' + next(iter(languages)).upper()
        parts.append(audio_label)
    result = {'subtitle': PREFIX + (' / '.join(parts) if parts else 'Details unavailable')}
    if height:
        result['hdtv'] = height >= 720
    # Do not infer a resolution or language from a filename or title.
    return result


def _runtime(item):
    media = next(iter(item.get('MediaSources') or []), {})
    return _positive(media.get('RunTimeTicks')) or _positive(item.get('RunTimeTicks')) or 0


def _size(item):
    media = next(iter(item.get('MediaSources') or []), {})
    return _positive(media.get('Size')) or _positive(item.get('Size')) or 0


def _disc(item):
    media = next(iter(item.get('MediaSources') or []), {})
    return str(media.get('VideoType') or '').lower() in ('iso', 'bluray', 'dvd')


def best_first(items):
    """Complete versions first; loose pieces of a ripped disc last.

    A server can list every clip of a disc folder as its own copy of a film.
    The first offer is also the quick "Watch now" choice, so it must not be a
    menu loop or an extra. Nothing is hidden. Plain files lead disc images.
    """
    items = list(items)
    longest = max((_runtime(item) for item in items), default=0)
    def rank(item):
        runtime = _runtime(item)
        full = bool(longest) and runtime >= longest * .8
        return (not full, _disc(item) if full else False, 0 if full else -runtime, -_size(item))
    return sorted(items, key=rank)
