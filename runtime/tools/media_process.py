"""Bind an FFmpeg transport to its owning gateway process on Linux."""
import os
from pathlib import Path
import sys


def owned_command(command):
    if sys.platform!='linux':return command
    return [sys.executable,str(Path(__file__).resolve()),str(os.getpid()),*command]


def main():
    import ctypes
    import signal
    parent=int(sys.argv[1]);command=sys.argv[2:]
    if not command or os.getppid()!=parent:return 71
    libc=ctypes.CDLL(None,use_errno=True)
    libc.prctl.argtypes=[ctypes.c_int,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_ulong]
    libc.prctl.restype=ctypes.c_int
    if libc.prctl(1,signal.SIGKILL,0,0,0) or os.getppid()!=parent:return 71
    # exec preserves PDEATHSIG; no fork-thread preexec callback is involved.
    os.execvp(command[0],command)


if __name__=='__main__':sys.exit(main())
