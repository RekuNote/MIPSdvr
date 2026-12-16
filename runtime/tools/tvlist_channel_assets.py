"""Portable UUID-owned channel logos and custom display numbers.

Only fixed owned cache/settings paths are writable. The caller journals the
serializable before/after plan before apply, and recovers it on outer rollback.
Native channel assignments, databases, recordings and source links are untouched.
"""
import base64
import io
import json
from pathlib import Path
import re
import struct
import zlib

import channel_numbers as numbers

MAX_CHANNELS = numbers.MAX_CHANNELS
MAX_PNG_BYTES = 1024 * 1024
MAX_IMAGE_PIXELS = 4194304
MAX_TOTAL_BYTES = 20 * 1024 * 1024
MAX_TOTAL_PIXELS = 64 * 1024 * 1024
MAX_PLAN_BYTES = 64 * 1024 * 1024
OWNERS = 'jellyfin/logos/owners.json'
PREFERENCES = 'jellyfin/channel-number-preferences.json'
PENDING = 'jellyfin/tvlist-channel-assets-pending.json'
PROMOTION = 'jellyfin/tvlist-channel-assets-promotion.json'
VISIBILITY = 'jellyfin/tvlist-channel-visibility.json'
_PNG_END = b'\x00\x00\x00\x00IEND\xaeB`\x82'


def _error():
    return ValueError('The .TVLIST channel logos or custom numbers are invalid.')


def _decode(value, limit):
    if not isinstance(value, str) or len(value) > 4 * ((limit + 2) // 3):
        raise _error()
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, UnicodeError):
        raise _error() from None
    if len(raw) > limit:
        raise _error()
    return raw


def _png(raw, *, normalize=False):
    from PIL import Image
    if (not 45 <= len(raw) <= MAX_PNG_BYTES or raw[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'
            or raw[-12:] != _PNG_END):
        raise _error()
    width, height = struct.unpack('>II', raw[16:24])
    if not 0 < width <= 4096 or not 0 < height <= 4096 or width * height > MAX_IMAGE_PIXELS:
        raise _error()
    position = 8
    while position < len(raw):
        if position + 12 > len(raw):
            raise _error()
        size = struct.unpack('>I', raw[position:position + 4])[0]
        end = position + size + 12
        if end > len(raw) or zlib.crc32(raw[position + 4:end - 4]) != struct.unpack('>I', raw[end - 4:end])[0]:
            raise _error()
        if raw[position + 4:position + 8] == b'IEND' and end != len(raw):
            raise _error()
        position = end
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.format != 'PNG' or getattr(image, 'n_frames', 1) != 1:
                raise _error()
            image.verify()
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            if normalize:
                output = io.BytesIO()
                image.convert('RGBA').save(output, 'PNG')
                raw = output.getvalue()
    except (OSError, SyntaxError, ValueError):
        raise _error() from None
    if len(raw) > MAX_PNG_BYTES:
        raise _error()
    return raw, width * height


def _prefs(value):
    value = numbers.preferences(value)
    if value['mode'] != 'custom':
        raise _error()
    return {**value, 'overrides': {key: list(pair) for key, pair in value['overrides'].items()}}


def validate_assets(bundle):
    if (not isinstance(bundle, dict) or not {'version','logos'}<=set(bundle) or set(bundle)-{'version','logos','numbers','visibility'}
            or type(bundle.get('version')) is not int or bundle['version'] != 1
            or not isinstance(bundle['logos'], list) or len(bundle['logos']) > MAX_CHANNELS):
        raise _error()
    result = {'version': 1, 'logos': []}
    seen = set(); total = pixels = 0
    for row in bundle['logos']:
        if not isinstance(row, dict) or set(row) != {'id', 'png'}:
            raise _error()
        identity = numbers.channel_id(row['id'])
        if identity in seen:
            raise _error()
        seen.add(identity)
        raw, area = _png(_decode(row['png'], MAX_PNG_BYTES), normalize=True)
        total += len(raw); pixels += area
        if total > MAX_TOTAL_BYTES or pixels > MAX_TOTAL_PIXELS:
            raise _error()
        result['logos'].append({'id': identity, 'png': base64.b64encode(raw).decode('ascii')})
    result['logos'].sort(key=lambda row: row['id'])
    if 'numbers' in bundle:
        result['numbers'] = _prefs(bundle['numbers'])
    if 'visibility' in bundle:
        from tvlist_channel_visibility import validate
        result['visibility']=validate(bundle['visibility'])
    return result


def _json(raw):
    def pairs(rows):
        result = {}
        for key, value in rows:
            if key in result:
                raise _error()
            result[key] = value
        return result
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs)
    except (UnicodeError, ValueError, RecursionError):
        raise _error() from None


