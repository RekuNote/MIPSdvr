"""User channel numbers are a view over immutable original channel identities.

``entry['number']`` is the original NPK/RF identity number. Never replace it
with a custom number: source/merged channel IDs, station bindings, schedules,
recordings, logos and RF capabilities continue to use that original number.
Only the display, numeric-input and filtered-list ordering adapters consume
this module's separate, bijective crosswalk.
"""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

MAX_CHANNELS = 10000
VERSION = 1


def number(value):
    """A native major/minor pair; reject booleans, truncation and zero majors."""
    if isinstance(value, str):
        match = re.fullmatch(r'([1-9][0-9]{0,4})(?:[.-]([0-9]{1,5}))?', value.strip())
        if not match:
            raise ValueError('Enter a channel number from 1 to 65535.')
        value = tuple(int(v or 0) for v in match.groups())
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError('Invalid channel number.')
    major, minor = value
    if type(major) is not int or type(minor) is not int or not 1 <= major <= 65535 or not 0 <= minor <= 32767:
        raise ValueError('Channel number is outside the supported range.')
    return major, minor


def label(value):
    major, minor = number(value)
    return str(major) + ('.' + str(minor) if minor else '')


def channel_id(value):
    try:
        return uuid.UUID(str(value)).hex
    except (ValueError, TypeError, AttributeError) as error:
        raise ValueError('Invalid channel identity.') from error


def preferences(value=None):
    """Strict validation. Malformed saved preferences must not renumber a list."""
    value = {'version': VERSION, 'mode': 'default', 'overrides': {}} if value is None else value
    if not isinstance(value, dict) or value.get('version') != VERSION or type(value.get('version')) is not int:
        raise ValueError('Unsupported channel-number settings.')
    if set(value) != {'version', 'mode', 'overrides'} or value['mode'] not in ('default', 'custom'):
        raise ValueError('Invalid channel-number settings.')
    if not isinstance(value['overrides'], dict) or len(value['overrides']) > MAX_CHANNELS:
        raise ValueError('Invalid custom channel list.')
    overrides = {}
    for key, value_number in value['overrides'].items():
        identity = channel_id(key)
        if identity in overrides:
            raise ValueError('Repeated channel identity.')
        overrides[identity] = number(value_number)
    return {'version': VERSION, 'mode': value['mode'], 'overrides': overrides}


def settings_path(data):
    return Path(data) / 'jellyfin/channel-number-preferences.json'


def read(data):
    path = settings_path(data)
    try:
        if path.stat().st_size > 1024 * 1024:
            raise ValueError('Channel-number settings are too large.')
        return preferences(json.loads(path.read_text(encoding='utf-8')))
    except FileNotFoundError:
        return preferences()


def _atomic(path, raw):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        owner = path.stat()
    except FileNotFoundError:
        owner = path.parent.stat()
    descriptor, name = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, 'wb') as output:
            if hasattr(os, 'fchown') and os.geteuid() == 0:
                os.fchown(output.fileno(), owner.st_uid, owner.st_gid)
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def save(data, value, entries):
    """Validate the complete active lineup before atomically saving a choice.

    Overrides for absent UUIDs are retained for a temporarily offline provider.
    A returning channel colliding with another custom number fails closed at
    crosswalk preparation; it is never silently rebound to a different UUID.
    This function writes no NPK database, RF map or default-number assignment.
    """
    value = preferences(value)
    Crosswalk(entries, value)
    _atomic(settings_path(data), (json.dumps(value, sort_keys=True, indent=2) + '\n').encode('utf-8'))
    return value


@dataclass(frozen=True)
class Channel:
    id: str
    name: str
    native_number: tuple
    display_number: tuple


