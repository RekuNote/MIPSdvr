"""Bounded ffprobe admission/lifetime for the isolated Local Channels engine.

Arguments and standard streams pass through unchanged. No source addresses or
headers are logged. Locks and subprocesses belong only to this engine helper.
"""
import ctypes
import errno
import fcntl
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

REAL_PROBE='/usr/bin/ffprobe'
SLOTS=Path('/var/cache/opentivo-local-channels/probe-slots')
MAX_PROBES=4
SLOT_WAIT=2.0
PROBE_TIMEOUT=30.0
KILL_GRACE=2.0
_LIBC=ctypes.CDLL(None,use_errno=True)


def acquire(directory,limit,wait):
    directory=Path(directory)
    if directory.is_symlink():raise OSError('Probe slot directory is a symlink')
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    if directory.stat().st_uid!=os.geteuid():raise PermissionError('Unexpected probe slot owner')
    deadline=time.monotonic()+wait
    while True:
        for index in range(limit):
            descriptor=os.open(directory/f'slot-{index}.lock',os.O_RDWR|os.O_CREAT|os.O_CLOEXEC|os.O_NOFOLLOW,0o600)
            try:fcntl.flock(descriptor,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError as error:
                os.close(descriptor)
                if error.errno not in (errno.EACCES,errno.EAGAIN):raise
            else:return descriptor
        remaining=deadline-time.monotonic()
        if remaining<=0:return None
        time.sleep(min(.05,remaining))


def stop(process,grace):
    try:os.killpg(process.pid,signal.SIGTERM)
    except ProcessLookupError:pass
    try:process.wait(timeout=grace)
    except subprocess.TimeoutExpired:pass
    # Also retire any descendants left after the direct child exits.
    try:os.killpg(process.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    process.wait()


def run(arguments,*,executable=REAL_PROBE,slots=SLOTS,max_probes=MAX_PROBES,slot_wait=SLOT_WAIT,
        probe_timeout=PROBE_TIMEOUT,kill_grace=KILL_GRACE):
    descriptor=acquire(slots,max_probes,slot_wait)
    if descriptor is None:
        print('Local Channels media probe is busy.',file=sys.stderr);return 75
    process=None;cancelled=0;handlers={}
    def cancel(number,frame):
        nonlocal cancelled
        cancelled=number
    try:
        for number in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):
            handlers[number]=signal.signal(number,cancel)
        parent=os.getpid()
        def child_setup():
            # A server may SIGKILL its wrapper during cancellation. Linux must
            # then kill the owned real probe even if Python cannot run finally.
            if _LIBC.prctl(1,int(signal.SIGKILL),0,0,0)!=0 or os.getppid()!=parent:os._exit(125)
        if cancelled:return 128+cancelled
        process=subprocess.Popen([str(executable),*arguments],start_new_session=True,preexec_fn=child_setup)
        deadline=time.monotonic()+probe_timeout
        while not cancelled:
            remaining=deadline-time.monotonic()
            if remaining<=0:
                print('Local Channels media probe timed out.',file=sys.stderr)
                stop(process,kill_grace);return 124
            try:
                result=process.wait(timeout=min(.1,remaining))
                return result if result>=0 else 128-result
            except subprocess.TimeoutExpired:pass
        stop(process,kill_grace);return 128+cancelled
    finally:
        if process is not None and process.poll() is None:stop(process,kill_grace)
        for number,handler in handlers.items():signal.signal(number,handler)
        os.close(descriptor)


def main():
    try:return run(sys.argv[1:])
    except (OSError,ValueError,subprocess.SubprocessError):
        print('Local Channels media probe could not start.',file=sys.stderr);return 125


if __name__=='__main__':raise SystemExit(main())
