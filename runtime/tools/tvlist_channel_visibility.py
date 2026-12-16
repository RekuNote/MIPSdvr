"""UUID-owned imported Channel List choices, applied by the original TVBus owner.

Import only stages fixed-path JSON. Live application reuses the existing
serialized, acknowledged SetBits path; SQLite is inspected read-only.
"""
import json,re
from pathlib import Path
import channel_numbers as numbers

PATH='jellyfin/tvlist-channel-visibility.json'


def validate(value):
    if not isinstance(value,dict) or len(value)>numbers.MAX_CHANNELS:raise ValueError('Invalid .TVLIST channel visibility.')
    result={}
    for key,hidden in value.items():
        identity=numbers.channel_id(key)
        if identity in result or type(hidden) is not bool:raise ValueError('Invalid .TVLIST channel visibility.')
        result[identity]=hidden
    return dict(sorted(result.items()))


def pending(data):
    return staged(data)['choices']


def validate_staged(value):
    if not isinstance(value,dict) or set(value)!={'version','after_session','choices'} or type(value['version']) is not int or value['version']!=1:
        raise ValueError('Invalid pending .TVLIST visibility choices.')
    lease=value['after_session']
    if not isinstance(lease,str) or lease and not re.fullmatch('[A-Za-z0-9_-]{1,80}',lease):raise ValueError('Invalid pending channel visibility lease.')
    return {'version':1,'after_session':lease,'choices':validate(value['choices'])}


def staged(data):
    from tvlist_channel_assets import _saved
    return validate_staged(_saved(data,PATH,{'version':1,'after_session':'','choices':{}}))


def stage(data,choices):
    from dvr_lineup import _view
    view=_view(Path(data));lease=view.get('session_id','') if view.get('running') else ''
    return validate_staged({'version':1,'after_session':lease,'choices':choices})


def _native_rows(data):
    """The native SQLite plugin owns its WAL; never open it with host SQLite."""
    from dvr_lineup import _view,startup_complete,_execute_live
    from linux_guest import execute
    view=_view(data);lease=view.get('session_id','')
    if not view.get('running'):return []
    if not isinstance(lease,str) or not re.fullmatch('[A-Za-z0-9_-]{1,80}',lease) or not startup_complete(data,lease):
        raise ValueError('Wait for the original Channel List to finish starting before transferring its choices.')
    script=r'''
sqlite3 tvlistVis /db/UclDb.sqlite -readonly 1 -create 0
tvlistVis eval {PRAGMA query_only=ON}
if {[tvlistVis onecolumn {PRAGMA query_only}]!=1} {error TVLIST_READ_ONLY}
tvlistVis timeout 100
set tvlistDeadline [expr {[clock seconds]+5}]
tvlistVis progress 500 {expr {[clock seconds]>=$::tvlistDeadline}}
set base 2
tvlistVis eval {PRAGMA table_info(UclChannel)} c {if {$c(name) eq {channelBits}} {set base {COALESCE(u.channelBits,2)}}}
set query "SELECT u.channelId AS c,u.majorNumber AS a,MAX(0,COALESCE(u.minorNumber,0)) AS b,(($base&~COALESCE(v.channelBitMask,0))|(COALESCE(v.channelBitValue,0)&COALESCE(v.channelBitMask,0))) AS bits FROM UclChannel u LEFT JOIN UclChannelBodyAnnex v ON u.channelId=v.channelId AND v.bodyId=0 LIMIT 10001"
set count 0
tvlistVis eval $query r {
 incr count
 if {$count>10000} {error TVLIST_CHANNEL_BOUND}
 puts "TVLIST_VIS $r(c) $r(a) $r(b) $r(bits)"
}
tvlistVis close
puts "TVLIST_VIS_DONE $count"
exit
'''
    output=_execute_live(data,lambda path,**options:execute(path,fast_path=False,**options),lease,script)
    if not isinstance(output,str) or len(output)>1024*1024:raise ValueError('Native Channel List response exceeds bound.')
    rows=[];done=[]
    for line in output.splitlines():
        if line.startswith('TVLIST_VIS '):
            values=line.split()[1:]
            # Native channel IDs are 64-bit: real Channel Lists include IDs
            # above 2**31 (about 4.8 billion), so only require a positive one.
            if len(values)!=4 or any(not re.fullmatch('[0-9]{1,19}',v) for v in values):raise ValueError('Invalid native Channel List response.')
            channel,major,minor,bits=map(int,values)
            if not 0<channel<2**63 or not 1<=major<=65535 or not 0<=minor<=32767 or bits>=2**32:raise ValueError('Invalid native Channel List response.')
            rows.append((channel,major,minor,bits))
        elif line.startswith('TVLIST_VIS_DONE '):done.append(line.split()[-1])
    if done!=[str(len(rows))] or len(rows)>numbers.MAX_CHANNELS:raise ValueError('Native Channel List query did not complete.')
    return rows


