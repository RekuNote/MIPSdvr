"""Keep the firmware's own guide database current while the UI runs.

The startup import (prepare_native_epg, 3 hours) was never repeated, so a few
hours after boot PgDb had no current showing for almost every station
(laptop, 2026-11-26: 1 of 269). The original mini guide, the Guide's
programme pane and the banner read PgDb, and showed "Title not available";
Guide pages the transport adapter missed fell back to "To be announced".

Every cycle, channels whose native listings end within LOOKAHEAD are
re-imported through the same original tivosh/PgDb path, in small batches so
the running UI keeps its share of the firmware's database.
"""
import json,os,shutil,signal,sqlite3,subprocess,sys,tempfile,threading,time,uuid
from datetime import datetime,timezone
from pathlib import Path

LOOKAHEAD=4*3600     # refresh when native listings end sooner than this (Up Next)
HOURS=8              # the importer's supported window, plus the preceding hour
BATCH=6              # channels per tivosh run
CYCLE=10*60
PAUSE=2              # seconds between batches
HORIZON=14*86400     # OnePass, WishList and Upcoming search two weeks ahead
CURRENT_BUDGET=90   # seconds per pass before yielding to playback
FUTURE_BUDGET=30    # seconds of future-listing import per cycle
RETRY_EXHAUSTED=3*3600


GUIDE_REFRESH_AGE=6*3600   # ask Jellyfin to fetch fresh listings no more often than this


REPAIR_AGE=3600      # retry a channel the firmware did not keep no more often than this
imported_rows={}     # channel number -> {import line: (begin,end)} in the native guide
repaired={}          # channel number -> when unchanged listings were last imported again
exhausted={}         # channel number -> native end time when Jellyfin had nothing further
stopping=threading.Event()

def request_stop(*unused):
    # subprocess.run must finish its current original Tcl transaction. Raising
    # or exiting here can orphan that writer while a replacement import starts.
    stopping.set()

class SessionChanged(Exception):pass

def session_executor(data,execute,lease):
    """Every batch stays with the same UI session, including long cycles."""
    def run(script,**kwargs):
        if stopping.is_set():raise SessionChanged()
        if kwargs.pop('session_id',lease)!=lease:raise SessionChanged()
        view=json.loads((data/'viewer-session.json').read_text())
        if not view.get('running') or view.get('session_id')!=lease:raise SessionChanged()
        return execute(script,session_id=lease,**kwargs)
    return run


def wait_for_startup(data,lease,stop,seconds=30*60):
    """A timeout defers refresh; it never authorizes a concurrent boot writer."""
    from dvr_lineup import startup_complete
    deadline=time.monotonic()+seconds
    while not stop.is_set():
        try:
            current=json.loads((data/'viewer-session.json').read_text())
            if not current.get('running') or current.get('session_id')!=lease:return False
        except (OSError,ValueError):return False
        if startup_complete(data,lease):return True
        remaining=deadline-time.monotonic()
        if remaining<=0:
            print('OPENTE3_NATIVE_EPG_STARTUP_WAIT_EXPIRED deferred=1',flush=True)
            return False
        if stop.wait(min(15,remaining)):return False
    return False


def snapshot(path):
    """Read-only copy of a live WAL database (the firmware keeps it open)."""
    folder=Path(tempfile.mkdtemp(prefix='opente3-epg-'))
    for suffix in ('','-wal','-shm'):
        source=Path(str(path)+suffix)
        if source.exists():shutil.copyfile(source,folder/(path.name+suffix))
    return folder,sqlite3.connect(folder/path.name)


