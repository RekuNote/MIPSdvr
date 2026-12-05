"""Settings > Channels > "Hide Unavailable Channels" (pre-boot).

When [channels] hide_unavailable is on, channels that are greyed out
(unavailable stream, or no Jellyfin listings) are hidden with the firmware's
own Channel List bit (UclDb.UclChannelBodyAnnex RECEIVED, bit 2), exactly
like hiding one in Settings > Channels > Channel List.

It never interferes with the viewer's own choices: MIPSdvr records the
channels it hid itself in <data>/jellyfin/auto-hidden.json and only ever
un-hides those (when they work again, or the option is turned off). A channel
the viewer hid stays hidden; one the viewer shows again is dropped from the
record and is not hidden again until it next becomes unavailable after
being available.
"""
import json
from contextlib import closing
import sqlite3
import time
from pathlib import Path

RECEIVED = 2
STATE = 'jellyfin/auto-hidden.json'
OVERRIDES = 'jellyfin/auto-hidden-overrides.json'


def state_ids(data,name):
    try:rows=json.loads((Path(data)/name).read_text())
    except (OSError,ValueError):return set()
    if not isinstance(rows,list):return set()
    return {value for value in rows if type(value) is int and value>0}


def write_ids(data,name,values):
    import os,tempfile
    path=Path(data)/name;path.parent.mkdir(parents=True,exist_ok=True)
    descriptor,pending=tempfile.mkstemp(prefix='.auto-hidden-',dir=path.parent)
    try:
        with os.fdopen(descriptor,'w') as output:json.dump(sorted(values),output)
        Path(pending).chmod(0o600);Path(pending).replace(path)
    finally:Path(pending).unlink(missing_ok=True)


def visibility_directory(data):
    import re
    try:
        view=json.loads((data/'viewer-session.json').read_text());lease=view.get('session_id','')
        if not view.get('running') or not re.fullmatch('[A-Za-z0-9_-]{1,80}',lease):return None
        directory=data/'linuxfs/sessions'/lease/'run/opente3-channel-visibility'
        return directory if directory.is_dir() else None
    except (OSError,ValueError,TypeError):return None


def live_visibility(directory,channel,hidden):
    """Use the acknowledged native Channel List bit before its SQL commit."""
    if directory is None:return hidden
    try:
        value=(directory/str(channel)).read_text().strip()
        return value=='0' if value in ('0','1') else hidden
    except (OSError,ValueError,TypeError):return hidden


def confirmed_available_numbers(data):
    """Release a manual-show latch only after positive fresh recovery evidence."""
    data=Path(data);mapping={}
    try:
        for line in (data/'jellyfin/jellyfin-channel-map.tsv').read_text().splitlines():
            fields=line.split()
            if len(fields)>=3:mapping[fields[2]]=int(fields[0])
    except (OSError,ValueError):return set()
    healthy=set();now=time.time()
    try:
        health=json.loads((data/'live-channel-health.json').read_text())
        healthy.update(identity for identity,status in health.items() if status.get('available') is True
                       and -60<=now-status.get('checked_at',0)<=1800)
    except (OSError,ValueError,TypeError):pass
    try:
        empty=json.loads((data/'live-guide-empty.json').read_text())
        if -60<=now-empty.get('checked_at',0)<6*3600:
            healthy.update(set(mapping)-set(empty.get('identities',[])))
    except (OSError,ValueError,TypeError):pass
    # A known stream failure still wins over a healthy programme listing.
    dimmed=unavailable_numbers(data,protect_all=False)
    healthy.difference_update(identity for identity in mapping if mapping[identity] in dimmed)
    return {mapping[identity] for identity in healthy if identity in mapping}


def live_plan(data, on,*,live=True):
    """Read current overrides; return only changes this feature owns."""
    data=Path(data);database=data/'linuxfs/runtime/db/UclDb.sqlite'
    ours=state_ids(data,STATE)
    overridden=state_ids(data,OVERRIDES)
    wanted=unavailable_numbers(data) if on else set()
    recovered=confirmed_available_numbers(data)
    with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)) as db:
        channels=list(db.execute('SELECT channelId,majorNumber,minorNumber FROM UclChannel'))
        rows={c:(v,m) for c,v,m in db.execute('SELECT channelId,channelBitValue,channelBitMask FROM UclChannelBodyAnnex WHERE bodyId=0')}
    plan=[];retained=set()
    overridden.intersection_update(channel for channel,major,_ in channels if major not in recovered)
    visibility=visibility_directory(data) if live else None
    for channel,major,minor in channels:
        value,mask=rows.get(channel,(0,0));hidden=bool(mask&RECEIVED) and not value&RECEIVED
        if live:hidden=live_visibility(visibility,channel,hidden)
        if channel in ours:
            if not hidden:
                overridden.add(channel)  # respect the viewer showing it again
            elif major not in wanted:plan.append((channel,major,max(0,minor or 0),True))
            else:retained.add(channel)
        elif major in wanted and not hidden and channel not in overridden:
            plan.append((channel,major,max(0,minor or 0),False))
    return plan,retained,overridden


