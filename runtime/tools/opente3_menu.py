"""Settings > MIPSdvr: MIPSdvr's own settings submenu.

The firmware cannot gain a new screen, so the MIPSdvr submenu is the original
Settings > Recording menu screen (atlas_settings TvSettingsRecordingMenu.brf),
which this box never shows (Settings hides Recording without a tuner). A
session copy bound over it carries MIPSdvr's title and items instead of the
recording options; Settings > MIPSdvr (native/settings_autoboot.c) opens it
with the firmware's own "TvSettings:Recording" event.

Items (each a firmware FSM event handled by native/settings_autoboot.c):
  Hide Unavailable Channels: On/Off   [channels] hide_unavailable
  Manage Jellyfin Servers             names, library selection/previews, add/remove
  Restart & Refresh Channels          restart; re-import lineup, logos, listings
  Reboot to Linux Desktop             one boot, saved autoboot unchanged
"""
import json
from html import escape
from pathlib import Path

from parse_brf import MAGIC, Reader, parse
from settings_autoboot import natural, record, string, write_in_place

MENU = Path('tvres/cablecardatsc2_TiVo/enUS/atlas_settings/ui/Recording/TvSettingsRecordingMenu.brf')
SESSION_COPY = 'opente3-menu.brf'
OPEN_EVENT = 'TvSettings:Recording'
# (event record, label record). Slots 1-2 (Automatic Ad Skipping, Default
# Recording Options) and 5 (Recording Quality) are hidden or relabelled by the
# firmware's code; slots 3, 4 and 6 show the labels given here.
ITEMS = ((17, 19), (20, 22), (26, 28))
LIST = 30
TITLE = 44

EVENTS = {
    'hide': 'TvSettings:OpenTE3HideUnavailable',
    'add': 'TvSettings:OpenTE3AddServer',
    'names':'TvSettings:OpenTE3ProviderNames',
    'manage':'TvSettings:OpenTE3ManageServers',
    'livetv': 'TvSettings:OpenTE3LiveTv',
    'refresh': 'TvSettings:OpenTE3Refresh',
    'restart': 'TvSettings:OpenTE3Restart',
    'autoboot': 'TvSettings:OpenTE3Autoboot',
    'battery': 'TvSettings:OpenTE3Battery',
    'autoplay': 'TvSettings:OpenTE3Autoplay',
    'uhd': 'TvSettings:OpenTE3Uhd',
    'appearance':'TvSettings:OpenTE3Appearance',
    'local':'TvSettings:OpenTE3LocalChannels',
    'desktop_pair':'TvSettings:OpenTE3DesktopPairing',
    'torrents':'TvSettings:OpenTE3Torrents',
}
ADD_SERVER_READY = True
MAX_REMOVE = 4   # Leave one native menu slot for naming providers.
for _n in range(1, MAX_REMOVE + 1):
    EVENTS[f'remove{_n}'] = f'TvSettings:OpenTE3Remove{_n}'

INSERT_AT = 29          # new item records go before record 29 (type 194)
# original record -> payload byte positions that hold resource ids >= 29;
# negative = counted from the end.
SHIFTED = {30: (9,), 33: (10, 11, 14), 34: (7,), 35: (3,), 37: (15, 16, 19),
           39: (-1,), 40: (-1,), 42: (-1,), 43: (-1,)}
MAX_EXTRA = 7           # keeps every shifted id a one-byte natural (< 0x40)


def _fields(chunk):
    reader = Reader(chunk)
    tag = reader.integer()
    contract = reader.integer() if tag == 2 else None
    type_id = reader.integer()
    return contract, type_id, bytes(reader.block().data)