def coverage(root):
    """Continuous native guide coverage from the current half-hour origin."""
    folder,npk=snapshot(root/'NpkDb.sqlite')
    try:stations={major:station for major,station in npk.execute(
        'SELECT majorNumber,stationId FROM MergedChannel WHERE minorNumber IN (-1,0) AND (channelBits&256)!=0')}
    finally:npk.close();shutil.rmtree(folder,ignore_errors=True)
    folder,pg=snapshot(root/'PgDb_1.sqlite')
    try:
        now=int(time.time());origin=now-now%1800
        ends={}
        # A later window cannot stand in for a missing current/Guide row.
        # Merge overlapping and adjacent showings, but stop at the first gap.
        # Orphan showings have no programme for the native banner to resolve.
        for station,start,end in pg.execute('SELECT s.stationId,s.startTime,s.endTime FROM showing s JOIN program p ON p.programId=s.programId WHERE s.endTime>? ORDER BY s.stationId,s.startTime,s.endTime',(origin,)):
            covered=ends.setdefault(station,origin)
            if start<=covered:ends[station]=max(covered,end)
        # Existing developer installs can have future rows from before Series
        # and ShowType were imported. Refresh those real provider windows too;
        # their old MAX(endTime) must not suppress the metadata upgrade.
        # Repair malformed legacy local movie years as well. SQL NULL means
        # absent; integer1 (or0) otherwise reaches the original year formatter.
        stale=pg.execute('SELECT s.stationId,MIN(s.startTime) FROM showing s JOIN program p ON p.programId=s.programId WHERE s.endTime>? AND (p.showType=0 OR (p.movieYear IS NOT NULL AND p.movieYear NOT BETWEEN 1000 AND 9999)) AND (p.tmsId>>48)=32766 AND p.serverId=p.programId GROUP BY s.stationId',(now,))
        for station,start in stale:ends[station]=min(ends.get(station,start),start)
    finally:pg.close();shutil.rmtree(folder,ignore_errors=True)
    return {major:ends.get(station,0) for major,station in stations.items()}


def listed_until(programmes,origin):
    """End of the provider's unbroken listings, measured like coverage()."""
    covered=origin
    for begin,end,_ in sorted(programmes):
        if begin<=covered:covered=max(covered,end)
    return covered


def unchanged(number,programmes,ends,now):
    """True when the native guide already holds exactly these listings.

    Every visible channel used to be imported again each cycle. That took
    longer than the cycle and kept one processor core busy for good.
    """
    known=imported_rows.get(number)
    if known is None or any(line not in known for _,_,line in programmes):return False
    window=getattr(programmes,'window',None)
    if window is not None:
        begin,end=window;current={line for _,_,line in programmes}
        if any(line not in current and left<end and right>begin
               for line,(left,right) in known.items()):return False
    if ends.get(number,0)>=listed_until(programmes,int(now)-int(now)%1800):return True
    if now-repaired.get(number,0)<REPAIR_AGE:return True
    repaired[number]=now
    return False


def remember(records,now):
    for number,programmes in records.items():
        window=getattr(programmes,'window',None)
        kept={line:(begin,end) for line,(begin,end) in imported_rows.get(number,{}).items()
              if end>now-7200 and (window is None or begin>=window[1] or end<=window[0])}
        kept.update((line,(begin,end)) for begin,end,line in programmes);imported_rows[number]=kept


def refresh_jellyfin_guide(source):
    """Jellyfin refreshes its guide once a day and free XMLTV sources only
    reach a day or so ahead, so listings run out before the next refresh.
    When most channels are running short, start Jellyfin's own Refresh Guide."""
    try:
        for task in source.client.get('ScheduledTasks'):
            if task.get('Key')!='RefreshGuide' or task.get('State')!='Idle':continue
            ended=(task.get('LastExecutionResult') or {}).get('EndTimeUtc') or '1970-01-01T00:00:00Z'
            ended=datetime.fromisoformat(ended[:19]).replace(tzinfo=timezone.utc).timestamp()
            if time.time()-ended>GUIDE_REFRESH_AGE:
                source.client.post('ScheduledTasks/Running/'+task['Id'])
                print('OPENTE3_JELLYFIN_GUIDE_REFRESH_REQUESTED',flush=True)
    except Exception as error:
        # The viewer's account may not start server tasks. This machine's own
        # channel service has a helper that may, without reloading anything.
        local=dict(getattr(source,'sources',())).get('jellyfin.local')
        if local is not None and local.client is source.client:
            try:
                from local_channels import refresh_guide
                if refresh_guide().get('requested'):print('OPENTE3_LOCAL_GUIDE_REFRESH_REQUESTED',flush=True)
                return
            except Exception as helper:error=helper
        print('OPENTE3_JELLYFIN_GUIDE_REFRESH_UNAVAILABLE '+type(error).__name__,flush=True)


