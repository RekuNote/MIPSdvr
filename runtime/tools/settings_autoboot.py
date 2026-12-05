"""Native Settings > MIPSdvr entry (opens MIPSdvr's own submenu).

The original atlas_settings TvSettingsSettingsMenu.brf is never modified. The
runtime bind-mounts a session copy with one extra menu item built from the
same record types as the original items:

  type 248  FSM event name  ("TvSettings:OpenTE3")
  type 75   menu action      (field 4 -> event resource)
  type 198  menu item label  ("MIPSdvr"; last field -> action resource)

and its label is appended to the visible item list (type 17, contract 37).
Selecting it is handled by the translated firmware adapter
(native/settings_autoboot.c), which asks the local media gateway to show the
MIPSdvr submenu (tools/opente3_menu.py) and opens it. disable() remains for
the older /control/autoboot/disable request.
"""
import argparse
import os
from pathlib import Path

from parse_brf import MAGIC, Reader, parse

MENU = Path('tvres/cablecardatsc2_TiVo/enUS/atlas_settings/ui/SettingsMenu/TvSettingsSettingsMenu.brf')
EVENT = 'TvSettings:OpenTE3'
LABEL = 'OpenTiVo'
# Visible items in the original list: Audio .. Video (label resource IDs).
ORIGINAL_ITEMS = bytes([0x0e, 0x11, 0x14, 0x17, 0x1a, 0x1d, 0x20, 0x23, 0x26, 0x29])


def natural(value):
    """Encode the BRF variable-length natural read by parse_brf.Reader.integer."""
    if not 0 <= value <= 0x7FFFFFFF:
        raise ValueError('BRF natural out of range')
    if value < 0x40:
        return bytes([value])
    groups = [value & 0x7F]
    value >>= 7
    while value >= 0x40:
        groups.append(value & 0x7F)
        value >>= 7
    out = [0x80 | value]
    groups.reverse()
    out.extend((group | 0x80) for group in groups[:-1])
    out.append(groups[-1])
    return bytes(out)


def record(type_id, payload, contract=None):
    head = natural(2 if contract is not None else 1)
    if contract is not None:
        head += natural(contract)
    return head + natural(type_id) + natural(len(payload)) + payload


def string(text):
    data = text.encode('utf-8')
    return natural(len(data)) + data


def split_records(data):
    """Return the raw bytes of each resource, using the original parser."""
    parsed = parse(data)
    chunks = [data[item['offset']:item['offset'] + item['size']] for item in parsed['records']]
    return parsed, chunks


# The Premiere 20.7.4d resource this builder was written against. Every
# original item references only earlier resources with one-byte IDs, so the
# new item is inserted before the visible list (IDs 43-45) and the fixed set
# of later references is shifted by three. Any other file is rejected.
ORIGINAL_SHA256 = '543bfc6d9b0e0d2bb5c2adda8f4e4c8ebee6ff7ece447ecb42386d73de439585'
INSERT_AT = 43
# original record -> payload byte positions that hold resource IDs >= 43
SHIFTED_REFERENCES = {46: (10, 11, 14), 47: (7,), 48: (3,), 50: (15, 16, 19), 52: (3,), 53: (-1,)}