def apply_live(data):
    """Change RECEIVED using the original firmware bus, never live SQL writes."""
    from linux_guest import execute
    from native_channel_sync import TCL
    import tempfile
    data=Path(data);on=enabled();plan,ours,overridden=live_plan(data,on)
    # Keep ownership of pending restores until the firmware acknowledges them.
    ours.update(channel for channel,_,_,receive in plan if receive)
    failures=False
    # Each operation catches failures inside tivosh, preventing a failed
    # lookup from triggering the firmware's fatal-error/reboot policy.
    lines=[TCL]
    for channel,major,minor,receive in plan:
        lines.append(f'if {{[catch {{receive_owned {major} {minor} {int(receive)}}}]}} {{puts "HIDE_FAIL {channel}"}} else {{puts "HIDE_OK {channel} {int(receive)}"}}')
    lines+=['flush stdout','exit 0']
    if plan:
        with tempfile.NamedTemporaryFile(mode='w',suffix='.tcl',dir=data,delete=False) as script:
            script.write('\n'.join(lines)+'\n');path=Path(script.name)
        try:output=execute(path,timeout=45)
        finally:path.unlink(missing_ok=True)
        acknowledged=set()
        for line in output.splitlines():
            parts=line.split()
            if len(parts)==3 and parts[0]=='HIDE_OK':
                channel,receive=int(parts[1]),int(parts[2])
                acknowledged.add(channel)
                if receive:ours.discard(channel)
                else:ours.add(channel)
        failures='HIDE_FAIL ' in output or len(acknowledged)!=len(plan)
    # Persist manual-show protection before dropping the corresponding owned
    # hide. A failed state write must not make the next pass re-hide it.
    write_ids(data,OVERRIDES,overridden);write_ids(data,STATE,ours)
    if failures:raise RuntimeError('A native channel override was rejected or not acknowledged')
    print(f'OPENTE3_HIDE_UNAVAILABLE_LIVE enabled={int(on)} changed={len(plan)} total={len(ours)}',flush=True)
    return on


def enabled():
    from debian_config import read_settings
    return read_settings().getboolean('channels', 'hide_unavailable', fallback=False)


def set_enabled(value):
    from debian_config import read_settings, save_settings
    config = read_settings()
    if not config.has_section('channels'):
        config.add_section('channels')
    config.set('channels', 'hide_unavailable', 'true' if value else 'false')
    save_settings(config)
    return enabled() == value


def unavailable_numbers(data,*,protect_all=True):
    """Channel numbers the guide greys out (same rule as linux_channel_health)."""
    mapping = {}
    try:
        for line in (data / 'jellyfin/jellyfin-channel-map.tsv').read_text().splitlines():
            fields = line.split()
            if len(fields) >= 3:
                mapping[fields[2]] = int(fields[0])
    except (OSError, ValueError):
        return set()
    try:
        health = json.loads((data / 'live-channel-health.json').read_text())
    except (OSError, ValueError):
        health = {}
    dimmed = {identity for identity, status in health.items() if status.get('available') is False}
    try:
        empty = json.loads((data / 'live-guide-empty.json').read_text())
        if time.time() - empty.get('checked_at', 0) < 6 * 3600:
            dimmed.update(empty.get('identities', []))
    except (OSError, ValueError):
        pass
    numbers = {mapping[i] for i in dimmed if i in mapping}
    # Every channel dimmed at once means Jellyfin (or its guide) was down, not
    # that each channel failed. Hiding them all left the TiVo with "No TV
    # Channels (W15)"; treat it as no information, so our hides are lifted.
    if protect_all and mapping and numbers >= set(mapping.values()):
        return set()
    return numbers


def apply(data):
    data = Path(data)
    database = data / 'linuxfs/runtime/db/UclDb.sqlite'
    if not database.is_file():
        return
    on = enabled()
    plan,ours,overridden=live_plan(data,on,live=False)
    hidden = shown = 0
    with closing(sqlite3.connect(database)) as db,db:
        rows = {channel: (value, mask) for channel, value, mask in db.execute(
            'SELECT channelId, channelBitValue, channelBitMask FROM UclChannelBodyAnnex WHERE bodyId=0')}
        for channel,major,minor,receive in plan:
            if receive:
                value, mask = rows[channel]
                if mask == RECEIVED:
                    db.execute('DELETE FROM UclChannelBodyAnnex WHERE channelId=? AND bodyId=0', (channel,))
                else:
                    db.execute('UPDATE UclChannelBodyAnnex SET channelBitMask=?, channelBitValue=? '
                               'WHERE channelId=? AND bodyId=0', (mask & ~RECEIVED, value & ~RECEIVED, channel))
                ours.discard(channel)
                shown += 1
            else:
                if channel in rows:
                    value, mask = rows[channel]
                    db.execute('UPDATE UclChannelBodyAnnex SET channelBitMask=?, channelBitValue=? '
                               'WHERE channelId=? AND bodyId=0', (mask | RECEIVED, value & ~RECEIVED, channel))
                else:
                    db.execute('INSERT INTO UclChannelBodyAnnex (channelId, bodyId, channelBitValue, channelBitMask) '
                               'VALUES (?, 0, 0, ?)', (channel, RECEIVED))
                ours.add(channel)
                hidden += 1
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('UCL integrity check failed')
    write_ids(data,OVERRIDES,overridden);write_ids(data,STATE,ours)
    print(f'OPENTE3_HIDE_UNAVAILABLE enabled={int(on)} hidden={hidden} shown={shown} total={len(ours)}', flush=True)
