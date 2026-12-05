"""Publish real host/provider information for the original SD information page.

No network requests are made here. Names and timestamps are display data;
The Host Connection page also receives the real LAN details. Credentials and
the firmware's internal identity never enter these display files.
"""
from contextlib import closing
from html import escape
import json
import os
from pathlib import Path
import signal
import sqlite3
import threading
import time


def text(path, fallback='Unknown'):
    try:return ' '.join(Path(path).read_text().split())[:160] or fallback
    except OSError:return fallback


def hardware_value(path):
    value=text(path)
    if value.casefold() in ('to be filled by o.e.m.','default string','system product name','none','not specified'):
        return 'Unknown'
    return value


def hdmi_status(root=Path('/sys/class/drm')):
    states=[text(p,'unknown').lower() for p in root.glob('card*-HDMI-A-*/status')]
    if 'connected' in states:return 'Connected'
    if states and all(s=='disconnected' for s in states):return 'Not connected'
    return 'Unknown' if states else 'No HDMI connector reported'


def stamp(value):
    try:return time.strftime('%d %b %Y %H:%M:%S',time.localtime(float(value))) if value else 'Not recorded'
    except (OverflowError,ValueError,TypeError):return 'Not recorded'


def connection(stats, now):
    success=stats.get('last_success') or 0;failure=stats.get('last_failure') or 0
    if not success and not failure:return 'Not checked yet'
    if failure>success:return 'Last request failed'+(' ('+stats['failure']+')' if stats.get('failure') else '')
    return 'Connected' if now-success<120 else 'Last request succeeded'


def indexing(stats, now):
    if stats.get('indexing') and now-(stats.get('index_seen') or 0)<180:return 'Indexing library'
    if stats.get('last_index'):return 'Last indexed '+stamp(stats['last_index'])
    return 'No index time recorded'


def provider_rows(servers, read, now):
    rows=[];indices=[]
    for server in servers:
        from jellyfin_connection_stats import identity
        stats=read(identity(server['url'],server['token']))
        name=' '.join(server['name'].split())[:48] or 'Jellyfin'
        indices.append(indexing(stats,now)=='Indexing library')
        next_check=stats.get('next_check') or 0
        rows.extend([(name+' Connection:',connection(stats,now)),
                     ('  Last Attempt:',stamp(stats.get('last_attempt'))),
                     ('  Last Successful:',stamp(stats.get('last_success'))),
                     ('  Indexing:',indexing(stats,now)),
                     ('  Next Scheduled:',stamp(next_check)+' (refresh check)' if next_check>now else 'No refresh check scheduled')])
    if not rows:rows=[('Jellyfin Connection:','No providers configured')]
    active=sum(indices)
    summary=(f'{active} provider'+('s' if active!=1 else '')+' indexing') if active else 'Idle'
    return rows,summary if servers else 'No providers configured'


def table(rows):
    # Same original TVML table vocabulary and column proportions used by
    # TvSettingsSystemInformation. SiTvmlArea supplies layout and font metrics.
    return '<tvml name="tvml"><table name="table">'+''.join(
        '<tr name="row"><td width="44%">'+escape(label)+'</td><td width="2%"/>'
        '<td name="info" width="54%">'+escape(value)+'</td></tr>' for label,value in rows)+'</table></tvml>'


def snapshot(config, *, etc=Path('/etc'), sys=Path('/sys'), read=None, now=None):
    from debian_config import jellyfin_servers
    from jellyfin_connection_stats import read as read_stats
    now=time.time() if now is None else now
    providers,indices=provider_rows(jellyfin_servers(config),read or read_stats,now)
    from battery_info import snapshot as battery_snapshot
    battery=battery_snapshot(sys/'class/power_supply')
    if battery['available']:
        percentage=str(battery['percentage'])+'%' if battery['percentage'] is not None else 'Unavailable'
        providers.insert(0,('Battery Percentage:',percentage))
    try:
        version=json.loads((etc/'opentivo/version.json').read_text())['version']
    except (OSError,ValueError,KeyError):version='Unversioned development build'
    # Never infer the user's country from the US-only firmware, timezone or
    # language. Old installs without a saved selection say so explicitly.
    country=text(etc/'opentivo/country','Not saved — select country in setup')
    return {66:('Manufacturer Brand:',hardware_value(sys/'class/dmi/id/sys_vendor')),
            67:('Platform:',hardware_value(sys/'class/dmi/id/product_name')),
            68:('OpenTiVo Version:',str(version)[:96]),
            110:('Indexing:',indices),111:('@tvml',table(providers)),
            133:('Country:',country),152:('HDMI Status:',hdmi_status(sys/'class/drm'))}