def build(original):
    import hashlib
    if hashlib.sha256(original).hexdigest() != ORIGINAL_SHA256:
        raise ValueError('Unrecognized original Settings menu resource')
    parsed, chunks = split_records(original)
    records = parsed['records']
    if len(records) != 62 or records[INSERT_AT]['type_id'] != 17 or records[INSERT_AT]['contract_index'] != 37:
        raise ValueError('Unrecognized original Settings menu resource')
    shift = 3

    def rewrite(index, positions):
        reader = Reader(chunks[index])
        tag = reader.integer()
        contract = reader.integer() if tag == 2 else None
        type_id = reader.integer()
        payload = bytearray(reader.block().data)
        for position in positions:
            value = payload[position]
            if not INSERT_AT <= value < 0x40 - shift:
                raise ValueError('Unexpected Settings menu reference')
            payload[position] = value + shift
        return record(type_id, bytes(payload), contract)

    event_id, action_id, label_id = INSERT_AT, INSERT_AT + 1, INSERT_AT + 2
    # Visible list: one more label ID; every other byte is kept.
    reader = Reader(chunks[INSERT_AT])
    reader.integer(); reader.integer(); reader.integer()
    payload = reader.block().data
    needle = bytes([len(ORIGINAL_ITEMS)]) + ORIGINAL_ITEMS
    if payload.count(needle) != 1:
        raise ValueError('Unrecognized Settings menu list')
    payload = payload.replace(needle, bytes([len(ORIGINAL_ITEMS) + 1]) + ORIGINAL_ITEMS + natural(label_id))
    shifted = [rewrite(i, SHIFTED_REFERENCES[i]) if i in SHIFTED_REFERENCES else chunks[i]
               for i in range(INSERT_AT + 1, len(chunks))]
    # Same field layouts as the original Audio item (records 12-14).
    inserted = [record(248, bytes([0x01, 0x00, 0x40]) + string(EVENT)),
                record(75, bytes([0x01, 0x00, 0x04]) + natural(event_id)),
                record(198, bytes([0x07, 0x05, 0x80, 0x80, 0x80, 0x80, 0x00, 0x00, 0x60]) +
                       string(LABEL) + natural(action_id))]
    chunks = chunks[:INSERT_AT] + inserted + [record(17, payload, contract=37)] + shifted
    result = MAGIC + natural(len(chunks)) + b''.join(chunks)
    check = parse(result)['records']
    expected = [(248, None), (75, None), (198, None), (17, 37)]
    if [(r['type_id'], r['contract_index']) for r in check[INSERT_AT:INSERT_AT + 4]] != expected:
        raise ValueError('Augmented Settings menu failed validation')
    # Every original record keeps its type/contract, three positions later.
    for index in range(INSERT_AT + 1, len(records)):
        if (check[index + shift]['type_id'], check[index + shift]['contract_index']) != \
           (records[index]['type_id'], records[index]['contract_index']):
            raise ValueError('Augmented Settings menu failed validation')
    from host_settings_resources import rewrite
    return rewrite(result,{'Network & Phone':'Network Connection',
        '${PHONE_AND_OR_NETWORK}':'Network Connection',
        '${ENGR_NETWORK_AND_PHONE_TITLE_CASE}':'Network Connection',
        'Remote, CableCARD, & Devices':'Remote & Devices',
        'Remote, CableCARD, & Device Settings':'Remote & Devices'})


def write_in_place(path, data):
    """Rewrite a bind-mounted file without replacing its inode."""
    with open(path, 'r+b') as handle:
        handle.seek(0)
        handle.write(data)
        handle.truncate()
        handle.flush()
        os.fsync(handle.fileno())


SESSION_COPY = 'settings-menu.brf'


def autoboot_enabled():
    from debian_config import read_settings
    return read_settings().getboolean('startup', 'autoboot', fallback=False)


def prepare(session, firmware):
    """Return a session copy to bind over the original menu, or None.

    Called by the runtime while building the namespace. The original resource
    stays read-only; only this session file carries the extra item."""
    # Always present: Settings > MIPSdvr opens MIPSdvr's own submenu
    # (tools/opente3_menu.py), which holds Disable/Enable Autoboot.
    copy = Path(session) / SESSION_COPY
    copy.write_bytes(build((Path(firmware) / MENU).read_bytes()))
    copy.chmod(0o644)
    return copy


def disable(data_root, firmware=Path(__file__).resolve().parents[1] / 'research/extracted/root'):
    """Clear [startup] autoboot (only that key) and drop the menu item.

    The settings file also holds the Jellyfin connection; it is read and
    written back through debian_config without being logged or copied."""
    import json
    from debian_config import read_settings, save_settings
    config = read_settings()
    if not config.has_section('startup'):
        config.add_section('startup')
    config.set('startup', 'autoboot', 'false')
    save_settings(config)
    return not read_settings().getboolean('startup', 'autoboot', fallback=False)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('source', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    args.output.write_bytes(build(args.source.read_bytes()))


if __name__ == '__main__':
    main()