def current(data,entries=None):
    """Return UUID -> (native channel ID, hidden), including uncommitted UI bits."""
    from tvlist_channel_assets import _saved
    data=Path(data)
    if entries is None:entries=_saved(data,'jellyfin/import-channels.json',[],lineup=True)
    channels=numbers.Crosswalk(entries)
    if not channels.by_id:return {}
    from dvr_lineup import _view
    before=_view(data);rows=_native_rows(data)
    if before!=_view(data):raise ValueError('The native Channel List session changed during export.')
    pairs={};repeated=set()
    for channel,major,minor,bits in rows:
        pair=(major,max(0,minor or 0))
        if pair in pairs:repeated.add(pair)
        pairs[pair]=(channel,not bool(bits&2))
    directory=None
    try:
        path=data/'viewer-session.json'
        if path.stat().st_size>16384:raise ValueError('Oversized viewer state')
        view=json.loads(path.read_text());lease=view.get('session_id','')
        if view.get('running') is True and isinstance(lease,str) and re.fullmatch('[A-Za-z0-9_-]{1,80}',lease):
            run=data/'linuxfs/sessions'/lease/'run';directory=run/'opente3-channel-visibility'
    except FileNotFoundError:pass
    result={}
    for identity,row in channels.by_id.items():
        pair=row.native_number
        if pair not in pairs or pair in repeated:continue
        channel,hidden=pairs[pair]
        if directory is not None:
            marker=directory/str(channel)
            if marker.is_file() and not marker.is_symlink() and marker.stat().st_size<=8:
                choice=marker.read_text().strip()
                if choice in ('0','1'):hidden=choice=='0'
        result[identity]=(channel,hidden)
    return result


def export(data):
    return validate({**{identity:hidden for identity,(_,hidden) in current(data).items()},**pending(data)})


def apply_live(data):
    """Consume known choices once, after native startup; preserve manual ownership."""
    from tvlist_channel_assets import _saved,_wire,_write
    from dvr_lineup import _view
    from unavailable_hides import live_lock,settle_batch,run_batch,state_ids,write_ids,STATE,LIVE_BATCH
    record=staged(data)
    if not record['choices']:return False
    # Import's file transaction can still roll back before its restart. Never
    # change the old running firmware underneath that uncommitted transaction.
    if record['after_session'] and record['after_session']==_view(Path(data)).get('session_id'):return False
    with live_lock(data):
        settle_batch(data)
        record=staged(data);wanted=record['choices'];entries=_saved(data,'jellyfin/import-channels.json',[],lineup=True)
        crosswalk=numbers.Crosswalk(entries)
        if not set(wanted)&set(crosswalk.by_id):return False
        actual=current(data,entries)
        known=list(sorted(set(wanted)&set(actual)))[:LIVE_BATCH]
        plan=[]
        for identity in known:
            channel,hidden=actual[identity];major,minor=crosswalk.by_id[identity].native_number
            if hidden!=wanted[identity]:plan.append((channel,major,minor,not wanted[identity]))
        if plan:run_batch(Path(data),plan)
        # A transferred hide is a viewer choice, not an auto-hide lease.
        # Keep intent until this cleanup is durable, so interrupted batches
        # retry safely through the existing native acknowledgment journal.
        ours=state_ids(data,STATE);ours.difference_update(actual[identity][0] for identity in known if wanted[identity])
        if known:write_ids(data,STATE,ours)
        for identity in known:wanted.pop(identity)
        if known:_write(data,PATH,_wire({**record,'choices':wanted}) if wanted else None)
        return bool(known)
