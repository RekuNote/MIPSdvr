"""Explicit, disabled-by-default adapters for user-owned media accounts."""
from urllib.parse import urlsplit,urlunsplit

KINDS=frozenset(('jellyfin','emby','plex'))


def server_base_url(kind,url):
    value=str(url).rstrip('/')
    parsed=urlsplit(value)
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment:
        raise ValueError('Use an HTTP or HTTPS media-server address')
    if kind=='emby' and not parsed.path.rstrip('/').lower().endswith('/emby'):
        value=urlunsplit((parsed.scheme,parsed.netloc,parsed.path.rstrip('/')+'/emby','',''))
    return value


def configured_kind(url,token,config=None):
    """Match both endpoint and account, including settings hidden by the gate."""
    if config is None:
        try:
            from debian_config import read_settings
            config=read_settings()
        except (OSError,KeyError,ValueError):return 'jellyfin'
    from debian_config import media_server_type,other_servers_enabled
    for section in config.sections():
        if section!='jellyfin' and not section.startswith(('jellyfin.','emby.','plex.')):continue
        kind=media_server_type(config,section)
        saved=config.get(section,'server',fallback='').strip()
        if not saved or config.get(section,'access_token',fallback='').strip()!=token:continue
        try:matches=server_base_url(kind,saved)==server_base_url(kind,url)
        except ValueError:continue
        if not matches:continue
        if kind!='jellyfin' and not other_servers_enabled(config):
            raise ValueError('Other Media Servers (EXPERIMENTAL) is off')
        return kind
    return 'jellyfin'


def client_class(url,token,server_type=None):
    kind=(server_type or configured_kind(url,token)).lower()
    if kind not in KINDS:raise ValueError('Unknown media-server type')
    if kind=='jellyfin':return None
    from debian_config import other_servers_enabled,read_settings
    try:enabled=other_servers_enabled(read_settings())
    except (OSError,KeyError,ValueError):enabled=False
    if not enabled:raise ValueError('Other Media Servers (EXPERIMENTAL) is off')
    if kind=='emby':
        from emby_client import EmbyClient
        return EmbyClient
    from plex_client import PlexClient
    return PlexClient