def run_batch(execute,script):
    """One tivosh import; a failed batch is logged and skipped, not fatal."""
    try:output=execute(script,timeout=120)
    except (RuntimeError,OSError,subprocess.SubprocessError) as error:output=str(error)
    if 'OPENTE3_NATIVE_EPG_COMPLETE' in output:return True
    lines=[l for l in output.splitlines() if l and not l.startswith(('<1','OPENTE3_','OPENTIVO_','WARNING','Gen07'))]
    print('OPENTE3_NATIVE_EPG_BATCH_FAILED '+(lines[0][:160] if lines else 'no-output'),flush=True)
    return False


def rest_after_batch(started):
    """Let playback catch up after a sustained firmware import."""
    elapsed = time.monotonic() - started
    stopping.wait(max(PAUSE, min(20, elapsed / 2)))


def current_refresh_numbers(entries,ends,visible,now):
    """Initialize missing native guide data before refreshing covered rows.

    Coverage alone cannot detect changed start times/titles in the provider.
    Those start times are the original banner's exact showing lookup keys.
    But a new/unset station has no usable banner keys at all: zero coverage
    comes first, then expired/current gaps, then ordinary visible refreshes.
    """
    due=now+LOOKAHEAD
    numbers={entry['number'][0] for entry in entries if entry['number'][1]==0}
    wanted={number for number in numbers if number in visible or ends.get(number,0)<due}
    def priority(number):
        end=ends.get(number,0)
        return (0 if end==0 else 1 if end<=now else 2,number not in visible,number)
    return sorted(wanted,key=priority)


def cycle(source,data,execute,prepare,allocate_numbers):
    items=[]
    for at in range(0,10000,200):
        page=source.channels(at,200);items.extend(page['Items'])
        if at+len(page['Items'])>=page['TotalRecordCount']:break
    else:raise ValueError('Channel inventory exceeds refresh bound')
    entries=allocate_numbers(items)
    class Frozen:
        # One inventory per cycle, so numbering can't move between batches.
        def __getattr__(self,name):return getattr(source,name)
        def channels(self,offset=0,limit=100):
            return {'Items':items[offset:offset+limit],'TotalRecordCount':len(items)}
    ends=coverage(data/'linuxfs/runtime/db')
    from live_selection import snapshot as channel_selection
    try:
        channels,hidden,unavailable=channel_selection(data)
        visible={major for major,minor,identity in channels if minor==0 and(major,minor)not in hidden}
    except (OSError,ValueError,sqlite3.Error,KeyError):
        visible=set()  # Existing missing-coverage repairs still run.
    pending=current_refresh_numbers(entries,ends,visible,time.time())
    imported=0;stations=0
    script=data/'jellyfin/native-epg-refresh.tcl'
    changed=[];now=time.time();provider={}
    for at in range(0,len(pending),60):
        if stopping.is_set():raise SessionChanged()
        report=prepare(Frozen(),script,hours=HOURS,channel_numbers=pending[at:at+60],
                       skip=lambda number,programmes:unchanged(number,programmes,ends,now))
        changed+=report['numbers'];provider.update(report.get('listed') or {})
    # Native rows include "no listings" placeholders. Judge how far the real
    # provider listings reach, or a placeholder would hide that they ran out.
    origin=int(now)-int(now)%1800
    def until(number):
        spans=provider.get(number)
        return ends.get(number,0) if spans is None else listed_until([(b,e,None) for b,e in spans],origin)
    gaps=sum(entry['number'][1]==0 and until(entry['number'][0])<now+LOOKAHEAD for entry in entries)
    if gaps*4>len(entries):refresh_jellyfin_guide(source)
    order={number:at for at,number in enumerate(pending)};changed.sort(key=order.get)
    current_deadline=time.monotonic()+CURRENT_BUDGET
    for at in range(0,len(changed),BATCH):
        if stopping.is_set():raise SessionChanged()
        if time.monotonic()>=current_deadline:
            return len(pending),stations,imported
        report=prepare(Frozen(),script,hours=HOURS,channel_numbers=changed[at:at+BATCH])
        if not report['channels']:continue  # no Jellyfin listings for these
        batch_started = time.monotonic()
        if not run_batch(execute,script):continue
        remember(report.get('records',{}),time.time())
        stations+=report['channels'];imported+=report['programmes']
        rest_after_batch(batch_started)
    # Then extend toward two weeks, one 8-hour window at a time, as far as
    # Jellyfin's listings reach. Channels with nothing further are skipped
    # until their source has had time to refresh.
    ends=coverage(data/'linuxfs/runtime/db');now=time.time();budget=time.monotonic()+FUTURE_BUDGET
    for number,(end,when) in list(exhausted.items()):
        if ends.get(number,0)!=end or now-when>RETRY_EXHAUSTED:del exhausted[number]
    future=sorted((ends[n],n) for n in {e['number'][0] for e in entries if e['number'][1]==0}
                  if now<=ends.get(n,0)<now+HORIZON and n not in exhausted)
    tried=[]
    for at in range(0,len(future),BATCH):
        if stopping.is_set():raise SessionChanged()
        if time.monotonic()>budget:break
        batch=future[at:at+BATCH]
        start=datetime.fromtimestamp(batch[0][0],timezone.utc)
        report=prepare(Frozen(),script,hours=HOURS,channel_numbers=[n for _,n in batch],start=start)
        found=set(report.get('numbers',()))
        for end,number in batch:
            if number not in found:exhausted[number]=(end,now)
        if not report['channels']:continue
        batch_started = time.monotonic()
        if not run_batch(execute,script):continue
        remember(report.get('records',{}),time.time())
        stations+=report['channels'];imported+=report['programmes'];tried+=batch
        rest_after_batch(batch_started)
    if tried:
        after=coverage(data/'linuxfs/runtime/db')
        for end,number in tried:
            if after.get(number,0)<=end:exhausted[number]=(end,now)
    return len(pending),stations,imported