class Crosswalk:
    """Immutable identity/number bijection, independent of inventory order."""
    def __init__(self, entries, value=None):
        self.preferences = preferences(value)
        entries = list(entries)
        if len(entries) > MAX_CHANNELS:
            raise ValueError('Channel list exceeds the supported limit.')
        self.by_id, self.by_native, self.by_display = {}, {}, {}
        for entry in entries:
            identity = channel_id(entry['id'])
            native = number(entry['number'])
            display = self.preferences['overrides'].get(identity, native) if self.preferences['mode'] == 'custom' else native
            if identity in self.by_id or native in self.by_native:
                raise ValueError('The original channel lineup has an ambiguous identity.')
            if display in self.by_display:
                raise ValueError('Channel number ' + label(display) + ' is already in use.')
            row = Channel(identity, str(entry.get('name') or ''), native, display)
            self.by_id[identity] = self.by_native[native] = self.by_display[display] = row
        identity_rows = [(row.id, row.native_number) for row in sorted(self.by_id.values(), key=lambda row: row.id)]
        self.identity_digest = hashlib.sha256(json.dumps(identity_rows, separators=(',', ':')).encode('ascii')).hexdigest()

    def display(self, native):
        return self.by_native[number(native)].display_number

    def tune(self, display):
        """Exact inverse only. An obsolete original number is not a tune alias."""
        return self.by_display[number(display)].native_number

    def ordered(self, identities=None):
        """Filter by original identity BEFORE sorting, and paginate afterwards."""
        rows = self.by_id.values() if identities is None else [self.by_id[channel_id(identity)] for identity in identities]
        return sorted(rows, key=lambda row: (row.display_number, row.id))

    def page(self, identities, offset=0, limit=200):
        if type(offset) is not int or type(limit) is not int or offset < 0 or not 0 <= limit <= MAX_CHANNELS:
            raise ValueError('Invalid channel-list window.')
        return self.ordered(identities)[offset:offset + limit]

    def neighbour(self, identity, direction, identities=None, wrap=True):
        if direction not in (-1, 1):
            raise ValueError('Invalid channel direction.')
        rows = self.ordered(identities)
        index = next(i for i, row in enumerate(rows) if row.id == channel_id(identity))
        target = index + direction
        return rows[target % len(rows)] if wrap else rows[target] if 0 <= target < len(rows) else None

    def wire(self):
        """A separate allowlisted view table; never replace the transport map."""
        mode = self.preferences['mode']
        lines = [f'OPENTE3_CHANNEL_NUMBERS\t{VERSION}\t{mode}']
        if mode == 'custom':
            for row in sorted(self.by_id.values(), key=lambda row: row.native_number):
                lines.append('\t'.join(map(str, (*row.native_number, *row.display_number, row.id))))
        return ('\n'.join(lines) + '\n').encode('ascii')


def prepare(data, entries, output):
    """Prepare a view artifact only. Installation/activation is caller-owned."""
    crosswalk = Crosswalk(entries, read(data))
    _atomic(Path(output), crosswalk.wire())
    return crosswalk


def proposed(entries, changes):
    """Import a reviewed personal proposal without applying it or touching IDs."""
    baseline = Crosswalk(entries)
    overrides = {}
    for change in changes:
        identity = channel_id(change['id'])
        if identity in overrides or identity not in baseline.by_id:
            raise ValueError('The proposal contains an unknown or repeated channel.')
        if number(change['old_number']) != baseline.by_id[identity].native_number:
            raise ValueError('The proposal was made for a different original lineup.')
        overrides[identity] = number(change['new_number'])
    value = preferences({'version': VERSION, 'mode': 'custom', 'overrides': overrides})
    Crosswalk(entries, value)
    return value
def active_crosswalk(data, entries, session=None):
    """Use the running/staged native view, never pending saved preferences."""
    baseline=Crosswalk(entries)
    try:
        if session is None:
            view=json.loads((Path(data)/'viewer-session.json').read_text())
            if view.get('running') is not True:return baseline
            session=view['session_id']
        if not isinstance(session,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,120}',session):return baseline
        path=Path(data)/'linuxfs/sessions'/session/'etc/opente3-channel-numbers.tsv'
        if path.is_symlink() or path.stat().st_size>2*1024*1024:return baseline
        raw=path.read_bytes();lines=raw.decode('ascii').splitlines()
        if not lines or lines[0]!='OPENTE3_CHANNEL_NUMBERS\t1\tcustom':return baseline
        overrides={}
        for line in lines[1:]:
            fields=line.split('\t')
            if len(fields)!=5 or any(not f.isdecimal() for f in fields[:4]):return baseline
            major,minor,shown_major,shown_minor=map(int,fields[:4]);identity=fields[4]
            original=baseline.by_native.get((major,minor))
            if original is None or original.id!=identity or identity in overrides:return baseline
            overrides[identity]=(shown_major,shown_minor)
        if len(overrides)!=len(baseline.by_id):return baseline
        result=Crosswalk(entries,preferences({'version':1,'mode':'custom','overrides':overrides}))
        return result if result.wire()==raw else baseline
    except (OSError,ValueError,KeyError,TypeError,UnicodeError):return baseline

