"""Settings > Channels > "Hide Unavailable Channels" (pre-boot).

When [channels] hide_unavailable is on, channels that are greyed out
(unavailable stream, or no Jellyfin listings) are hidden with the firmware's
own Channel List bit (UclDb.UclChannelBodyAnnex RECEIVED, bit 2), exactly
like hiding one in Settings > Channels > Channel List.

MIPSdvr records the channels it hid itself in
<data>/jellyfin/auto-hidden.json and only ever un-hides those (when they work
again, or the option is turned off). A channel the viewer hid stays hidden.
While the option is on, a manual-show latch cannot exempt a channel with
confirmed unavailable stream or programme data from this policy.
"""
import json
from contextlib import closing, contextmanager
import sqlite3
import time
from pathlib import Path

RECEIVED = 2
STATE = 'jellyfin/auto-hidden.json'
OVERRIDES = 'jellyfin/auto-hidden-overrides.json'
PENDING = 'jellyfin/auto-hidden-pending.json'
LIVE_BATCH = 12


def state_ids(data,name):
    try:rows=json.loads((Path(data)/name).read_text())
    except (OSError,ValueError):return set()
    if not isinstance(rows,list):return set()
    return {value for value in rows if type(value) is int and value>0}


def write_ids(data,name,values):
    write_state(data,name,sorted(values))


def write_state(data,name,value):
    import os,tempfile
    path=Path(data)/name;path.parent.mkdir(parents=True,exist_ok=True)
    descriptor,pending=tempfile.mkstemp(prefix='.auto-hidden-',dir=path.parent)
    try:
        with os.fdopen(descriptor,'w') as output:
            json.dump(value,output);output.flush();os.fsync(output.fileno())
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
    from guide_availability import read as guide_availability
    empty=guide_availability(data,now)
    # A stream alone cannot recover a channel whose guide is still unknown,
    # and a listing alone cannot prove that its stream works.
    listed=set(empty.get('listed_identities',set(mapping)-set(empty['identities']))) if empty is not None else set()
    healthy.intersection_update(listed)
    # A known stream failure still wins over a healthy programme listing.
    dimmed=unavailable_numbers(data)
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
        fields={row[1] for row in db.execute('PRAGMA table_info(UclChannel)')}
        base='COALESCE(channelBits,2)' if 'channelBits' in fields else '2'
        channels=list(db.execute('SELECT channelId,majorNumber,minorNumber,'+base+' FROM UclChannel'))
        rows={c:(v,m) for c,v,m in db.execute('SELECT channelId,channelBitValue,channelBitMask FROM UclChannelBodyAnnex WHERE bodyId=0')}
    plan=[];retained=set()
    overridden.intersection_update(channel for channel,major,_,_ in channels
                                   if major not in recovered and major not in wanted)
    visibility=visibility_directory(data) if live else None
    for channel,major,minor,base_bits in channels:
        value,mask=rows.get(channel,(0,0));hidden=not (((base_bits&~mask)|(value&mask))&RECEIVED)
        if live:hidden=live_visibility(visibility,channel,hidden)
        if channel in ours:
            if not hidden:
                if major in wanted:plan.append((channel,major,max(0,minor or 0),False))
                else:overridden.add(channel)
            elif major not in wanted:plan.append((channel,major,max(0,minor or 0),True))
            else:retained.add(channel)
        elif major in wanted and not hidden:
            plan.append((channel,major,max(0,minor or 0),False))
    return plan,retained,overridden


@contextmanager
def live_lock(data):
    """Serialize policy workers, including a Settings-triggered reconciliation."""
    import fcntl
    path=Path(data)/'jellyfin/auto-hidden.lock';path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Native channel policy is already running') from None
        try:yield
        finally:fcntl.flock(lock,fcntl.LOCK_UN)


def runtime_session(data):
    import re
    view=json.loads((Path(data)/'viewer-session.json').read_text())
    lease=view.get('session_id','')
    if not re.fullmatch('[A-Za-z0-9_-]{1,80}',lease):raise ValueError('Invalid channel policy session')
    return lease,bool(view.get('running'))


