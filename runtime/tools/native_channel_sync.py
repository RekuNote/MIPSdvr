"""Reconcile owned Jellyfin channels through the firmware's original NPK API.

No SQL or source-image writes. Failed channels lose RECEIVED in My Channels;
restored/new channels retain their assigned numbers. Work runs off the UI path.
"""
import contextlib
import io
import json
from pathlib import Path
import re
import secrets
import shlex

from guest_console import execute
from jellyfin_guide import channel_map
from push_guest_tool import upload

BOOT=Path(__file__).resolve().parents[1]/'research/brf/boot'


def key(entry):return '.'.join(map(str,entry['number']))


def changes(owned,allowed,entries,limit=12):
    desired={key(entry):entry for entry in entries}
    disabled=[(number,False,None) for number in allowed if number not in desired]
    enabled=[(number,True,entry) for number,entry in desired.items()
             if allowed.get(number)!=entry['id']]
    return (disabled+enabled)[:limit]


TCL=r'''
proc find_owned {major minor} {
 set number [list .type TvBusChannelNumberV2 major $major]
 if {$minor} {lappend number minor $minor}
 set query [list .type TvNpkChannelFindRequest channelSearchCriteria [list .type TvNpkChannelDefinition channelNumber $number] eDefinitionFlags ALL fFindOnlyOneChannel true]
 array set found [tvidl serialtolist [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $query]]]
 if {$found(eStatus) ne "OK" || [llength $found(vChannels)] != 1} {error "Expected one owned channel"}
 array set channel [lindex $found(vChannels) 0]
 if {($channel(channelBits)&256)==0} {error "Refusing to update a non-CREATE_REAL channel"}
 return [array get channel]
}
proc receive_owned {major minor enabled} {
 array set channel [find_owned $major $minor]
 if {($channel(channelBits)&2) != 2*$enabled} {
  set value NONE
  if {$enabled} {set value RECEIVED}
  set changed [list .type TvNpkChannelChangedBits idChannel $channel(idChannel) bitMask RECEIVED newValues $value]
  set request [list .type TvNpkChangedBitsChannelList vChangedBitsChannelList [list $changed]]
  array set result [tvidl serialtolist [tvbus simplecall TvNpkChannelSetBits [tvidl listtoserial $request]]]
  if {$result(.type) ne "TvBusSucceeded"} {error "Native availability update failed"}
  array unset channel
  array set channel [find_owned $major $minor]
  if {($channel(channelBits)&2) != 2*$enabled} {error "Native availability readback differs"}
 }
}
'''


def script(plan,nonce):
    lines=[TCL]
    for number,enabled,entry in plan:
        major,minor=map(int,number.split('.'))
        if not 1<=major<=65535 or not 0<=minor<=32767:raise ValueError('Invalid channel number')
        if enabled:
            from native_rf import network_fields
            rf_fields=network_fields(major,minor)
            # Names are data even when they contain Tcl metacharacters.
            lines += [f'set name [encoding convertfrom utf-8 [binary format H* {{{entry["name"].encode().hex()}}}]]',
                f'set number [list .type TvBusChannelNumberV2 major {major}'+(f' minor {minor}' if minor else '')+']',
                'set channel [list .type TvNpkChannelDefinition channelNumber $number strCallSign $name strLongName $name'+rf_fields+']',
                'set request [list .type TvNpkChannelCreateRealRequest channel $channel fSaveChannel true]',
                'array unset result; array set result [tvidl serialtolist [tvbus simplecall TvNpkChannelCreateRealQuery [tvidl listtoserial $request]]]',
                'if {$result(eStatus) ne "OK"} {error "Native channel import failed"}']
        lines.append(f'receive_owned {major} {minor} {int(enabled)}')
    lines += [f'puts OPENTE3_CHANNEL_SYNC_OK_{nonce}', 'flush stdout', 'exit']
    return '\n'.join(lines)+'\n'


class NativeChannels:
    def __init__(self,client,active=BOOT/'active-session.json'):
        self.client,self.active=client,Path(active)
        self.state=None

    def sync(self,entries):
        if not self.active.is_file():return
        session=json.loads(self.active.read_text())
        log=Path(session['serial_log'])
        if not log.is_file() or not re.search(r'OPENTE3_CHANNEL_IMPORT accepted=\d+ failed=0',log.read_text(errors='replace')):return
        # A guide refresh can temporarily expose an incomplete inventory.
        if any(t.get('Key')=='RefreshGuide' and t.get('State')=='Running'
               for t in self.client.get('ScheduledTasks')):return
        stamp=session['serial_log']
        path=log.parent/'native-channel-state.json'
        if self.state is None or self.state['session']!=stamp:
            saved=json.loads(path.read_text()) if path.exists() else {}
            if saved.get('session')==stamp:self.state=saved
            else:
                text=execute(session['console_port'],'/bin/busybox cat /etc/opente3-jellyfin-channel-map.tsv',10)
                rows=re.findall(r'(?m)^(\d+)[ \t]+(\d+)[ \t]+([0-9a-f]{32})[ \t\r]*$',text)
                if not rows:raise ValueError('Missing owned native channel map')
                owned={f'{int(a)}.{int(b)}':identity for a,b,identity in rows}
                self.state=dict(session=stamp,owned=owned,allowed=dict(owned))
        plan=changes(self.state['owned'],self.state['allowed'],entries)
        if not plan:return
        nonce=secrets.token_hex(12)
        tool=log.parent/'native-channel-sync.tcl';tool.write_text(script(plan,nonce),encoding='ascii')
        with contextlib.redirect_stdout(io.StringIO()):
            upload(session['console_port'],tool,'/run/opente3-channel-sync.tcl')
        output=execute(session['console_port'],
            'LD_PRELOAD=/lib/libopente3_guest.so:/lib/librt.so.1 /bin/busybox timeout 50 '
            '/tvbin/tivosh /run/opente3-channel-sync.tcl',55)
        (log.parent/'native-channel-sync.log').write_text(output)
        if 'OPENTE3_CHANNEL_SYNC_OK_'+nonce not in output:raise ValueError('Native channel synchronization failed')
        owned=dict(self.state['owned']);allowed=dict(self.state['allowed'])
        for number,enabled,entry in plan:
            if enabled:owned[number]=allowed[number]=entry['id']
            else:allowed.pop(number,None)
        updated=dict(session=stamp,owned=owned,allowed=allowed)
        media=log.parent/'native-current-channel-map.tsv'
        media.write_bytes(channel_map([dict(number=tuple(map(int,k.split('.'))),id=v) for k,v in allowed.items()]))
        with contextlib.redirect_stdout(io.StringIO()):
            uploaded=upload(session['console_port'],media,'/etc/opente3-jellyfin-channel-map.tsv')
        if f'{media.stat().st_size} /etc/opente3-jellyfin-channel-map.tsv' not in uploaded.replace('\r',''):
            raise ValueError('Native media map upload failed')
        pending=path.with_suffix('.pending');pending.write_text(json.dumps(updated,indent=2));pending.replace(path)
        self.state=updated
        print(f'OPENTE3_NATIVE_CHANNELS_SYNCED changed={len(plan)} available={len(allowed)}',flush=True)
