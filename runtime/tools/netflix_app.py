"""Netflix in the existing TiVo presentation, with independent private data."""
import json,os,socket,stat
from pathlib import Path
import netflix_package


def data_root():
    from youtube_app import data_root as root
    return root()


def web_enabled(data=None):
    """Research web frontend is opt-in; normal Apps keeps the original client."""
    return (Path(data or data_root())/'netflix/enable-web-frontend').is_file()


def viewer_ready(data=None):
    from youtube_app import process_start
    folder=Path(data or data_root())/'netflix'
    try:
        state=json.loads((folder/'control/ready.json').read_text())
        return (state.get('protocol')==1 and state.get('start') is not None
            and state['start']==process_start(state.get('pid',0))
            and stat.S_ISSOCK((folder/'input.sock').stat().st_mode))
    except (OSError,ValueError,TypeError):return False


def request_start(data=None):
    import time
    from usb_update_state import active
    if not web_enabled(data) or active() or not netflix_package.available() or not viewer_ready(data):return False
    folder=Path(data or data_root())/'netflix';folder.mkdir(mode=0o700,exist_ok=True)
    pending=folder/'launch.new';pending.write_text(str(time.time_ns()+650_000_000)+'\n')
    pending.chmod(0o600);pending.replace(folder/'launch');return True


def route_button(button,data=None):
    folder=Path(data or data_root())/'netflix'
    if not (folder/'control/active').is_file() or not viewer_ready(data):return False
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as client:
            client.settimeout(.1);client.sendto(button.encode('ascii'),str(folder/'input.sock'))
        return True
    except (OSError,UnicodeError):return False


def surface(data=None,report=print,mute=False):
    from youtube_app import Surface
    result=Surface(data,report,mute,application='netflix',package=netflix_package,magic=b'OTNF')
    return result


def ui_elements(area):
    from usb_update_state import active
    if area not in ('appsMenu','showcasesAndAppsRightPaneOptions') or not web_enabled() or active() or not netflix_package.available() or not viewer_ready():return []
    identity='2147482890' if area=='appsMenu' else '2147482891'
    return [dict(type='uiElement',uiElementId='tivo:ue.'+identity,displayName='Netflix',
        displayArea=area,displayRank=1100,buttonType='simpleRotatingAd',
        image=[dict(type='image',imageUrl='file:///tvbin/haxeapps/tivo_tcdui/images/providers/Source_Netflix_icon_sm.png',
            imageType=kind,width=32,height=32) for kind in ('gridIconProvider','jumpToIcon','partnerSourceLogo')],
        action=dict(type='uiNavigateAction',uri='opentivo:netflix'))]


def ui_request(request):
    if request.get('displayArea') in ('appsMenu','showcasesAndAppsRightPaneOptions'):return True
    ids=request.get('uiElementId') or []
    if isinstance(ids,str):ids=[ids]
    return bool(ids) and set(ids)<={'tivo:ue.2147482890','tivo:ue.2147482891'}


def ui_reply(request):
    if request.get('displayArea'):return ui_elements(request['displayArea'])
    ids=request.get('uiElementId') or []
    if isinstance(ids,str):ids=[ids]
    return [row for area in ('appsMenu','showcasesAndAppsRightPaneOptions') for row in ui_elements(area) if row['uiElementId'] in ids]
