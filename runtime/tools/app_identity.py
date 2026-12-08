"""The same installed identity for setup, authenticated APIs and playback."""
import json,re
from urllib.parse import quote
from pathlib import Path


def version():
    for path in (Path('/etc/opentivo/version.json'),Path(__file__).resolve().parents[1]/'resources/version.json'):
        try:
            value=json.loads(path.read_text())['version']
            if re.fullmatch(r'[0-9A-Za-z.+-]{1,96}',value):return value
        except (OSError,ValueError,TypeError,KeyError):pass
    return 'development'


def device_id():
    # Preserve the existing installed client's id when names/version change.
    return 'opente3'


def dvr_name():
    try:name=Path('/etc/opentivo/device-name').read_text(encoding='utf-8').strip()
    except OSError:name=''
    if not name:
        try:host=Path('/etc/hostname').read_text().strip()
        except OSError:host=''
        name='My OpenTiVo' if host=='my-opentivo' else host
    return ''.join(ch for ch in name if ch.isprintable())[:32] or 'OpenTiVo'


def authorization(token=None,identity=None):
    current=version()
    # Jellyfin's official SDK encodes every header value with encodeURIComponent.
    # This also keeps non-ASCII DVR names valid in HTTP header transport.
    values=[('Client','OpenTiVo '+current),('Device',dvr_name()),
            ('DeviceId',identity or device_id()),('Version',current)]
    if token:values.append(('Token',token))
    return 'MediaBrowser '+', '.join(key+'="'+quote(str(value),safe="~()*!'")+'"' for key,value in values)


def user_agent():
    """Sent with every server request: some servers refuse an unnamed app."""
    return 'MIPSdvr/'+version()