def host_information(config,sys=Path('/sys'),network=None):
    from app_identity import dvr_name,version
    from debian_config import jellyfin_servers
    from host_network import real
    net=real() if network is None else network
    net=net or {}
    hardware=hardware_value(sys/'class/dmi/id/sys_vendor')+' '+hardware_value(sys/'class/dmi/id/product_name')
    names=', '.join(item['name'] for item in jellyfin_servers(config)) or 'None configured'
    connection='Wi-Fi' if net.get('type') in ('wifi','802-11-wireless') else 'Ethernet' if net else 'Disconnected'
    return {37:('OpenTiVo Host',''),39:('DVR name:',dvr_name()),41:('Hardware:',hardware.strip()),
        43:('OpenTiVo version:',version()),45:('Jellyfin providers:',names),47:('MAC address:',net.get('mac') or 'Unavailable'),
        51:('Network Connection',''),53:('Connection:',connection),55:('Network:',net.get('connection') or 'Unavailable'),
        56:('IP address:',net.get('address') or 'Unavailable'),58:('Gateway:',net.get('router') or 'Unavailable'),
        60:('DNS:',', '.join(net.get('dns') or []) or 'Unavailable')}


def publish(data,config,**kwargs):
    folder=Path(data)/'system-info';folder.mkdir(mode=0o700,exist_ok=True)
    owner=None
    if hasattr(os,'geteuid') and os.geteuid()==0:
        from linux_host import runtime_account
        owner=runtime_account();os.chown(folder,owner.pw_uid,owner.pw_gid)
    payload=wire(snapshot(config,**kwargs))
    if len(payload.encode())>60000:raise ValueError('Too many provider information rows')
    pending=folder/'status.tsv.new';pending.write_text(payload,encoding='utf-8');pending.chmod(0o600)
    if owner:os.chown(pending,owner.pw_uid,owner.pw_gid)
    os.replace(pending,folder/'status.tsv')
    from battery_info import snapshot as battery_snapshot,enabled
    battery=battery_snapshot(kwargs.get('sys',Path('/sys'))/'class/power_supply')
    battery['show']=battery['available'] and enabled(config)
    pending=folder/'battery.json.new';pending.write_text(json.dumps(battery));pending.chmod(0o600)
    if owner:os.chown(pending,owner.pw_uid,owner.pw_gid)
    os.replace(pending,folder/'battery.json')
    from host_network import real
    network=real()
    host=host_information(config,sys=kwargs.get('sys',Path('/sys')),network=network or {})
    pending=folder/'host.tsv.new'
    pending.write_text(''.join(str(i)+'\t'+table([(label,value)])+'\n' for i,(label,value) in host.items()),encoding='utf-8')
    pending.chmod(0o600)
    if owner:os.chown(pending,owner.pw_uid,owner.pw_gid)
    os.replace(pending,folder/'host.tsv')
    from network_summary import wire as network_wire
    pending=folder/'network-summary.tsv.new'
    pending.write_text(network_wire(data,network),encoding='utf-8');pending.chmod(0o600)
    if owner:os.chown(pending,owner.pw_uid,owner.pw_gid)
    os.replace(pending,folder/'network-summary.tsv')
    return folder


def wire(rows):
    return ''.join(f'{index}\t@tvml\t'+(value if label=='@tvml' else
        table([(label,value)]))+'\n'
        for index,(label,value) in rows.items())


def prepare(data):
    from debian_config import read_settings
    folder=publish(data,read_settings())
    visible=folder/'central-visible'
    if not visible.exists():visible.write_text('0\n');visible.chmod(0o600)
    if hasattr(os,'geteuid') and os.geteuid()==0:
        from linux_host import runtime_account
        owner=runtime_account();os.chown(visible,owner.pw_uid,owner.pw_gid)
    return folder


def main():
    from setup_linux_translation import data_root
    from debian_config import read_settings
    stop=threading.Event()
    for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,lambda *_:stop.set())
    while not stop.is_set():
        try:publish(data_root(),read_settings())
        except (OSError,ValueError):pass
        stop.wait(5)


if __name__=='__main__':main()