def pending_batch(data):
    import re
    try:batch=json.loads((Path(data)/PENDING).read_text())
    except FileNotFoundError:return None
    # A damaged journal must not cause a second writer or claim arbitrary hides.
    if not isinstance(batch,dict) or not re.fullmatch('[A-Za-z0-9_-]{1,80}',batch.get('session','')):
        raise ValueError('Invalid pending channel policy session')
    if not re.fullmatch('opente3-auto-hide-[0-9a-f]{32}\\.log',batch.get('journal','')):
        raise ValueError('Invalid pending channel policy journal')
    plan=batch.get('plan')
    if not isinstance(plan,list) or not 1<=len(plan)<=LIVE_BATCH:raise ValueError('Invalid pending channel policy batch')
    channels=set()
    for row in plan:
        if (not isinstance(row,list) or len(row)!=4 or any(type(n) is not int for n in row)
            or row[0]<=0 or not 1<=row[1]<=65535 or not 0<=row[2]<=32767
            or row[3] not in (0,1) or row[0] in channels):raise ValueError('Invalid pending channel policy operation')
        channels.add(row[0])
    return batch


def batch_running(data,batch,start):
    """A client timeout kills nsenter, but can leave its original tivosh alive."""
    try:
        lease,running=runtime_session(data)
        if not running or lease!=batch['session']:return False
        if start is None:return None  # It may still be entering the namespace.
        namespace=Path(data)/'linuxfs/sessions'/lease/'namespace.json'
        init=int(json.loads(namespace.read_text())['child_pid'])
        root=Path('/proc')/str(init)/'root'
        if not (root/'.opente3/qemu-mips').is_file():return False
        # An outside host process has no /proc/self in a nested PID mount.
        # Check the namespace of guest PID 1 before trusting absent guest PIDs.
        import os
        if os.readlink(root/'proc/1/ns/pid')!=os.readlink(Path('/proc')/str(init)/'ns/pid'):return None
        pid,script=start
        try:command=(root/'proc'/str(pid)/'cmdline').read_bytes().split(b'\0')
        except FileNotFoundError:return False
        return script.encode() in command
    except (OSError,ValueError,KeyError,TypeError):return None


def settle_batch(data,*,require_success=True):
    """Replay only durable native acknowledgments, even after a worker exits."""
    data=Path(data);batch=pending_batch(data)
    if batch is None:return
    journal=data/'linuxfs/sessions'/batch['session']/'run'/batch['journal']
    try:lines=journal.read_text().splitlines()
    except FileNotFoundError:lines=[]
    wanted={row[0]:row[3] for row in batch['plan']};acknowledged=set();failed={};start=None;done=False
    for line in lines:
        parts=line.split()
        if len(parts)==3 and parts[0]=='HIDE_START' and parts[1].isdigit() and parts[2].startswith('/etc/opente3-live-probe-'):
            start=int(parts[1]),parts[2]
        elif len(parts)==3 and parts[0]=='HIDE_OK' and parts[1].isdigit() and parts[2] in ('0','1'):
            channel,receive=int(parts[1]),int(parts[2])
            if wanted.get(channel)==receive:acknowledged.add(channel)
        elif len(parts) in (2,3) and parts[0]=='HIDE_FAIL' and parts[1].isdigit():
            if int(parts[1]) in wanted:
                reason=parts[2] if len(parts)==3 else 'native_error'
                failed[int(parts[1])]=reason if reason in ('lookup','not_owned','identity','rejected','readback') else 'native_error'
        elif parts==['HIDE_DONE']:done=True
    ours=state_ids(data,STATE);overridden=state_ids(data,OVERRIDES)
    for channel in acknowledged:
        if wanted[channel]:ours.discard(channel)
        elif channel not in overridden:ours.add(channel)
    # Ordering preserves an existing manual-show latch even if the next write fails.
    write_ids(data,OVERRIDES,overridden);write_ids(data,STATE,ours)
    if not done and batch_running(data,batch,start) is not False:
        raise RuntimeError('A prior native channel batch is still running or awaiting acknowledgment')
    (data/PENDING).unlink()
    missing=set(wanted)-acknowledged
    if not failed and not missing:journal.unlink(missing_ok=True)
    if require_success and (failed or missing):
        failures=','.join(f'{channel}:{failed.get(channel,"unacknowledged")}' for channel in sorted(set(failed)|missing))
        raise RuntimeError(f'A native channel override was rejected or not acknowledged ({failures}); journal={batch["journal"]}')


