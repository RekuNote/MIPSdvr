"""Append a channel-number item to the original Channels Settings resource.

The original screen, buttons, fonts and list layout render this extra label.
No source firmware asset is overwritten; callers bind the prepared session
copy using the same mechanism as other original Settings resource adapters.
"""
import hashlib
from pathlib import Path
from parse_brf import MAGIC, Reader, parse
from settings_autoboot import natural, record, string

MENU = Path('tvres/cablecardatsc2_TiVo/enUS/atlas_settings/ui/Channels/TvSettingsChannelMenu.brf')
EVENT = 'TvSettings:OpenTE3ChannelNumbers'
ORIGINAL_SHA256 = 'd770ae6f4786b10954e873207edf6eedc9b52e6953bedab1d0bdf5c7abb8a80b'
INSERT_AT = 18
SHIFTED = {19: (9,), 22: (10, 11, 14), 23: (7,), 24: (3,), 26: (15, 16, 19)}
SETUP_MENU = Path('tvres/cablecardatsc2_TiVo/enUS/atlas_setup/ui/ChannelSettings/TvSetupChannelSettings.brf')
SETUP_EVENT = 'TvSetupChannelSettings:OpenTE3ChannelNumbers'
SETUP_SHA256 = '0f3d018fe9fc5febcfcbf814a76f35bfc61dab5fb0555c2ff1da6a964f4ce52b'
SETUP_INSERT_AT = 36
SETUP_SHIFTED = {37: (9,), 40: (10, 11, 14), 41: (7,), 42: (3,), 44: (15, 16, 19)}


def build(original):
    return _build(original, ORIGINAL_SHA256, 28, INSERT_AT, SHIFTED, 19, (14, 17), EVENT)


def build_setup(original):
    # Settings > Channels uses this existing setup screen on tuner-equipped
    # boxes. Its conditional Scan/Apps rows belong to this resource, not the
    # alternate atlas_settings ChannelMenu. Preserve both original routes.
    return _build(original, SETUP_SHA256, 46, SETUP_INSERT_AT, SETUP_SHIFTED,
                  37, (14, 17, 20, 23, 26, 29, 32, 35), SETUP_EVENT)


def _build(original, expected_sha256, count, insert_at, shifted, list_index, items, event):
    if hashlib.sha256(original).hexdigest() != expected_sha256:
        raise ValueError('Unrecognized original Channels Settings resource.')
    rows = parse(original)['records']
    chunks = [original[row['offset']:row['offset'] + row['size']] for row in rows]
    if len(rows) != count or rows[list_index]['type_id'] != 17:
        raise ValueError('Unexpected Channels Settings structure.')
    for index, positions in shifted.items():
        reader = Reader(chunks[index]);tag = reader.integer()
        contract = reader.integer() if tag == 2 else None
        kind = reader.integer();payload = bytearray(reader.block().data)
        for position in positions:
            if not insert_at <= payload[position] < 0x40 - 3:
                raise ValueError('Unexpected Channels Settings reference.')
            payload[position] += 3
        if index == list_index:
            previous = natural(len(items)) + bytes(items)
            if not payload.endswith(previous):
                raise ValueError('Unexpected Channels Settings items.')
            payload = payload[:-len(previous)] + natural(len(items) + 1) + bytes(items) + natural(insert_at + 2)
        chunks[index] = record(kind, bytes(payload), contract)
    added = [record(248, bytes([1, 0, 0x40]) + string(event)),
               record(75, bytes([1, 0, 4]) + natural(insert_at)),
               record(198, bytes([7, 5, 0x80, 0x80, 0x80, 0x80, 0, 0, 0x60]) +
                      string('Channel Numbers') + natural(insert_at + 1))]
    chunks[insert_at:insert_at] = added
    result = MAGIC + natural(len(chunks)) + b''.join(chunks)
    parsed = parse(result)['records']
    shape = lambda records: [(row['type_id'], row['contract_index']) for row in records]
    if shape(parsed[:insert_at] + parsed[insert_at + 3:]) != shape(rows) or \
            shape(parsed[insert_at:insert_at + 3]) != [(248, None), (75, None), (198, None)]:
        raise ValueError('Channel Numbers item failed structural validation.')
    return result


def prepare(session, firmware):
    target = Path(session) / 'channel-number-settings.brf'
    target.write_bytes(build((Path(firmware) / MENU).read_bytes()))
    target.chmod(0o644)
    return target, '/' + MENU.as_posix()


def prepare_setup(session, firmware):
    target = Path(session) / 'channel-number-setup-settings.brf'
    target.write_bytes(build_setup((Path(firmware) / SETUP_MENU).read_bytes()))
    target.chmod(0o644)
    return target, '/' + SETUP_MENU.as_posix()
