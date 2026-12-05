"""Native DVR tuning rows, using the original SQLite library after startup.

Host SQLite is restricted to clean, stopped firmware under its runtime lock.
The boot watcher and EPG refresher use leased original tivosh transactions;
opening the live NpkDb with host SQLite can invalidate the firmware's WAL.
"""
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import threading
import time

QAM_256 = 16
TRANSPORT_STREAM_ID = 1  # The virtual LiveStream mux emits program1 / TSID1.
MAX_CHANNELS = 10000
SQL_TIMEOUT = 30
_startup_confirmed = {}

DELETE_CS = 'DELETE FROM CsDigitalCableNetworkInfo WHERE channelSourceId=$source AND channelId=$channel'
INSERT_CS = ('INSERT INTO CsDigitalCableNetworkInfo (channelSourceId,channelId,carrierFrequency,programNumber,'
             'eModulation,transportStreamId,fHasCaDescriptor,vctSourceId) VALUES ($source,$channel,$carrier,1,$modulation,1,0,0)')
DELETE_MERGED = 'DELETE FROM MergedDigitalCableNetworkInfo WHERE channelId=$merged'
INSERT_MERGED = ('INSERT INTO MergedDigitalCableNetworkInfo (channelId,carrierFrequency,programNumber,'
                 'eModulation,transportStreamId,fHasCaDescriptor,vctSourceId) VALUES ($merged,$carrier,1,$modulation,1,0,0)')
MATCH_CS = ('SELECT count(*) FROM CsDigitalCableNetworkInfo WHERE channelSourceId=$source AND channelId=$channel '
            'AND carrierFrequency=$carrier AND programNumber=1 AND eModulation=$modulation '
            'AND transportStreamId=1 AND fHasCaDescriptor=0 AND vctSourceId=0')
MATCH_MERGED = ('SELECT count(*) FROM MergedDigitalCableNetworkInfo WHERE channelId=$merged '
                'AND carrierFrequency=$carrier AND programNumber=1 AND eModulation=$modulation '
                'AND transportStreamId=1 AND fHasCaDescriptor=0 AND vctSourceId=0')


class OfflineUnavailable(RuntimeError):
    pass


class SessionChanged(RuntimeError):
    pass


def frequency(major):
    """Match NetworkApp's US STD cable plan; other channels stay above 1GHz."""
    plan = ((2, 4, 57), (5, 6, 79), (7, 13, 177), (14, 22, 123), (23, 94, 219), (95, 99, 93), (100, 158, 651))
    for first, last, centre in plan:
        if first <= major <= last:
            return (centre + 6 * (major - first)) * 1_000_000
    return 1_000_000_000 + major * 100_000


def previous_session(data):
    """Capture the prior lease before launching this run's firmware."""
    try:
        value = json.loads((data / 'viewer-session.json').read_text()).get('session_id')
        return value if isinstance(value, str) else ''
    except (OSError, ValueError, AttributeError):
        return ''