def _major(value):
    if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{0,4}', value) or int(value) > 65535:
        raise _error()
    return value


def _owners(value):
    if not isinstance(value, dict) or len(value) > MAX_CHANNELS:
        raise _error()
    return {_major(key): numbers.channel_id(identity) for key, identity in value.items()}


def _allowed(relative):
    if relative in (OWNERS, PREFERENCES, PENDING, VISIBILITY):
        return True
    match = re.fullmatch(r'jellyfin/logos/(?:original/)?([1-9][0-9]{0,4})\.(png|identity)', relative or '')
    return bool(match and int(match[1]) <= 65535 and (match[2] == 'png' or '/original/' in relative))


def _path(data, relative, *, lineup=False, internal=False):
    if (not _allowed(relative) and not (lineup and relative == 'jellyfin/import-channels.json')
            and not (internal and relative == PROMOTION)):
        raise _error()
    path = Path(data).resolve()
    for part in relative.split('/'):
        path = path / part
        if path.is_symlink():
            raise ValueError('A channel asset cache path needs attention.')
    return path


def _read(data, relative, limit=32 * 1024 * 1024, *, lineup=False):
    path = _path(data, relative, lineup=lineup)
    try:
        if not path.is_file() or path.stat().st_size > limit:
            if not path.exists():
                return None
            raise _error()
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _saved(data, relative, default, *, lineup=False):
    raw = _read(data, relative, lineup=lineup)
    return default if raw is None else _json(raw)


def _wire(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + '\n').encode('utf-8')


def _legacy_gif(raw):
    if not 13 <= len(raw) <= MAX_PNG_BYTES or raw[:6] not in (b'GIF87a', b'GIF89a'):
        return False
    width, height = struct.unpack('<HH', raw[6:10])
    return 0 < width <= 4096 and 0 < height <= 4096 and width * height <= MAX_IMAGE_PIXELS


def _cached_png(data, major, identity, owners, raw):
    # Older provider responses kept GIF bytes under the original .png name.
    # Prefer the native mark only with the same UUID owner. Orphan stamped
    # originals use their own bounded first frame, never another UUID's mark.
    if _legacy_gif(raw):
        if owners.get(major) == identity:
            prepared = _read(data, 'jellyfin/logos/' + major + '.png', MAX_PNG_BYTES)
            if prepared is not None:
                try:
                    return _png(prepared, normalize=True)[0]
                except ValueError:
                    pass
        from PIL import Image
        try:
            with Image.open(io.BytesIO(raw)) as image:
                if image.format != 'GIF' or image.width * image.height > MAX_IMAGE_PIXELS:
                    raise _error()
                image.seek(0); image.load()
                output = io.BytesIO(); image.convert('RGBA').save(output, 'PNG')
                raw = output.getvalue()
        except (OSError, SyntaxError, ValueError):
            raise _error() from None
    return _png(raw, normalize=True)[0]


def _cached_logos(data, owners, only=None):
    found = {}
    for major, identity in sorted(owners.items()):
        if only is not None and identity not in only:
            continue
        original = 'jellyfin/logos/original/' + major
        stamp = _read(data, original + '.identity', 100)
        raw = _read(data, original + '.png', MAX_PNG_BYTES) if stamp == identity.encode('ascii') else None
        if raw is None:
            raw = _read(data, 'jellyfin/logos/' + major + '.png', MAX_PNG_BYTES)
        if raw is not None:
            found[identity] = _cached_png(data, major, identity, owners, raw)
    folder = _path(data, 'jellyfin/logos/original/1.png').parent
    if folder.exists():
        files = list(folder.glob('*.identity'))
        if len(files) > MAX_CHANNELS:
            raise _error()
        for path in sorted(files):
            major = _major(path.stem)
            raw_id = _read(data, 'jellyfin/logos/original/' + major + '.identity', 100)
            identity = numbers.channel_id(raw_id.decode('ascii') if raw_id else '')
            if only is not None and identity not in only:
                continue
            raw = _read(data, 'jellyfin/logos/original/' + major + '.png', MAX_PNG_BYTES)
            if raw is not None:
                found[identity] = _cached_png(data, major, identity, owners, raw)
    return found


