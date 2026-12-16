"""Independent original US/UK Central layouts (session locale copies).

native/central_menu.c makes tcdui build its original classic Central menu
(ResCentral.TIVO_LEFT_MENU). This module gives that menu the item set the user
chose (the TiVo Central of the 2013 HD UI):

    My Shows / Find TV, Movies, & Videos / Manage Recordings & Downloads /
    Music & Photos / Showcases & Apps / Settings & Messages

UK Home uses the original unused UK menu IDs and Guide genre/title map.
The native central_layout adapter supplies local catalog submenus through
the firmware's own button/list/Browse factories. All files round-trip and
keys are checked before changing a session copy; original resources stay.
"""
import urllib.parse
import os
from pathlib import Path

LOCALES = ('en_us_720p_domestic', 'en_ca_720p_domestic')
RELATIVE = 'tvlib/locale/{}/com.tivo.encore.central.ResCentral.val'
COMMON_RELATIVE = 'tvlib/locale/{}/com.tivo.applib.sharedassets.ResCommon.val'
VALUE_CLASS = 'com.tivo.core.locale._ValFile.ValFileValue'
ADD_APP_ORIGINAL_TEXT = 'Enter the IP address of a local computer or a remote server running a TiVo-compatible app. Use the numbers on the remote control to enter the address.'
ADD_APP_DESKTOP_TEXT = 'Additionally, to install an ARM Android TV application, go to the Apps tab on OpenTiVo Desktop.'

# key: (original value or verified locale alternatives, new value)
CHANGES = {
    'TV_GUIDE_MENU_TITLE': ('-X-', 'TV Guide'),
    'FIND_MENU_TITLE': ('Find TV, Movies  & Videos', 'Find TV, Movies, & Videos'),
    'SHOWCASES_MENU_TITLE': ('Apps & Games', 'Showcases & Apps'),
    # The retired service has no local catalogue. Keep the original Apps
    # screen, custom providers and functional HME Add-an-App setup intact.
    'DISPLAY_SHOWCASES_LAUNCH_POINT': (('true','false'), 'false'),
    'SHOWCASES_ADD_AN_APP_OVERLAY_TEXT': (ADD_APP_ORIGINAL_TEXT, ADD_APP_ORIGINAL_TEXT+'\\u000A'+ADD_APP_DESKTOP_TEXT),
    # The dialog is the fixed 658x405 OVERLAY_STANDARD_AREA frame (ResLayouts);
    # IP/SELECT Y are relative to its content area (25;80;614;315). The added
    # sentence makes the body 5 wrapped lines (~28px each, from BODY_Y -15), so
    # move the IP entry down by the two extra lines and tighten the IP-to-SELECT
    # gap (135 -> 110) so the hint ends about 22px above the frame's bottom.
    'ADD_AN_APP_OVERLAY_TEXT_MAX_LINES': ('3','6'),
    'SHOWCASES_ADD_AN_APP_IP_ADDRESS_WIDGET_Y': ('105','160'),
    'SHOWCASES_ADD_AN_APP_SELECT_TEXT_Y': ('240','270'),
    'FIND_WISHLIST_TITLE': ('WishList Searches', 'WishList Saved Searches'),
    'TIVO_LEFT_MENU': ('0;1;2;3;4;5;6', '0;2;3;4;5;6'),
    # With OnePass enabled Encore titles Manage with this value instead of
    # MANAGE_MENU_TITLE. The user chose "Manage Recordings & OnePass".
    # Music & Photos names its DLNA hosts "Music on X" / "Photos on X" itself.
    'PREPEND_DLNA_SERVER_NAME': ('Media Player', ''),
    'NO_KNOWNHOST_APPS_MESSAGE': ('Music & Photos is currently unavailable. Please try again later.',
        'To access Music & Photos, make sure DLNA is installed on at least one connected Jellyfin provider.'),
    'MANAGE_ONE_PASS_MENU_TITLE': ('Manage Recordings & %(ResRuntimeFeatures.SEASON_PASS_NAME)',
                                   'Manage Recordings & OnePass'),
}

# Original TvNpkServiceTheme values, verified against
# TvPresentationUtil::GetStringForChannelGenre and TvPresentationDocument's
# field table. The stock Central controller parses alternating id/title pairs
# into its own TvGuideItem objects; these are channel, not programme, genres.
UK_GUIDE_CATEGORIES = (
    (253, 'All Channels'), (254, 'My Favourites'), (15, 'HD'),
    (7, 'Movies'), (10, 'Sport'), (5, 'Kids'), (8, 'Music'),
    (9, 'News'), (6, 'Lifestyle'), (18, 'Documentaries'),
)
UK_LEFT_MENU = '100;104;101;2;3;5;6'
UK_CHANGES = {
    'CENTRAL_TITLE': ('TiVo Central', 'Home'),
    'CENTRAL_TITLE_WITH_QUICK_MENU': ('Menu', 'Home'),
    'TIVO_LEFT_MENU': ('0;1;2;3;4;5;6', UK_LEFT_MENU),
    'DISKLESS_TIVO_LEFT_MENU': ('0;7;1;2;3;4;5;6', UK_LEFT_MENU),
    'TV_GUIDES_MENU_TITLE': ('-X-', 'TV Guide'),
    'FIND_MENU_TITLE': ('Find TV, Movies  & Videos', 'Search & Discover'),
    'SHOWCASES_MENU_TITLE': ('Apps & Games', 'Apps & Games'),
    'SETTINGS_MENU_TITLE': ('Settings & Messages', 'Help & Settings'),
    'MANAGE_MENU_TITLE': ('Manage Recordings & Downloads', 'My Shows & Recordings'),
    'MANAGE_ONE_PASS_MENU_TITLE': ('Manage Recordings & %(ResRuntimeFeatures.SEASON_PASS_NAME)',
                                   'My Shows & Recordings'),
    'TIVO_MANAGE_MENU': ('17;18;19;20;21;23;24;25;26', '0;20;21;23;24;25;26'),
    'TIVO_FIND_MENU': ('10;11;15;13', '10;1;11;13'),
    'ON_DEMAND_MENU_TITLE': ('-X-', 'On Demand'),
    'VOD_MENU_TITLE': ('-X-', 'On Demand'),
    'ENABLE_TV_GUIDES_MENU': ('false', 'true'),
    'ENABLE_CATCH_UP_AND_ON_DEMAND_MENU': ('false', 'true'),
    'TV_GUIDE_TITLES_GENRES_MAP': ('', ';'.join(str(value)
        for category in UK_GUIDE_CATEGORIES for value in category)),
}


