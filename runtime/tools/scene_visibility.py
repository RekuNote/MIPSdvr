"""Synchronous native Guide boundary shared by host status presentation."""
import contextlib,json,os,tempfile,threading,time
from pathlib import Path

_lock=threading.RLock()
NAME='native-scene'

@contextlib.contextmanager
def _transaction(data):
    with _lock:
        folder=Path(data)/'system-info';folder.mkdir(parents=True,exist_ok=True)
        if os.name!='posix':
            yield;return
        import fcntl
        path=folder/'native-scene.lock'
        try:stream=path.open('x+b');stream.close()
        except FileExistsError:pass
        with path.open('rb') as stream:
            fcntl.flock(stream,fcntl.LOCK_EX)
            try:yield
            finally:fcntl.flock(stream,fcntl.LOCK_UN)

def _read(data):
    try:
        lines=(Path(data)/'system-info'/NAME).read_text().splitlines()
        active=lines[0]=='1' or (lines[0]=='2' and len(lines)>2 and float(lines[2])>time.time())
        return active,lines[1] if len(lines)>1 else ''
    except (OSError,ValueError,IndexError):return False,''

def _write(data,guide,session,pending=False):
    path=Path(data)/'system-info'/NAME;path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,prefix='.native-scene-',delete=False) as stream:
        temporary=Path(stream.name)
        stream.write(('2' if pending else '1' if guide else '0')+'\n'+str(session).replace('\n',' ')[:160]+'\n'+(str(time.time()+2) if pending else '0')+'\n')
    try:temporary.chmod(0o644);temporary.replace(path)
    finally:temporary.unlink(missing_ok=True)

def prepare(data,session):
    """Reset once for each new firmware session, not each guest process."""
    with _transaction(data):
        if _read(data)[1]!=str(session):_write(data,False,session)

def blocked(data):return _read(data)[0]

def battery_scene(data):
    """Read one scene snapshot: pending navigation blocks, only Guide allows."""
    try:
        lines=(Path(data)/'system-info'/NAME).read_text().splitlines()
        guide=lines[0]=='1'
        blocked=guide or (lines[0]=='2' and len(lines)>2 and float(lines[2])>time.time())
        return blocked,guide
    except (OSError,ValueError,IndexError):return False,False

def event(data,kind):
    if kind not in ('atlas-enter','guide-request','guide-enter','guide-exit'):return False
    with _transaction(data):
        if kind in ('guide-request','guide-exit'):
            from live_handoff import publish
            publish(data,kind)
        guide,session=_read(data)
        if not session:
            try:session=json.loads((Path(data)/'viewer-session.json').read_text())['session_id']
            except (OSError,ValueError,KeyError):session='unknown'
        if kind!='atlas-enter' and not (kind=='guide-request' and guide):
            _write(data,kind=='guide-enter',session,pending=kind=='guide-request')
        # Keep the bound marker inode. A fixed-size write also avoids the
        # transient empty file produced by opening it with truncate mode.
        marker=Path(data)/'system-info/central-visible'
        marker.parent.mkdir(parents=True,exist_ok=True)
        with marker.open('r+b' if marker.exists() else 'w+b') as stream:
            stream.seek(0);stream.write(b'0 0\n');stream.flush()
    return True
