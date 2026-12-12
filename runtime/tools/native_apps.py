"""Suppress retired firmware app entries without changing the original UI.

Keep their historical IDs claimed so cached rows resolve to an empty list,
rather than falling back to the original app catalogue. Independently supplied
custom application providers remain separate from this retired catalogue.
"""
from pathlib import Path

AREAS=('appsMenu','showcasesAndAppsRightPaneOptions')
APPS=(
    ('netflix','Netflix','x-tivo:netflix:netflix',('tvbin/NetflixHost','tvbin/netflix/bin/netflix'),
     'tvbin/haxeapps/tivo_tcdui/images/providers/Source_Netflix_icon_sm.png'),
    # Vudu asserts GetLocation()=="vudu"; its bare URI prefix is incomplete.
    ('vudu','Vudu','x-tivo:vudu:vudu',('tvbin/VuduHost','tvbin/vudu/bin/vudu'),None),
    # The original WebHost selector enables its TV Store client/profile and
    # chooses the firmware's own endpoint. An arbitrary web URL opens its
    # generic browser instead, even when it came from the TV Store INI.
    ('opera','Opera TV Store','x-tivo:web:tvstore',
     ('tvbin/WebHost','tvbin/browser-3.6/bin/browser.sh','tvbin/browser-3.6/bin/tvstore',
      'tvbin/browser-3.6/lib/libopera.so.3.6',
      'tvbin/browser-3.6/opera_home_tv_store/opera.ini'),None),
)


def firmware_root():
    from setup_linux_translation import data_root
    return Path(data_root())/'linuxfs/firmware'


def custom_netflix_elements(area):
    try:
        from netflix_app import ui_elements as netflix_elements
    except ImportError:return []
    return netflix_elements(area)


def ui_elements(area,root=None):
    # The original clients and the old research Netflix fallback are hidden
    # even when their binaries or opt-in marker remain on an existing device.
    # Do not inspect/remove those user-supplied firmware files. YouTube and
    # future installed Android applications register through their own owner.
    return []


def ui_request(request):
    if request.get('displayArea') in AREAS:return True
    ids=request.get('uiElementId') or []
    if isinstance(ids,str):ids=[ids]
    known={'tivo:ue.'+str(2147482900+area*10+app) for area in range(len(AREAS)) for app in range(len(APPS))}
    known.update(('tivo:ue.2147482890','tivo:ue.2147482891'))
    # On Demand combines our rows with YouTube's reply. The firmware can ask
    # for a batch containing both providers, so recognize their union while
    # letting any unknown original-firmware ID fall through to native Mind.
    from youtube_app import AREAS as youtube_areas
    known.update('tivo:ue.'+identity for identity in youtube_areas.values())
    return bool(ids) and set(ids)<=known


def ui_reply(request):
    if request.get('displayArea'):return ui_elements(request['displayArea'])
    ids=request.get('uiElementId') or []
    if isinstance(ids,str):ids=[ids]
    return [row for area in AREAS for row in ui_elements(area) if row['uiElementId'] in ids]