def export_assets(data):
    """Export every UUID-owned cached logo, including temporarily absent channels."""
    found = _cached_logos(data, _owners(_saved(data, OWNERS, {})))
    pending=validate_assets(_saved(data,PENDING,{'version':1,'logos':[]}))
    found.update({row['id']:_decode(row['png'],MAX_PNG_BYTES) for row in pending['logos']})
    result = {'version': 1, 'logos': [{'id': identity, 'png': base64.b64encode(raw).decode('ascii')}
                                   for identity, raw in found.items()]}
    preferences = numbers.preferences(_saved(data, PREFERENCES, None))
    if preferences['mode'] == 'custom' or 'numbers' in pending:
        result['numbers'] = {'version':1,'mode':'custom','overrides':{**preferences['overrides'],**pending.get('numbers',{}).get('overrides',{})}}
    from tvlist_channel_visibility import export
    visibility=export(data)
    if visibility:result['visibility']=visibility
    return validate_assets(result)


def prepare_assets(data, bundle, entries=None):
    """No writes. Return a fixed-path plan; empty before/after maps mean no-op."""
    bundle = validate_assets(bundle)
    pending = validate_assets(_saved(data, PENDING, {'version': 1, 'logos': []}))
    if entries is None:
        entries = _saved(data, 'jellyfin/import-channels.json', [], lineup=True)
    entries = list(entries); crosswalk = numbers.Crosswalk(entries)
    owners = _owners(_saved(data, OWNERS, {})); updated_owners = dict(owners)
    preferences = numbers.preferences(_saved(data, PREFERENCES, None))
    plan = {'version': 1, 'before': {}, 'after': {}}
    def put(relative, raw):
        before = _read(data, relative)
        if before == raw:
            return
        plan['before'][relative] = None if before is None else base64.b64encode(before).decode('ascii')
        plan['after'][relative] = None if raw is None else base64.b64encode(raw).decode('ascii')
    all_logos = {row['id']: row for row in pending['logos']}
    all_logos.update({row['id']: row for row in bundle['logos']})
    held = {'version': 1, 'logos': []}
    major_counts = {}
    for channel in crosswalk.by_id.values():
        major = channel.native_number[0]; major_counts[major] = major_counts.get(major, 0) + 1
    absent = {identity for identity in all_logos if identity not in crosswalk.by_id}
    cached_absent = _cached_logos(data, owners, absent) if absent else {}
    for identity, row in sorted(all_logos.items()):
        channel = crosswalk.by_id.get(identity)
        if channel is None or major_counts[channel.native_number[0]] != 1:
            if cached_absent.get(identity) == _decode(row['png'], MAX_PNG_BYTES):
                continue
            held['logos'].append(row); continue
        major = str(channel.native_number[0]); raw = _decode(row['png'], MAX_PNG_BYTES)
        original = 'jellyfin/logos/original/' + major
        existing = _read(data, original + '.png', MAX_PNG_BYTES)
        same = existing is not None and _cached_png(data, major, identity, owners, existing) == raw
        if not same:
            put(original + '.png', raw)
        same = (same and _read(data, original + '.identity', 100) == identity.encode('ascii')
                and owners.get(major) == identity)
        put(original + '.identity', identity.encode('ascii'))
        target = 'jellyfin/logos/' + major + '.png'
        existing = _read(data, target, MAX_PNG_BYTES)
        if not same or existing is None:
            from PIL import Image
            from channel_logos import fit_image
            output = io.BytesIO()
            with Image.open(io.BytesIO(raw)) as image:
                fit_image(image).save(output, 'PNG')
            fitted = output.getvalue()
            if existing is None or _png(existing, normalize=True)[0] != _png(fitted, normalize=True)[0]:
                put(target, fitted)
        else:
            _png(existing)
        updated_owners[major] = identity
    if updated_owners != owners:
        put(OWNERS, _wire(updated_owners))
    proposed = {}
    for source in (pending, bundle):
        if 'numbers' in source:
            proposed.update(source['numbers']['overrides'])
    known = {identity: pair for identity, pair in proposed.items() if identity in crosswalk.by_id}
    unknown = {identity: pair for identity, pair in proposed.items() if identity not in crosswalk.by_id
               and preferences['overrides'].get(identity) != numbers.number(pair)}
    if known or ('numbers' in bundle and not proposed):
        value = numbers.preferences({'version': 1, 'mode': 'custom', 'overrides': {**preferences['overrides'], **known}})
        numbers.Crosswalk(entries, value)
        if value != preferences:
            put(PREFERENCES, _wire(value))
    if unknown:
        held['numbers'] = {'version': 1, 'mode': 'custom', 'overrides': unknown}
    if held != pending:
        put(PENDING, _wire(held) if held['logos'] or 'numbers' in held else None)
    if bundle.get('visibility'):
        from tvlist_channel_visibility import pending as visibility_pending,current,stage
        wanted=visibility_pending(data);actual=current(data,entries)
        from unavailable_hides import state_ids,STATE
        automatic=state_ids(data,STATE)
        for identity,hidden in bundle['visibility'].items():
            if identity in actual and actual[identity][1]==hidden and not (hidden and actual[identity][0] in automatic):wanted.pop(identity,None)
            else:wanted[identity]=hidden
        saved=visibility_pending(data)
        if wanted!=saved:put(VISIBILITY,_wire(stage(data,wanted)) if wanted else None)
    _plan(data, plan)
    return plan


