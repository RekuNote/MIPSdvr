"""Renew bounded local Guide capabilities against real provider permissions.

One worker belongs to one running UI session. It changes no channels, native
databases, recordings or TiVo subscription state. The bus adapter reloads the
atomic session policy and enforces the same twenty-minute freshness bound.
"""
import json
import os
from pathlib import Path
import re
import signal
import tempfile
import threading
import time
from jellyfin_guide_policy import (MAX_POLICY_AGE, REFRESH_SECONDS, PermissionDenied,
                                  atomic_policy, prepare_policy)

stopping=threading.Event()

class SessionChanged(Exception):pass

def session(data):
    view=json.loads((data/'viewer-session.json').read_text())
    lease=view.get('session_id','')
    if not view.get('running') or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',lease):
        raise SessionChanged()
    return lease

def same_session(data,lease):
    if session(data)!=lease:raise SessionChanged()

def verified_source():
    from linux_jellyfin import environment
    from jellyfin_catalog import Jellyfin
    from types import SimpleNamespace
    try:connection=environment()
    except ValueError as error:
        if str(error)=='The configured Jellyfin user cannot access Live TV':
            raise PermissionDenied('No eligible provider permits Live TV') from None
        raise
    os.environ.update(connection)
    return SimpleNamespace(client=Jellyfin(connection['OPENTE3_JELLYFIN_URL'],
        connection['OPENTE3_JELLYFIN_TOKEN'],connection['OPENTE3_JELLYFIN_USER_ID']))

def locations(data,lease):
    folder=data/'linuxfs/sessions'/lease
    return (data/'jellyfin/local-guide-policy.bin',folder/'etc/opente3-local-guide-policy.bin',
            folder/'run/opente3-jellyfin-live-tv-authorized')

def revoke(data,lease):
    same_session(data,lease)
    for path in locations(data,lease):path.unlink(missing_ok=True)

def expire_stale(data,lease,now=None):
    now=time.time() if now is None else now
    same_session(data,lease)
    prepared,current,marker=locations(data,lease)
    try:age=now-current.stat().st_mtime
    except FileNotFoundError:age=MAX_POLICY_AGE+1
    if age<0 or age>=MAX_POLICY_AGE:
        revoke(data,lease);return True
    return False

def refresh(data,lease,source_factory=verified_source):
    same_session(data,lease)
    prepared,current,marker=locations(data,lease)
    fd,name=tempfile.mkstemp(prefix='.guide-checked-',dir=prepared.parent)
    os.close(fd);checked=Path(name)
    try:
        try:report=prepare_policy(source_factory(),checked)
        except PermissionDenied:
            revoke(data,lease)
            return {'state':'denied','available':False}
        except (OSError,ValueError):
            expired=expire_stale(data,lease)
            return {'state':'unavailable','available':not expired}
        body=checked.read_bytes()
        same_session(data,lease)
        atomic_policy(prepared,body)
        same_session(data,lease)
        atomic_policy(current,body)
        same_session(data,lease)
        marker.touch()
        return {'state':'verified','available':True,'expires_utc_day':report['expires_utc_day']}
    finally:checked.unlink(missing_ok=True)

def main():
    from setup_linux_translation import data_root
    data=data_root();lease=None
    for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,lambda *_:stopping.set())
    while not stopping.is_set():
        if lease is None:
            try:lease=session(data)
            except (OSError,ValueError,SessionChanged):
                stopping.wait(1);continue
        started=time.monotonic()
        try:result=refresh(data,lease)
        except SessionChanged:return
        except (OSError,ValueError) as error:
            print('OPENTE3_GUIDE_POLICY_REFRESH_ERROR '+type(error).__name__,flush=True)
        else:
            print('OPENTE3_GUIDE_POLICY_REFRESH '+json.dumps(result,sort_keys=True),flush=True)
        # Check session ownership frequently while keeping provider requests
        # exactly ten minutes apart, independent of a slow request's duration.
        deadline=started+REFRESH_SECONDS
        while not stopping.wait(min(1,max(0,deadline-time.monotonic()))):
            try:same_session(data,lease)
            except (OSError,ValueError,SessionChanged):return
            if time.monotonic()>=deadline:break

if __name__=='__main__':main()
