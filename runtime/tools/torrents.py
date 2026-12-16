"""Unprivileged client for the optional local Torrents service."""
import configparser
import json
from pathlib import Path
import socket

ROOT=Path('/run/opentivo-torrents')
SOCKET=ROOT/'control.sock'


class TorrentsRequestError(ValueError):
    """A user-facing rejection returned by the device-owned torrent service."""


def request(action,timeout=120,**values):
    body=json.dumps(dict(values,action=action),ensure_ascii=False).encode()+b'\n'
    if len(body)>65536:raise ValueError('Torrents request is too large.')
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout);connection.connect(str(SOCKET));connection.sendall(body)
        answer=bytearray()
        while b'\n' not in answer:
            block=connection.recv(65536)
            if not block:break
            answer.extend(block)
            if len(answer)>8<<20:raise ValueError('Torrents response is too large.')
    result=json.loads(answer)
    if not result.get('ok'):raise TorrentsRequestError(result.get('error') or 'Torrents could not do that.')
    return result.get('result')


def status():
    result=None
    try:
        value=json.loads((ROOT/'status.json').read_text())
        if isinstance(value,dict):result=value
    except (OSError,ValueError):pass
    if result is None:
        result=dict(ready=False,enabled=False,busy=False,phase='unavailable',message='Torrents support is not ready.')
    try:
        from find_torrents import refresh
        refresh(result)
    except (OSError,ValueError,KeyError,TypeError,ImportError,configparser.Error):pass
    return result


def label(config=None):
    if config is None:
        from debian_config import read_settings
        config=read_settings()
    value=config.get('torrents','button_name',fallback='Torrents')
    return ' '.join(value.split())[:40] or 'Torrents'


def helper_unit():
    return '''[Unit]
Description=MIPSdvr Torrents settings
After=network.target opentivo-local-channels-setup.service
[Service]
Type=simple
ExecStart=/usr/bin/python3 /opt/opente3/project/tools/torrents_setup.py
Restart=on-failure
RestartSec=3
UMask=0077
Nice=10
[Install]
WantedBy=multi-user.target
'''
