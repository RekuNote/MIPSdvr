"""Bounded real internet/provider checks for the original Settings screen.

Workers never change the current connection or expose URLs or credentials.
Even a blocked name resolver cannot strand the UI or the check coordinator.
"""
import json
from pathlib import Path
import socket
import ssl
import threading
import time


def internet():
    context=ssl.create_default_context()
    for host,name in (('1.1.1.1','one.one.one.one'),('8.8.8.8','dns.google')):
        try:
            with socket.create_connection((host,443),timeout=2) as connection:
                with context.wrap_socket(connection,server_hostname=name) as secure:
                    secure.sendall(('HEAD / HTTP/1.1\r\nHost: '+name+'\r\nConnection: close\r\n\r\n').encode('ascii'))
                    reply=secure.recv(1024).split(b'\r\n',1)[0]
                    if reply.startswith(b'HTTP/1.') and len(reply.split())>=2 and reply.split()[1] in (b'200',b'301',b'302'):return True
        except (OSError,ssl.SSLError):pass
    return False


def provider(server):
    from jellyfin_catalog import Jellyfin
    client=Jellyfin(server['url'],server['token'],server.get('user_id') or '_connection_probe_')
    # Public server identity is enough to verify availability; a separate
    # authenticated call makes an expired login visible as a failed result.
    client.get('System/Info/Public',_timeout=3)
    client.get('Users/Me',_timeout=3)
    return True


def check(data,publish,*,servers=None,timeout=10,probe_internet=internet,probe_provider=provider):
    from debian_config import read_settings,jellyfin_servers
    servers=jellyfin_servers(read_settings()) if servers is None else servers
    jobs=[('internet','Internet access',probe_internet)]
    for index,server in enumerate(servers[:16]):
        name=' '.join(str(server.get('name') or 'Jellyfin').split())[:40]
        if server.get('internal_provider')=='local_channels':name='Local Channels'
        jobs.append(('provider-'+str(index),name,lambda s=server:probe_provider(s)))
    attempted=time.time()
    lock=threading.Lock();results={};deadline=time.monotonic()+max(.1,min(15,timeout))
    def run(key,fn):
        try:ok=bool(fn())
        except (OSError,ValueError,RuntimeError,KeyError):ok=False
        with lock:results[key]=ok
    for key,_,fn in jobs:threading.Thread(target=run,args=(key,fn),daemon=True,name='Network availability probe').start()
    while True:
        with lock:snapshot=dict(results)
        finished=len(snapshot)==len(jobs) or time.monotonic()>=deadline
        rows=[(key,label+': '+('Connected' if snapshot[key] else 'Unavailable') if key in snapshot
               else label+(': Timed out' if finished else ': Checking...')) for key,label,_ in jobs]
        if len(jobs)==1:rows.append(('providers','No media providers configured.'))
        publish(rows)
        if finished:break
        time.sleep(.1)
    result={'last_attempt':attempted,'internet':snapshot.get('internet',False),
            'providers':{key:snapshot.get(key,False) for key,_,_ in jobs[1:]},'complete':True}
    root=Path(data)/'system-info';root.mkdir(parents=True,exist_ok=True)
    try:previous=json.loads((root/'network-check.json').read_text())
    except (OSError,ValueError):previous={}
    result['last_success']=attempted if result['internet'] else previous.get('last_success') or (previous.get('last_attempt',0) if previous.get('internet') else 0)
    pending=root/'network-check.json.new'
    pending.write_text(json.dumps(result));pending.chmod(0o600);pending.replace(root/'network-check.json')
    return result
