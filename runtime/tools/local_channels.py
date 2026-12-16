"""Local Channels settings client; no server credentials enter native UI."""
import json
from pathlib import Path
import socket
from local_channels_tvlist import IPC_BYTES

ROOT=Path('/run/opentivo-local-channels')
SOCKET=ROOT/'control.sock'


class TvListRecordingConflict(ValueError):pass


def _request(action,**values):
    request=json.dumps(dict(action=action,**values),ensure_ascii=False).encode()+b'\n'
    if len(request)>IPC_BYTES:raise ValueError('Local Channels request is too large')
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
        connection.settimeout(60 if action in ('export_tvlist','import_tvlist') else 3)
        connection.connect(str(SOCKET));connection.sendall(request)
        response=bytearray()
        while b'\n' not in response:
            block=connection.recv(8192)
            if not block:break
            response.extend(block)
            if len(response)>IPC_BYTES:raise ValueError('Local Channels response is too large')
    result=json.loads(response)
    if not result.get('ok'):
        error=TvListRecordingConflict if result.get('code')=='tvlist-recording-conflict' else ValueError
        raise error(result.get('error') or 'Local Channels could not be changed')
    return result.get('result')


def status():
    try:
        value=json.loads((ROOT/'status.json').read_text())
        if isinstance(value,dict):return value
    except (OSError,ValueError):pass
    return dict(installed=False,busy=False,phase='unavailable',
                message='Local Channels settings are not available yet.',stream_count=0,epg_count=0)


def request_install():return _request('install')
def refresh():return _request('refresh')
def refresh_guide():return _request('refresh_guide')
def share_media():return _request('share_media')
def list_streams():return _request('list_streams')
def save_stream(name,url,identifier=None,kind='auto',channel_id=''):
    return _request('save_stream',name=name,url=url,identifier=identifier,kind=kind,channel_id=channel_id)
def remove_stream(identifier):return _request('remove_stream',identifier=identifier)
def list_epg():return _request('list_epg')
def save_epg(name,url,identifier=None):return _request('save_epg',name=name,url=url,identifier=identifier)
def remove_epg(identifier):return _request('remove_epg',identifier=identifier)

def export_tvlist():return _request('export_tvlist')
def import_tvlist(document):return _request('import_tvlist',document=document)
def tvlist_status(identifier):return _request('tvlist_status',identifier=identifier)


def helper_unit():
    return '''[Unit]
Description=MIPSdvr Local Channels settings
After=network.target
[Service]
Type=simple
ExecStart=/usr/bin/python3 /opt/opente3/project/tools/local_channels_setup.py
Restart=on-failure
RestartSec=3
UMask=0077
Nice=10
[Install]
WantedBy=multi-user.target
'''


def engine_unit():
    return '''[Unit]
Description=MIPSdvr Local Channels
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
User=opentivo-local-channels
Group=opentivo-local-channels
ExecStart=/usr/bin/jellyfin --datadir /var/lib/opentivo-local-channels/server --configdir /var/lib/opentivo-local-channels/config --cachedir /var/cache/opentivo-local-channels --logdir /var/lib/opentivo-local-channels/log --webdir /usr/share/jellyfin/web --ffmpeg /var/lib/opentivo-local-channels/bin/ffmpeg --nowebclient
Restart=on-failure
RestartSec=4
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
ReadWritePaths=/var/lib/opentivo-local-channels /var/cache/opentivo-local-channels
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK
[Install]
WantedBy=multi-user.target
'''