def _plan(data, plan):
    if (not isinstance(plan, dict) or set(plan) != {'version', 'before', 'after'} or type(plan['version']) is not int
            or plan['version'] != 1 or not isinstance(plan['before'], dict) or not isinstance(plan['after'], dict)
            or set(plan['before']) != set(plan['after']) or len(plan['before']) > MAX_CHANNELS * 3 + 4):
        raise _error()
    result = {}; total = 0
    for relative in plan['before']:
        if not _allowed(relative):
            raise _error()
        _path(data, relative)
        pair = []
        for side in ('before', 'after'):
            encoded = plan[side][relative]
            raw = None if encoded is None else _decode(encoded, MAX_TOTAL_BYTES * 2)
            if raw is not None:
                total += len(raw)
                if total > MAX_PLAN_BYTES:
                    raise _error()
                if relative.endswith('.png'):
                    # Only the private before-image may retain an existing
                    # bounded GIF original for exact rollback. New data and
                    # all public bundled assets must always be valid PNG.
                    if not (side == 'before' and '/logos/original/' in relative and _legacy_gif(raw)):
                        _png(raw)
                elif relative.endswith('.identity'):
                    numbers.channel_id(raw.decode('ascii'))
                elif relative == OWNERS:
                    _owners(_json(raw))
                elif relative == PREFERENCES:
                    numbers.preferences(_json(raw))
                elif relative == VISIBILITY:
                    from tvlist_channel_visibility import validate_staged
                    validate_staged(_json(raw))
                else:
                    validate_assets(_json(raw))
            pair.append(raw)
        result[relative] = pair
    return result


def _write(data, relative, raw):
    path = _path(data, relative)
    if raw is None:
        path.unlink(missing_ok=True)
    else:
        numbers._atomic(path, raw)


def apply_assets(data, plan):
    values = _plan(data, plan)
    if any(_read(data, relative) != pair[0] for relative, pair in values.items()):
        raise ValueError('Channel assets changed during the .TVLIST import.')
    try:
        for relative, pair in values.items():
            _write(data, relative, pair[1])
    except Exception:
        recover_assets(data, plan)
        raise


def recover_assets(data, plan):
    """Restore exact owned bytes after failure/crash; reject unrelated edits."""
    values = _plan(data, plan)
    if any(_read(data, relative) not in pair for relative, pair in values.items()):
        raise ValueError('Channel assets changed during .TVLIST recovery.')
    for relative, pair in reversed(list(values.items())):
        if _read(data, relative) != pair[0]:
            _write(data, relative, pair[0])


def promote_pending(data, entries):
    """Apply only now-known UUIDs before logo preparation; never match names."""
    journal = _path(data, PROMOTION, internal=True)
    if journal.exists():
        if not journal.is_file() or journal.stat().st_size > 96 * 1024 * 1024:
            raise _error()
        recover_assets(data, _json(journal.read_bytes()))
        journal.unlink()
    plan = prepare_assets(data, {'version': 1, 'logos': []}, entries)
    if not plan['after']:
        return False
    numbers._atomic(journal, _wire(plan))
    apply_assets(data, plan)
    journal.unlink()
    return True
