"""Short version descriptions from the selected Jellyfin media source only."""
import re
import unicodedata

PREFIX = 'Version: '


def _positive(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 < value < 2**63 else None


def version_info(item):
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
    if height:
        scan = 'i' if video.get('IsInterlaced') is True else 'p' if (
            video.get('IsInterlaced') is False or re.search(r'\b'+str(height)+r'p\b',
                str(video.get('DisplayTitle') or ''), re.IGNORECASE)) else ''
        parts.append(str(height) + scan)
    if str(media.get('VideoType') or '').lower() == 'iso':
        parts.append('Blu-ray ISO' if str(media.get('IsoType') or '').lower() == 'bluray' else 'ISO')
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
    ticks=_positive(media.get('RunTimeTicks')) or _positive(item.get('RunTimeTicks'))
    if ticks:
        minutes=max(1,round(ticks/600000000))
        parts.append(f'{minutes} min')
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
