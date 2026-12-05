"""Regional presentation defaults for plain text captions, not authored styling."""
from pathlib import Path
import re

COUNTRY = Path('/etc/opentivo/country')
PLAIN_CODECS = frozenset(('subrip', 'srt', 'webvtt', 'vtt', 'mov_text', 'text', 'plain_text'))
UK_FONT = 'TiresiasScreenfont'


def plain_text_source(stream):
    return (str(stream.get('Codec') or '').casefold() in PLAIN_CODECS and
            stream.get('IsTextSubtitleStream') is not False)


def clean_plain_ass(data, stream):
    """Remove redundant CR before ASS line breaks in converted plain cues.

    Some server conversions retain the SRT carriage return before adding \\n
    or \\N. Keep the original soft/hard break tag and remove only that CR.
    libass renders that embedded CR as a missing glyph. Respect the actual
    Events Format (including five-column output); change only Text in valid
    Dialogue records, preserving all other bytes and original ASS/bitmap data.
    """
    if not plain_text_source(stream):
        return data
    allowed = {b'layer', b'marked', b'start', b'end', b'style', b'name', b'actor',
               b'marginl', b'marginr', b'marginv', b'effect', b'text'}
    clock = re.compile(rb'\d{1,3}:[0-5]\d:[0-5]\d\.\d{2,3}')
    in_events = False
    schema = None
    result = []
    for line in data.split(b'\n'):
        record = line.removeprefix(b'\xef\xbb\xbf').strip(b' \t\r')
        if record.startswith(b'['):
            in_events = record.lower() == b'[events]'
            schema = None
        elif in_events and re.match(rb'format\s*:', record, re.I):
            candidate = [field.strip().lower() for field in record.split(b':', 1)[1].split(b',')]
            schema = (candidate if 5 <= len(candidate) <= len(allowed) and
                      candidate[-1] == b'text' and len(set(candidate)) == len(candidate) and
                      {b'start', b'end', b'style'}.issubset(candidate) and
                      set(candidate).issubset(allowed) else None)
        elif in_events and schema and re.match(rb'dialogue\s*:', record, re.I):
            prefix, separator, payload = line.partition(b':')
            fields = payload.split(b',', len(schema) - 1)
            if (len(fields) == len(schema) and
                    all(clock.fullmatch(fields[schema.index(name)].strip()) for name in (b'start', b'end'))):
                fields[-1] = fields[-1].replace(b'\r\\N', b'\\N').replace(b'\r\\n', b'\\n')
                line = prefix + separator + b','.join(fields)
        result.append(line)
    return b'\n'.join(result)


def font_directory():
    """Use the user's original VHD caption font without shipping a font copy.

    The original file has family TiresiasScreenfont and a Regular face. ASS
    Bold=1 selects an installed bold face where available, otherwise libass
    emboldens this face. Without the VHD font libass can use an installed copy
    or its normal system fallback; no replacement font is labelled Screenfont.
    """
    from setup_linux_translation import data_root
    directory = data_root() / 'linuxfs/firmware/tvlib/font/dtvcc'
    try:
        return directory if (directory / 'TiresiasScreenfont.ttf').is_file() else None
    except OSError:
        return None


def uk_region(country_path=None):
    try:
        return Path(country_path or COUNTRY).read_text().strip().casefold() == 'united kingdom'
    except OSError:
        return False


def _script_size(path):
    # Jellyfin/FFmpeg supply ASS coordinates even for converted SRT/WebVTT.
    # Read only its bounded header; do not rewrite dialogue, tags or cue times.
    with Path(path).open(encoding='utf-8-sig', errors='replace') as source:
        header = source.read(65536).split('[Events]', 1)[0]
    result = []
    for name, default in (('PlayResX', 384), ('PlayResY', 288)):
        match = re.search(r'^\s*' + name + r'\s*:\s*(\d+)\s*$', header, re.M | re.I)
        value = int(match[1]) if match else default
        result.append(value if 1 <= value <= 8192 else default)
    return result


def _aspect(media_source):
    for stream in (media_source or {}).get('MediaStreams', []):
        if stream.get('Type') != 'Video':
            continue
        try:
            width, height = int(stream.get('Width') or 0), int(stream.get('Height') or 0)
            if 0 < width <= 16384 and 0 < height <= 16384:
                return width / height
        except (TypeError, ValueError):
            pass
    return 16 / 9


def force_style(path, stream, media_source=None, *, country_path=None):
    """UK defaults for unstyled text; return None for existing source styling.

    Source ASS/SSA and TTML keep their authored layout. Bitmap subtitles cannot
    be restyled. ASS inline colours/position tags originating in a plain text
    source retain their normal override priority over these style defaults.
    """
    if not uk_region(country_path) or not plain_text_source(stream):
        return None
    width, height = _script_size(path)
    aspect = _aspect(media_source)
    # BBC online guidance: landscape text within ~68% width; 4:3/square and
    # vertical video may use up to 90%. Conservative padding stays inside that
    # area. The lower placement follows its example region ending at 84%.
    margin = .16 if aspect > 1.4 else .06
    vertical = aspect < .8
    # With libass's proportional sans-serif metrics this gives approximately
    # 7.5% line height (4.2% in portrait), within the BBC presentation range.
    font_size = height * (.042 if vertical else .075)
    outline = height * (.004 if vertical else .0055)
    values = (
        ('Fontname', UK_FONT), ('Fontsize', f'{font_size:.3f}'),
        ('Bold', '1'), ('PrimaryColour', '&H00FFFFFF'),
        ('OutlineColour', '&H00000000'), ('BackColour', '&H00000000'),
        ('BorderStyle', '3'), ('Outline', f'{outline:.3f}'), ('Shadow', '0'),
        ('Alignment', '2'), ('MarginL', str(round(width * margin))),
        ('MarginR', str(round(width * margin))), ('MarginV', str(round(height * .16))),
    )
    return ','.join(name + '=' + value for name, value in values)
