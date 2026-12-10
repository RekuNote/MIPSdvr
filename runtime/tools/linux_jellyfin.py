"""Resolve the configured local Windows Jellyfin from its Linux host.

Connection secrets stay in process environment, never in reports or commands.
"""
import json,os,socket,struct
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit
from urllib.request import urlopen
from jellyfin_catalog import Jellyfin,load_local_config

def _addresses(configured,local=False):
    parsed=urlsplit(configured);candidates=[configured]
    try:wsl='microsoft' in Path('/proc/sys/kernel/osrelease').read_text().lower()
    except OSError:wsl=False
    # The device-owned server is genuinely loopback; never translate it to
    # the Windows host when exercising the same code under WSL.
    if not local and parsed.hostname in ('localhost','127.0.0.1','::1') and wsl:
        for line in Path('/proc/net/route').read_text().splitlines()[1:]:
            fields=line.split()
            if fields[1]=='00000000':
                gateway=socket.inet_ntoa(struct.pack('<I',int(fields[2],16)))
                host=gateway+(f':{parsed.port}' if parsed.port else '')
                candidates.append(urlunsplit((parsed.scheme,host,parsed.path,'','')));break
    return candidates


def environment(allow_offline=False):
    """Choose a verified Live TV account without changing saved ownership."""
    load_local_config();servers=[];settings=None
    try:
        from debian_config import read_settings,jellyfin_servers,live_tv_servers
        settings=read_settings();eligible=set(live_tv_servers(settings))
        servers=[server for server in jellyfin_servers(settings) if server['section'] in eligible]
    except (OSError,KeyError,ValueError):pass
    if not servers:
        configured=os.environ.get('OPENTE3_JELLYFIN_URL');token=os.environ.get('OPENTE3_JELLYFIN_TOKEN')
        if not configured or not token:raise ValueError('No Jellyfin connection is configured')
        servers=[dict(section='jellyfin',url=configured,token=token,user_id=os.environ.get('OPENTE3_JELLYFIN_USER_ID'),type=os.environ.get('OPENTE3_MEDIA_SERVER_TYPE','jellyfin'))]
    preferred=os.environ.get('OPENTE3_JELLYFIN_PROVIDER_SECTION','jellyfin')
    if settings is not None and preferred not in {server['section'] for server in servers}:
        choice=settings.get('livetv','servers',fallback='all').strip()
        if choice!='all':preferred=choice
    servers.sort(key=lambda server:(0 if server['section']==preferred else
                                    1 if server['section']=='jellyfin' else
                                    2 if server['section']=='jellyfin.local' else 3))
    denied=False
    for server in servers:
        for address in _addresses(server['url'],server['section']=='jellyfin.local'):
            try:
                kind=server.get('type','jellyfin')
                if kind=='jellyfin':
                    with urlopen(address.rstrip('/')+'/System/Info/Public',timeout=3) as response:json.load(response)
                    client=Jellyfin(address,server['token'],server['user_id'])
                else:
                    client=Jellyfin(address,server['token'],server['user_id'],server_type=kind)
                    client.get('System/Info/Public',_timeout=3)
                policy=client.get('Users/'+client.user_id,_timeout=3).get('Policy',{})
                permitted=policy.get('EnableLiveTvAccess') if kind=='jellyfin' else policy.get('EnableMediaPlayback',True)
                if policy.get('IsDisabled') or not permitted:
                    denied=True;continue
            except (OSError,ValueError):continue
            result={key:value for key,value in os.environ.items() if key.startswith('OPENTE3_JELLYFIN_')}
            result.update(OPENTE3_JELLYFIN_URL=address,OPENTE3_JELLYFIN_TOKEN=server['token'],
                          OPENTE3_JELLYFIN_USER_ID=client.user_id,OPENTE3_JELLYFIN_PROVIDER_SECTION=server['section'],
                          OPENTE3_JELLYFIN_MODE='api',OPENTE3_JELLYFIN_STARTUP_OFFLINE='0')
            if kind!='jellyfin':result['OPENTE3_MEDIA_SERVER_TYPE']=kind
            return result
    if allow_offline:
        # Opening Settings is still possible when every eligible source is
        # down. No failed account is described as newly authorized.
        result={key:value for key,value in os.environ.items() if key.startswith('OPENTE3_JELLYFIN_')}
        result.update(OPENTE3_JELLYFIN_MODE='api',OPENTE3_JELLYFIN_STARTUP_OFFLINE='1')
        return result
    raise ValueError('The configured Jellyfin user cannot access Live TV' if denied else
                     'No configured Live TV provider is reachable')

if __name__=='__main__':
    environment()
    print('Jellyfin reachable from Debian; selected user Live TV permission verified')