def build(original, items, title='OpenTiVo'):
    """items: [(event, label)] in display order (1 to 3 + MAX_EXTRA).

    The first three use the screen's own item slots; more are inserted as
    new event/action/label records before record 29, and every later
    reference to a record at or after 29 is shifted (as settings_autoboot)."""
    parsed = parse(original)
    records = parsed['records']
    chunks = [original[r['offset']:r['offset'] + r['size']] for r in records]
    shape = [(r['type_id'], r['contract_index']) for r in records]
    if len(records) != 48 or shape[LIST] != (17, None) or shape[TITLE] != (4, 12) or \
       shape[INSERT_AT] != (194, None) or any(shape[e] != (248, None) or shape[l][0] != 198 for e, l in ITEMS):
        raise ValueError('Unrecognized Recording menu resource')
    extra = len(items) - len(ITEMS)
    if not 1 <= len(items) or extra > MAX_EXTRA:
        raise ValueError('Unsupported MIPSdvr item count')
    extra = max(0, extra)
    shift = 3 * extra
    out = list(chunks)
    labels = []
    for (event_index, label_index), (event, label) in zip(ITEMS, items):
        out[event_index] = record(248, bytes([0x01, 0x00, 0x40]) + string(event))
        contract, type_id, payload = _fields(chunks[label_index])
        # Only the generated menu-button label is TVML text. Keep event names
        # and the screen's ordinary native title string unchanged.
        out[label_index] = record(type_id, payload[:9] + string(escape(label,quote=False)) + payload[-1:], contract)
        labels.append(label_index)
    inserted = []
    for n, (event, label) in enumerate(items[len(ITEMS):]):
        event_id = INSERT_AT + 3 * n
        inserted += [record(248, bytes([0x01, 0x00, 0x40]) + string(event)),
                     record(75, bytes([0x01, 0x00, 0x04]) + natural(event_id)),
                     record(198, bytes([0x07, 0x05, 0x80, 0x80, 0x80, 0x80, 0x00, 0x00, 0x60]) +
                            string(escape(label,quote=False)) + natural(event_id + 1))]
        labels.append(event_id + 2)
    tail = []
    for index in range(INSERT_AT, len(chunks)):
        contract, type_id, payload = _fields(chunks[index])
        payload = bytearray(payload)
        for position in SHIFTED.get(index, ()):
            value = payload[position]
            if not INSERT_AT <= value < 0x40 - shift:
                raise ValueError('Unexpected Recording menu reference')
            payload[position] = value + shift
        if index == LIST:
            needle = bytes([6, 0x0d, 0x10, 0x13, 0x16, 0x19, 0x1c])  # original six labels
            if bytes(payload).count(needle) != 1:
                raise ValueError('Unrecognized Recording menu list')
            payload = bytearray(bytes(payload).replace(needle, bytes([len(labels)]) + bytes(labels)))
        if index == TITLE:
            payload = bytearray(title.encode('utf-8'))
        tail.append(record(type_id, bytes(payload), contract))
    out = out[:INSERT_AT] + inserted + tail
    result = MAGIC + natural(len(out)) + b''.join(out)
    check = [(r['type_id'], r['contract_index']) for r in parse(result)['records']]
    if check[:INSERT_AT] != shape[:INSERT_AT] or check[INSERT_AT + shift:] != shape[INSERT_AT:]:
        raise ValueError('MIPSdvr menu failed validation')
    return result


def _server_name(section):
    from debian_config import read_settings,provider_name
    return provider_name(read_settings(),section)


def items():
    from debian_config import read_settings, live_tv_source_choices,other_servers_enabled
    config = read_settings()
    hide = config.getboolean('channels', 'hide_unavailable', fallback=False)
    servers = live_tv_source_choices(config)
    choice = config.get('livetv', 'servers', fallback='all').strip() or 'all'
    live = 'All Servers' if choice == 'all' or choice not in [s['section'] for s in servers] \
        else _server_name(choice)
    result = [(EVENTS['hide'], 'Hide Unavailable Channels: ' + ('On' if hide else 'Off'))]
    # Add Jellyfin Server is hidden until its entry screen works inside a
    # normal (HD) session: the first-run restart route landed in the HD UI,
    # where the SD entry screen is not reachable (2026-11-27).
    if ADD_SERVER_READY:
        result.append((EVENTS['manage'],'Manage Media Servers' if other_servers_enabled(config) else 'Manage Jellyfin Servers'))
    from local_channels import status as local_status
    try:local_installed=bool(local_status().get('installed'))
    except (OSError,ValueError,RuntimeError):local_installed=False
    result.append((EVENTS['local'],'Local Channels' if local_installed else 'Install support for Local Channels'))
    result.append((EVENTS['desktop_pair'],'Connect OpenTiVo Desktop'))
    result.append((EVENTS['torrents'],'Torrents'))
    if len(servers) > 1:
        result.append((EVENTS['livetv'], 'Live TV From: ' + live))
    result.append((EVENTS['refresh'], 'Restart & Refresh Channels'))
    from battery_info import snapshot,enabled
    if snapshot()['available']:
        result.append((EVENTS['battery'],'Show Battery Percentage: '+('On' if enabled(config) else 'Off')))
    # The native carrier has ten safe label slots. Appearance contains its
    # independent Themes/Layout choices and the existing 4K preference.
    result.append((EVENTS['appearance'],'Appearance'))
    result.append((EVENTS['autoboot'], 'Reboot to Linux Desktop'))
    return result


def _session_copy(data):
    session = json.loads((Path(data) / 'viewer-session.json').read_text())['session_id']
    return Path(data) / 'linuxfs/sessions' / session / SESSION_COPY


def prepare(session, firmware):
    """Session copy (the MIPSdvr menu) to bind over the Recording menu."""
    copy = Path(session) / SESSION_COPY
    copy.write_bytes(build((Path(firmware) / MENU).read_bytes(), items()))
    copy.chmod(0o644)
    return copy


def show(data, firmware):
    """Refresh the labels (current On/Off states) before the menu opens."""
    write_in_place(_session_copy(data), build((Path(firmware) / MENU).read_bytes(), items()))


def restore(data, firmware):
    """Nothing to restore: the Recording menu is not used on this box."""
