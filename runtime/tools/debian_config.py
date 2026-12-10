"""Literal user settings for an installed MIPSdvr client. No shell evaluation."""
import configparser
import json
import os
import tempfile
from pathlib import Path

HOST = Path('/etc/opente3/host.json')


def host_settings():
    return json.loads(HOST.read_text())


def config_path():
    return Path(os.environ.get('OPENTE3_CONFIG') or host_settings()['config'])


def read_settings(path=None):
    config=configparser.ConfigParser(interpolation=None)
    # utf-8-sig: Windows editors (Notepad etc.) save a byte-order mark, which
    # configparser otherwise rejects ("no section headers"), so a hand edit
    # such as re-enabling autoboot silently failed to apply.
    try:
        with Path(path or config_path()).open(encoding='utf-8-sig') as handle:
            config.read_file(handle)
    except FileNotFoundError:
        pass
    # ConfigParser.read silently ignores permission failures. Returning an
    # empty configuration then lets a helper erase every provider when it
    # saves a single channel preference. Unreadable settings must fail closed.
    return config


def other_servers_enabled(config):
    return config.getboolean('media','other_servers_experimental',fallback=False)


def media_server_type(config,section):
    fallback='emby' if section.startswith('emby.') else 'plex' if section.startswith('plex.') else 'jellyfin'
    kind=config.get(section,'type',fallback=fallback).strip().lower()
    return kind if kind in ('jellyfin','emby','plex') else 'jellyfin'


def jellyfin_servers(config):
    """Every configured Jellyfin server, primary first.

    The primary is [jellyfin] (set in setup); more come from [jellyfin.2],
    [jellyfin.3], ... (Settings > MIPSdvr > Add Jellyfin Server), any number.
    Each: dict(section, url, token, user_id); incomplete sections are skipped."""
    sections = ['jellyfin'] + sorted((s for s in config.sections() if s.startswith(('jellyfin.','emby.','plex.'))),
                                     key=lambda s: int(s.split('.', 1)[1]) if s.split('.', 1)[1].isdigit() else 10**9)
    servers = []
    for section in sections:
        kind=media_server_type(config,section)
        if kind!='jellyfin' and not other_servers_enabled(config):continue
        url = config.get(section, 'server', fallback='').strip()
        token = config.get(section, 'access_token', fallback='').strip()
        if url and token:
            servers.append({'section': section, 'url': url, 'token': token,'type':kind,
                            'user_id': config.get(section, 'user_id', fallback='').strip() or None,
                            'name': provider_name(config,section),
                            'hidden': config.getboolean(section,'hidden',fallback=False),
                            'internal_provider': config.get(section,'internal_provider',fallback='')})
    return servers


def managed_jellyfin_servers(config):
    """Providers the user manages as servers; device-owned inputs stay separate."""
    return [server for server in jellyfin_servers(config)
            if server['section']!='jellyfin.local' and not server['hidden']]

def live_tv_source_choices(config):
    """Local inputs are selectable for TV without exposing their service account."""
    return [server for server in jellyfin_servers(config)
            if not server['hidden'] or
            server['section']=='jellyfin.local' and server['internal_provider']=='local_channels']


def provider_name(config,section):
    value=' '.join(config.get(section,'provider_name',fallback='').split())[:48]
    if value:return value
    suffix=section.partition('.')[2]
    kind=media_server_type(config,section)
    return {'jellyfin':'Jellyfin','emby':'Emby','plex':'Plex'}[kind]+(' '+suffix if suffix.isdigit() else '')


def live_tv_servers(config):
    """Sections that supply Live TV and the guide: 'all' (default) or one."""
    choice = config.get('livetv', 'servers', fallback='all').strip() or 'all'
    sections = [s['section'] for s in jellyfin_servers(config)]
    if choice == 'all' or choice not in sections:return sections
    # Local inputs supplement the selected network provider rather than
    # becoming another server in the user-facing provider selector.
    return [section for section in sections if section==choice or section=='jellyfin.local']


def connection_environment(config):
    result={}
    available=jellyfin_servers(config)
    selected=next((row for row in available if row['section']=='jellyfin'),None)
    # Device-owned Local Channels is sufficient for a standalone appliance.
    # Keep its real section/ownership; never duplicate it as a saved primary.
    if selected is None:
        selected=next((row for row in available if row['section']=='jellyfin.local' and row['internal_provider']=='local_channels'),None)
    if selected is None:
        selected=next((row for row in available if row['section']!='jellyfin.local' and not row['hidden']),None)
    if selected is None:return result
    section=selected['section']
    for key,setting in [('URL','server'),('TOKEN','access_token'),('USER_ID','user_id'),('MODE','metadata_mode'),('DB','database')]:
        value=config.get(section,setting,fallback='').strip()
        if value:result['OPENTE3_JELLYFIN_'+key]=value
    if section!='jellyfin':result['OPENTE3_JELLYFIN_PROVIDER_SECTION']=section
    if selected['type']!='jellyfin':result['OPENTE3_MEDIA_SERVER_TYPE']=selected['type']
    return result


def save_settings(config,path=None):
    path=Path(path or config_path());path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    try:owner=path.stat()
    except FileNotFoundError:owner=path.parent.stat()
    fd,name=tempfile.mkstemp(prefix=path.name+'.',suffix='.tmp',dir=path.parent)
    temporary=Path(name)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as output:
            # Privileged network/startup helpers must keep the desktop
            # account's ownership when atomically replacing its settings.
            if hasattr(os,'fchown') and os.geteuid()==0:
                os.fchown(output.fileno(),owner.st_uid,owner.st_gid)
            config.write(output);output.flush();os.fsync(output.fileno())
        os.replace(temporary,path)
    finally:
        temporary.unlink(missing_ok=True)
