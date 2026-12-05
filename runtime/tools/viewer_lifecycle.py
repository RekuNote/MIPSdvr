"""Refresh only an obsolete supervised kiosk viewer after an OTA activation."""
import hashlib,json,os,pwd,select,signal,time
from pathlib import Path

APP=Path('/opt/opente3/project')
SUPERVISOR=Path('/usr/local/bin/opente3-kiosk-session')
VERSION=Path('/etc/opentivo/version.json')

def read(path):
    try:
        if path.stat().st_size>65536:return {}
        value=json.loads(path.read_text());return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}

def identity(pid,uid,app=APP,supervisor=SUPERVISOR,proc=Path('/proc')):
    """Exact user, script, kiosk argument and supervisor; never a general Python PID."""
    try:
        base=proc/str(pid)
        if base.stat().st_uid!=uid:return None
        argv=(base/'cmdline').read_bytes().rstrip(b'\0').split(b'\0')
        if len(argv)!=3 or argv[0]!=b'/usr/bin/python3' or argv[1]!=os.fsencode(app/'tools/view_debian_translation.py') or argv[2]!=b'--kiosk':return None
        tail=(base/'stat').read_text().rsplit(')',1)[1].split()
        parent=int(tail[1]);started=int(tail[19])
        parent_base=proc/str(parent)
        if parent_base.stat().st_uid!=uid:return None
        parent_argv=(parent_base/'cmdline').read_bytes().rstrip(b'\0').split(b'\0')
        if parent_argv!=[b'/bin/sh',os.fsencode(supervisor)]:return None
        return started,parent
    except (OSError,ValueError,IndexError):return None

def refresh_after_update(data,uid=None,app=APP,supervisor=SUPERVISOR,version=VERSION,grace=10):
    data=Path(data)
    if read(Path('/run/opentivo-update/state.json')).get('phase')!='restarting':return 'not-updating'
    if uid is None:
        from debian_config import host_settings
        uid=pwd.getpwnam(host_settings()['user']).pw_uid
    target=hashlib.sha256(version.read_bytes()).hexdigest()
    stats_path=data/'viewer-presentation-stats.json'
    deadline=time.monotonic()+grace
    while True:
        stats=read(stats_path)
        if stats.get('viewer_release_sha256')==target:return 'current-viewer'
        if time.monotonic()>=deadline:break
        time.sleep(.2)
    pid=stats.get('viewer_pid');observed=stats.get('observed_at')
    if type(pid) is not int or not isinstance(observed,(int,float)) or not 3<=time.monotonic()-observed<=86400:
        return 'no-stale-viewer'
    before=identity(pid,uid,app,supervisor)
    if before is None:return 'unrelated-viewer'
    # A pidfd pins this exact process across PID reuse; recheck after opening.
    try:
        descriptor=os.pidfd_open(pid)
        try:
            if identity(pid,uid,app,supervisor)!=before:return 'viewer-changed'
            if read(stats_path).get('viewer_release_sha256')==target:return 'current-viewer'
            signal.pidfd_send_signal(descriptor,signal.SIGTERM)
            if not select.select([descriptor],[],[],2)[0]:
                signal.pidfd_send_signal(descriptor,signal.SIGKILL)
                if not select.select([descriptor],[],[],2)[0]:return 'viewer-exit-deferred'
        finally:os.close(descriptor)
    except ProcessLookupError:return 'viewer-already-exited'
    return 'supervised-viewer-refreshed'