def main():
    signal.signal(signal.SIGTERM,request_stop)
    signal.signal(signal.SIGINT,request_stop)
    if Path('/etc/opente3/host.json').is_file():
        from debian_config import read_settings,connection_environment
        os.environ.update(connection_environment(read_settings()))
        os.environ.setdefault('OPENTE3_TRANSLATION_DATA','/var/lib/opente3')
    from linux_jellyfin import environment
    os.environ.update(environment())
    from jellyfin_source import configured_source
    from jellyfin_guide import allocate_numbers
    from prepare_native_epg import prepare
    from linux_guest import execute,DATA
    lease=sys.argv[1] if len(sys.argv)>1 else None
    source=configured_source('api');last=None
    if stopping.wait(90):return  # let the UI settle
    # Both channel creation and EPG import must be finished, including when no
    # EPG file was prepared. Expiry is not permission to race original writers.
    if lease is None:lease=json.loads((DATA/'viewer-session.json').read_text())['session_id']
    if not wait_for_startup(DATA,lease,stopping):return
    if stopping.wait(30):return
    execute_in_session=session_executor(DATA,execute,lease)
    from dvr_lineup import ensure_merged,SessionChanged as LineupSessionChanged
    while not stopping.is_set():
        if lease:
            view=json.loads((DATA/'viewer-session.json').read_text())
            if not view.get('running') or view.get('session_id')!=lease:return
        try:
            # The firmware's boot merge empties MergedDigitalCableNetworkInfo;
            # without it NetworkApp tunes native DVR recordings to 0 Hz.
            ensure_merged(DATA,execute_in_session,lease,stop=stopping)
        except (SessionChanged,LineupSessionChanged):return
        except Exception as error:
            print(f'OPENTE3_DVR_LINEUP_ERROR {type(error).__name__}',flush=True)
        if lease:
            view=json.loads((DATA/'viewer-session.json').read_text())
            if not view.get('running') or view.get('session_id')!=lease:return
        started=time.monotonic()
        try:
            pending,stations,imported=cycle(source,DATA,execute_in_session,prepare,allocate_numbers)
            if pending or stations:print(f'OPENTE3_NATIVE_EPG_REFRESH pending={pending} stations={stations} '
                             f'programmes={imported} seconds={time.monotonic()-started:.1f}',flush=True)
            last=None
        except SessionChanged:return
        except Exception as error:
            category=type(error).__name__
            if category!=last:print(f'OPENTE3_NATIVE_EPG_REFRESH_WAIT {category}',flush=True)
            last=category
        stopping.wait(max(1,CYCLE-(time.monotonic()-started)))


if __name__=='__main__':main()