def _view(data):
    try:
        value = json.loads((data / 'viewer-session.json').read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _lease_current(data, lease, stop=None):
    view = _view(data)
    if (stop is not None and stop.is_set()) or not view.get('running') or view.get('session_id') != lease:
        raise SessionChanged('Native DVR lineup session ended')


def startup_complete(data, lease):
    """All original bootstrap writers must finish before an external SQL client.

    Myworld's startup marker precedes channel creation and the native EPG
    transaction. uilauncher starts only after both original Tcl phases exit.
    Cache success per immutable lease so growing logs need not be rescanned.
    """
    current=_view(data)
    if not current.get('running') or current.get('session_id')!=lease:return False
    key=(str(Path(data).resolve()),lease)
    if key in _startup_confirmed:return True
    session=Path(data)/'linuxfs/sessions'/lease
    try:
        if b'TOTAL for uilauncher' not in (session/'firmware.log').read_bytes():return False
        if ((session/'etc/opente3-native-epg-startup.tcl').is_file() and
            b'OPENTE3_NATIVE_EPG_COMPLETE ' not in (session/'process.log').read_bytes()):return False
    except OSError:return False
    if len(_startup_confirmed)>=64:_startup_confirmed.pop(next(iter(_startup_confirmed)))
    _startup_confirmed[key]=True
    return True


def _new_session(data, after_session, not_before):
    view = _view(data)
    lease = view.get('session_id')
    if not view.get('running') or not isinstance(lease, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', lease) or lease == after_session:
        return None
    namespace = data / 'linuxfs/sessions' / lease / 'namespace.json'
    try:
        if namespace.stat().st_mtime_ns < not_before:
            return None
        child = json.loads(namespace.read_text()).get('child_pid')
        if type(child) is not int or child <= 0:
            return None
        # Do not race the original channel creation/reconcile/EPG writers.
        if not startup_complete(data,lease):
            return None
    except (OSError, ValueError, AttributeError):
        return None
    return lease


def _mapping(data):
    result = {}
    try:
        lines = (data / 'jellyfin/jellyfin-channel-map.tsv').read_text().splitlines()
    except OSError:
        return result
    for line in lines:
        fields = line.split('\t')
        if len(fields) == 3 and fields[0].isdigit():
            major = int(fields[0])
            if major <= 9999:
                result[major] = fields[2]
    return result


def _write_mapping(data, tuning, check=None):
    # A transient empty catalogue must not erase the feeder's last valid map.
    if not tuning:
        return
    target = data / 'jellyfin/tuner-channels.json'
    if check is not None:
        check()
    with tempfile.NamedTemporaryFile(mode='w', dir=target.parent, prefix='tuner-channels-', suffix='.tmp', delete=False) as output:
        temporary = Path(output.name)
        json.dump(tuning, output)
    try:
        temporary.chmod(target.stat().st_mode & 0o777 if target.exists() else 0o644)
        if check is not None:
            check()
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _require_offline(data, offline_lock):
    """The same locked descriptor prevents a new host wrapper racing this open."""
    import fcntl
    if offline_lock is None:
        raise OfflineUnavailable('Native DVR offline preparation needs the runtime lock')
    try:
        held, expected = os.fstat(offline_lock.fileno()), (data / 'linux-runtime.lock').stat()
        if (held.st_dev, held.st_ino) != (expected.st_dev, expected.st_ino):
            raise OfflineUnavailable('Wrong native DVR runtime lock')
        fcntl.flock(offline_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, ValueError, AttributeError) as error:
        raise OfflineUnavailable('Native DVR runtime lock is unavailable') from error
    view_file = data / 'viewer-session.json'
    if view_file.exists():
        try:
            view = json.loads(view_file.read_text())
            if not isinstance(view, dict) or view.get('running'):
                raise OfflineUnavailable('Firmware is running')
        except (OSError, ValueError) as error:
            raise OfflineUnavailable('Firmware status is unavailable') from error
    for namespace in (data / 'linuxfs/sessions').glob('*/namespace.json'):
        try:
            child = json.loads(namespace.read_text()).get('child_pid')
            if type(child) is int and child > 0 and Path(f'/proc/{child}/root/.opente3/qemu-mips').is_file():
                raise OfflineUnavailable('A firmware namespace is still running')
        except (OSError, ValueError, AttributeError) as error:
            raise OfflineUnavailable('Firmware namespace status is unavailable') from error
    database = data / 'linuxfs/runtime/db/NpkDb.sqlite'
    for location in {database, database.resolve()}:
        for suffix in ('-wal', '-journal'):
            journal = Path(str(location) + suffix)
            if journal.exists() and journal.stat().st_size:
                raise OfflineUnavailable('Original firmware must recover its pending journal')


def apply(data, *, offline_lock=None):
    """Prepare clean offline rows only; never use this API from a live helper."""
    if not (data / 'native-tuners').is_file():
        return False
    mapping = _mapping(data)
    database = data / 'linuxfs/runtime/db/NpkDb.sqlite'
    if not mapping or not database.is_file():
        return False
    _require_offline(data, offline_lock)
    # Deliberately unavailable to the live watcher/refresher paths below.
    import sqlite3
    from contextlib import closing
    tuning = {}
    with closing(sqlite3.connect(database)) as db:
        rows = db.execute('SELECT channelSourceId,channelId,majorNumber FROM CsChannel WHERE minorNumber IN (-1,0)').fetchall()
        with db:
            for source, channel, major in rows:
                if major not in mapping:
                    continue
                values = dict(source=source, channel=channel, major=major, carrier=frequency(major), modulation=QAM_256)
                db.execute(DELETE_CS, values)
                db.execute(INSERT_CS, values)
                if 0 <= source <= 6:
                    for (merged,) in db.execute(f'SELECT channelId FROM MergedChannel WHERE cs{source}channelId=$channel', values).fetchall():
                        values['merged'] = merged
                        db.execute(DELETE_MERGED, values)
                        db.execute(INSERT_MERGED, values)
                tuning[str(frequency(major))] = mapping[major]
    _write_mapping(data, tuning)
    print(f'OPENTE3_DVR_LINEUP channels={len(tuning)}', flush=True)
    return bool(tuning)


NATIVE_HEADER = r'''
if {![file exists /db/NpkDb.sqlite]} {
 puts "OPENTE3_DVR_LINEUP_STATE channels=0 merged=0 mapped=0 missing_cs=0 missing_merged=0"
 exit
}
sqlite3 npk /db/NpkDb.sqlite -create 0
npk timeout 5000
if {[npk onecolumn {SELECT sqlite_version()}] ne "3.16.2"} {
 npk close
 error "Unexpected native SQLite version"
}
'''

def _native_state(majors):
    """Coverage of mapped source/merged identities, not unrelated stock rows."""
    assert 0 < len(majors) <= MAX_CHANNELS and all(type(major) is int and 0 <= major <= 9999 for major in majors)
    pairs = ' '.join(f'{major} {frequency(major)}' for major in majors)
    query = ('SELECT channelSourceId,channelId,majorNumber FROM CsChannel WHERE minorNumber IN (-1,0) '
             'AND majorNumber IN (' + ','.join(map(str, majors)) + ')')
    return NATIVE_HEADER + '\narray set frequencies {' + pairs + '}\n' + f'set modulation {QAM_256}\n' + r'''
npk eval {PRAGMA query_only=ON}
npk eval {BEGIN}
set channels [npk onecolumn {SELECT count(*) FROM MergedChannel}]
set mergedRows [npk onecolumn {SELECT count(*) FROM MergedDigitalCableNetworkInfo}]
set mapped 0
set missingCs 0
set missingMerged 0
''' + 'npk eval {' + query + r'''} row {
 set source $row(channelSourceId)
 set channel $row(channelId)
 set major $row(majorNumber)
 set carrier $frequencies($major)
 incr mapped
''' + ' if {![npk onecolumn {' + MATCH_CS + '}]} {incr missingCs}\n' + r'''
 if {$source>=0 && $source<=6} {
  set mergedSql [format {SELECT channelId FROM MergedChannel WHERE cs%dchannelId=$channel} $source]
  foreach merged [npk eval $mergedSql] {
''' + '   if {![npk onecolumn {' + MATCH_MERGED + '}]} {incr missingMerged}\n' + r'''
  }
 }
}
npk eval {COMMIT}
npk close
puts "OPENTE3_DVR_LINEUP_STATE channels=$channels merged=$mergedRows mapped=$mapped missing_cs=$missingCs missing_merged=$missingMerged"
'''


def _native_batch(majors):
    assert 0 < len(majors) <= MAX_CHANNELS and all(type(major) is int and 0 <= major <= 9999 for major in majors)
    pairs = ' '.join(f'{major} {frequency(major)}' for major in majors)
    query = ('SELECT channelSourceId,channelId,majorNumber FROM CsChannel WHERE minorNumber IN (-1,0) '
             'AND majorNumber IN (' + ','.join(map(str, majors)) + ')')
    return NATIVE_HEADER + '\narray set frequencies {' + pairs + '}\n' + f'set modulation {QAM_256}\n' + r'''
set applied {}
npk eval {BEGIN IMMEDIATE}
set failed [catch {
''' + ' npk eval {' + query + r'''} row {
  set source $row(channelSourceId)
  set channel $row(channelId)
  set major $row(majorNumber)
  set carrier $frequencies($major)
''' + '  npk eval {' + DELETE_CS + '}\n  npk eval {' + INSERT_CS + '}\n' + r'''
  if {$source>=0 && $source<=6} {
   set mergedSql [format {SELECT channelId FROM MergedChannel WHERE cs%dchannelId=$channel} $source]
   foreach merged [npk eval $mergedSql] {
''' + '    npk eval {' + DELETE_MERGED + '}\n    npk eval {' + INSERT_MERGED + '}\n' + r'''
   }
  }
  lappend applied $major
 }
} message]
if {$failed} {
 catch {npk eval {ROLLBACK}}
 npk close
 error "Native DVR lineup transaction failed"
}
npk eval {COMMIT}
npk close
puts "OPENTE3_DVR_LINEUP_APPLIED [join $applied ,]"
'''


def _execute_live(data, execute, lease, script, stop=None):
    _lease_current(data, lease, stop)
    with tempfile.NamedTemporaryFile(mode='w', dir=data / 'jellyfin', prefix='native-dvr-lineup-', suffix='.tcl', delete=False) as output:
        output.write(script)
        path = Path(output.name)
    try:
        result = execute(path, timeout=SQL_TIMEOUT, session_id=lease)
        _lease_current(data, lease, stop)
        return result
    finally:
        path.unlink(missing_ok=True)


def ensure_merged(data, execute, session_id, stop=None):
    """Read/refill a live catalogue only through the leased original SQLite."""
    if not (data / 'native-tuners').is_file():
        return False
    _lease_current(data, session_id, stop)
    mapping = _mapping(data)
    majors = sorted(mapping)
    if not majors:
        return False
    if not startup_complete(data,session_id):return False
    output = _execute_live(data, execute, session_id, _native_state(majors), stop)
    state = re.findall(r'^OPENTE3_DVR_LINEUP_STATE channels=(\d+) merged=(\d+) mapped=(\d+) missing_cs=(\d+) missing_merged=(\d+)\s*$', output, re.M)
    if len(state) != 1:
        raise RuntimeError('Native DVR lineup state was unavailable')
    channels, merged, mapped, missing_cs, missing_merged = map(int, state[0])
    if not channels or not mapped or not (missing_cs or missing_merged):
        return False
    applied = set()
    if majors:
        # Preserve the old all-or-none refill. Multiple committed chunks could
        # leave a nonempty partial table that the next state read would skip.
        # The original Tcl operation itself has a thirty-second bound.
        output = _execute_live(data, execute, session_id, _native_batch(majors), stop)
        rows = re.findall(r'^OPENTE3_DVR_LINEUP_APPLIED ([0-9,]*)\s*$', output, re.M)
        if len(rows) != 1:
            raise RuntimeError('Native DVR lineup transaction did not complete')
        completed = {int(value) for value in rows[0].split(',') if value}
        if not completed.issubset(majors):
            raise RuntimeError('Native DVR lineup returned unexpected channel numbers')
        applied.update(completed)
    tuning = {str(frequency(major)): mapping[major] for major in applied}
    _write_mapping(data, tuning, lambda: _lease_current(data, session_id, stop))
    if tuning:
        print(f'OPENTE3_DVR_LINEUP channels={len(tuning)} native_sqlite=1', flush=True)
    return bool(tuning)


def watch(data, seconds=900, after_session='', not_before=0, stop=None, execute=None):
    """Wait for this run's new namespace, then hold one bounded session lease."""
    if not (data / 'native-tuners').is_file():
        return
    stop = stop if stop is not None else threading.Event()
    deadline, lease, refilled = time.monotonic() + seconds, None, None
    if execute is None:
        from linux_guest import execute
    while not stop.is_set() and time.monotonic() < deadline:
        if lease is None:
            lease = _new_session(data, after_session, not_before)
        if lease is not None:
            try:
                if ensure_merged(data, execute, lease, stop):
                    refilled = time.monotonic()
                elif refilled is not None and time.monotonic() - refilled > 60:
                    return
            except SessionChanged:
                return
            except (OSError, RuntimeError, subprocess.SubprocessError):
                # Boot may not have created/merged the catalogue yet. Never
                # fall back to host SQLite or emit arbitrary Tcl log payloads.
                pass
        stop.wait(1)


if __name__ == '__main__':
    import argparse
    from setup_linux_translation import data_root
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--after-session', required=True)
    parser.add_argument('--not-before', required=True, type=int)
    args = parser.parse_args()
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *unused: stopping.set())
    signal.signal(signal.SIGINT, lambda *unused: stopping.set())
    watch(Path(data_root()), after_session=args.after_session, not_before=args.not_before, stop=stopping)
