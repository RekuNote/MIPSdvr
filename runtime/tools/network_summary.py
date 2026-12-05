"""Facts for existing Network Connection widgets, never a replacement screen.

Link state comes from physical host networking. Internet reachability comes
only from the separately bounded connection check, not a route or provider.
"""
import json
from pathlib import Path
import re
import subprocess
import time


def wifi_details(network):
    if not network or network.get('type') not in ('wifi','802-11-wireless'):return {}
    try:
        output=subprocess.check_output(['nmcli','-t','--escape','yes','-f','IN-USE,SSID,SIGNAL',
            'device','wifi','list','ifname',network['device'],'--rescan','no'],text=True,timeout=2)
        for line in output.splitlines():
            fields=re.split(r'(?<!\\):',line)
            if len(fields)==3 and fields[0]=='*':
                signal=int(fields[2])
                return {'ssid':fields[1].replace(r'\:',':').replace(r'\\','\\'),
                        'signal':max(0,min(100,signal))}
    except (OSError,subprocess.SubprocessError,ValueError,KeyError):pass
    return {}


def clean(value):return ' '.join(str(value).split())[:96]


def stamp(value):
    try:return time.strftime('%d %b %I:%M%p',time.localtime(float(value))).lower() if value else 'Not checked'
    except (OverflowError,ValueError,TypeError):return 'Not checked'


def snapshot(data,network,*,now=None,wifi=None):
    now=time.time() if now is None else now
    try:
        state=json.loads((Path(data)/'system-info/network-check.json').read_text())
        if not isinstance(state,dict):state={}
    except (OSError,ValueError):state={}
    last=state.get('last_attempt') or 0
    try:fresh=0<=now-float(last)<=300
    except (ValueError,TypeError):fresh=False;last=0
    checked=bool(last and state.get('complete'))
    success=state.get('internet') is True
    status=('Internet available' if success else 'Internet unavailable') if checked and fresh else (
        'Last check succeeded' if success else 'Last check failed') if checked else 'Not checked'
    providers=state.get('providers') or {}
    reason=('Media providers: '+str(sum(v is True for v in providers.values()))+' of '+str(len(providers))+' available'
            if isinstance(providers,dict) and providers else 'Select Connect to check')
    connected=bool(network and network.get('address'))
    wireless=connected and network.get('type') in ('wifi','802-11-wireless')
    details=(wifi_details(network) if wifi is None else wifi) if wireless else {}
    last_success=state.get('last_success') or (last if checked and success else 0)
    texts={63:'Last status:',64:status,65:reason,66:'Last success:',67:stamp(last_success),
        68:'Last check:',69:stamp(last),70:'Next check:',71:'Not scheduled',72:'Network connection details:',
        73:'No network connection.',74:'Type:',75:'Wi-Fi' if wireless else 'Ethernet',
        76:'SSID:',77:details.get('ssid') or 'Unavailable',78:'Signal:',
        79:str(details['signal'])+'%' if details.get('signal') is not None else 'Unavailable',
        80:'IP:',81:(network or {}).get('address') or 'Unavailable',
        82:'MAC:',83:(network or {}).get('mac') or 'Unavailable'}
    visibility={57:True,58:True,59:not connected,60:connected,61:wireless,62:connected}
    return texts,visibility


def wire(data,network,**kwargs):
    texts,visibility=snapshot(data,network,**kwargs)
    return (''.join('T\t'+str(index)+'\t'+clean(value)+'\n' for index,value in texts.items())+
            ''.join('V\t'+str(index)+'\t'+str(int(value))+'\n' for index,value in visibility.items()))