def run_batch(data,plan):
    from linux_guest import execute
    from native_channel_sync import TCL
    import tempfile,uuid
    lease,running=runtime_session(data)
    if not running:raise RuntimeError('Native channel policy requires a running firmware session')
    journal='opente3-auto-hide-'+uuid.uuid4().hex+'.log'
    if not (Path(data)/'linuxfs/sessions'/lease/'run').is_dir():raise RuntimeError('Missing native channel policy namespace')
    batch=dict(session=lease,journal=journal,plan=[[c,m,n,int(receive)] for c,m,n,receive in plan])
    lines=[TCL,f'set hide_journal [open /run/{journal} w]',
           'proc hide_ack {line} {global hide_journal; puts $hide_journal $line; flush $hide_journal}',
           'hide_ack "HIDE_START [pid] [info script]"',
           'proc hide_check_identity {expected major minor} {',
           ' array set native [find_owned $major $minor]',
           ' hide_ack "HIDE_CHECK $expected $native(idChannel) $native(channelBits)"',
           ' if {$native(idChannel)!=$expected} {error "Native channel identity differs"}',
           '}',
           'proc hide_failure_code {message} {',
           ' switch -- $message {',
           '  "Expected one owned channel" {return lookup}',
           '  "Refusing to update a non-CREATE_REAL channel" {return not_owned}',
           '  "Native channel identity differs" {return identity}',
           '  "Native availability update failed" {return rejected}',
           '  "Native availability readback differs" {return readback}',
           '  default {return native_error}',
           ' }',
           '}']
    # Flush each native readback before proceeding. stdout belongs to nsenter,
    # whose timeout can close that pipe while the translated Tcl is still alive.
    for channel,major,minor,receive in plan:
        lines.append(f'if {{[catch {{hide_check_identity {channel} {major} {minor}; receive_owned {major} {minor} {int(receive)}; hide_check_identity {channel} {major} {minor}}} hide_error]}} {{hide_ack "HIDE_FAIL {channel} [hide_failure_code $hide_error]"}} else {{hide_ack "HIDE_OK {channel} {int(receive)}"}}')
    lines+=['hide_ack HIDE_DONE','close $hide_journal','exit 0']
    with tempfile.NamedTemporaryFile(mode='w',suffix='.tcl',dir=data,delete=False) as script:
        script.write('\n'.join(lines)+'\n');path=Path(script.name)
    try:
        # Save intent before launching, so a killed policy worker cannot forget
        # an in-flight writer. Intent alone never grants ownership.
        write_state(data,PENDING,batch)
        # Send lookups and SetBits through the same live TVBus service. The
        # probe's local fast path can read a stale SQL view before commit.
        try:execute(path,timeout=45,session_id=lease,fast_path=False)
        except Exception:
            settle_batch(data)  # Preserve every acknowledgment already flushed.
            raise
        settle_batch(data)
    finally:path.unlink(missing_ok=True)


def apply_live(data):
    """Bounded firmware batches with recoverable, acknowledged ownership."""
    data=Path(data)
    with live_lock(data):
        settle_batch(data)
        on=enabled();changed=0
        # Re-read policy and manual edits between batches rather than acting on
        # a several-minute-old large-lineup snapshot.
        for unused in range(64):
            plan,ours,overridden=live_plan(data,on)
            ours.update(channel for channel,_,_,receive in plan if receive)
            write_ids(data,OVERRIDES,overridden);write_ids(data,STATE,ours)
            if not plan:break
            batch=plan[:LIVE_BATCH];run_batch(data,batch);changed+=len(batch)
            on=enabled()
        print(f'OPENTE3_HIDE_UNAVAILABLE_LIVE enabled={int(on)} changed={changed} total={len(state_ids(data,STATE))}',flush=True)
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


def unavailable_numbers(data):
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
    from guide_availability import read as guide_availability
    empty=guide_availability(data)
    if empty is not None:dimmed.update(empty['identities'])
    numbers = {mapping[i] for i in dimmed if i in mapping}
    # Saved firmware lineups can retain channels absent from the current
    # complete Jellyfin map. They have neither a routable stream nor EPG;
    # the guide already marks these orphan rows unavailable. Include them
    # in the same Channel List policy instead of leaving permanent TBA rows.
    database=data/'linuxfs/runtime/db/UclDb.sqlite'
    if mapping and database.is_file():
        try:
            with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)) as db:
                mapped=set(mapping.values())
                numbers.update(number for (number,) in db.execute('SELECT DISTINCT majorNumber FROM UclChannel')
                               if type(number) is int and 1<=number<=65535 and number not in mapped)
        except (OSError,sqlite3.Error):pass
    # The enabled policy follows every explicit stream/guide failure, even
    # when that covers the whole lineup. Missing or incomplete guide evidence
    # is already excluded by guide_availability; it is not a channel failure.
    return numbers


def apply(data):
    data = Path(data)
    database = data / 'linuxfs/runtime/db/UclDb.sqlite'
    if not database.is_file():
        return
    settle_batch(data,require_success=False)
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