class Value:
    def __init__(self, kind, value):
        self.kind, self.value = kind, value


def load(data):
    """Haxe unserialize for the subset used by .val files."""
    text = data.decode('latin1')
    pos = 0
    cache = []

    def number():
        nonlocal pos
        start = pos
        while pos < len(text) and (text[pos].isdigit() or text[pos] == '-'):
            pos += 1
        return int(text[start:pos])

    def value():
        nonlocal pos
        tag = text[pos]
        pos += 1
        if tag == 'y':
            length = number()
            pos += 1
            result = urllib.parse.unquote(text[pos:pos + length], encoding='utf-8')
            pos += length
            cache.append(result)
            return result
        if tag == 'R':
            return cache[number()]
        if tag == 'i':
            return number()
        if tag == 'z':
            return 0
        if tag in 'tfn':
            return {'t': True, 'f': False, 'n': None}[tag]
        if tag == 'b':
            mapping = {}
            while text[pos] != 'h':
                key = value()
                mapping[key] = value()
            pos += 1
            return mapping
        if tag == 'c':
            if value() != VALUE_CLASS:
                raise ValueError('Unexpected locale value class')
            fields = {}
            while text[pos] != 'g':
                key = value()
                fields[key] = value()
            pos += 1
            return Value(fields.get('type'), fields.get('value'))
        raise ValueError(f'Unsupported serialized tag {tag!r}')

    result = value()
    if pos != len(text) or not isinstance(result, dict):
        raise ValueError('Unrecognized locale resource')
    return result


def dump(mapping):
    cache = {}
    out = []

    def string(item):
        if item in cache:
            out.append('R%d' % cache[item])
            return
        cache[item] = len(cache)
        encoded = urllib.parse.quote(item, safe='')
        out.append('y%d:%s' % (len(encoded), encoded))

    def value(item):
        if isinstance(item, bool):
            out.append('t' if item else 'f')
        elif item is None:
            out.append('n')
        elif isinstance(item, int):
            out.append('z' if item == 0 else 'i%d' % item)
        elif isinstance(item, str):
            string(item)
        elif isinstance(item, Value):
            out.append('c')
            string(VALUE_CLASS)
            string('type')
            value(item.kind)
            string('value')
            value(item.value)
            out.append('g')
        else:
            raise ValueError('Unsupported locale value')

    out.append('b')
    for key, item in mapping.items():
        string(key)
        value(item)
    out.append('h')
    return ''.join(out).encode('latin1')


def rewrite(data, layout=None):
    layout = layout or os.environ.get('OPENTE3_UI_LAYOUT', 'tivo_central')
    if layout not in ('tivo_central', 'home_live'):
        raise ValueError('Unknown original Central layout')
    mapping = load(data)
    if dump(mapping) != data:
        raise ValueError('Locale resource does not round-trip')
    changes = dict(CHANGES)
    if layout == 'home_live':changes.update(UK_CHANGES)
    for key, (original, new) in changes.items():
        entry = mapping.get(key)
        if not isinstance(entry, Value) or entry.value not in (original if isinstance(original,tuple) else (original,)):
            raise ValueError(f'Unexpected original value for {key}')
        entry.value = new
    return dump(mapping)


def prepare(session, firmware, layout=None):
    """Return [(session file, guest path)] for each locale to bind."""
    session, firmware = Path(session), Path(firmware)
    layout=layout or os.environ.get('OPENTE3_UI_LAYOUT','tivo_central')
    binds = []
    for locale in LOCALES:
        relative = RELATIVE.format(locale)
        source = firmware / relative
        if not source.is_file():
            continue
        target = session / ('central-' + locale + '.val')
        target.write_bytes(rewrite(source.read_bytes(), layout))
        binds.append((target, '/' + relative))
        if layout=='home_live':
            common_relative=COMMON_RELATIVE.format(locale)
            common_source=firmware/common_relative
            if not common_source.is_file():continue
            data=common_source.read_bytes();mapping=load(data)
            if dump(mapping)!=data:raise ValueError('Common locale does not round-trip')
            entry=mapping.get('TIVO_CENTRAL_TITLE')
            if not isinstance(entry,Value) or entry.value!='TiVo Central':
                raise ValueError('Unexpected original TIVO_CENTRAL_TITLE')
            entry.value='Home'
            common_target=session/('central-common-'+locale+'.val')
            common_target.write_bytes(dump(mapping))
            binds.append((common_target,'/'+common_relative))
    return binds
