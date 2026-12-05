"""Check the selected runtime process without blocking the viewer's UI thread."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys


def running(session):
    if session.get('linux_user'):
        try:
            current=json.loads(Path(session['session_file']).read_text())
            if current.get('session_id')==session.get('session_id'):return current.get('running')
        except (OSError,ValueError,KeyError):pass
        return None
    info=session.get('process_info')
    if not info: return None
    try:
        pid=int(json.loads(Path(info).read_text())['pid'])
        if pid<=1: return None
        if sys.platform=='win32':
            api=ctypes.WinDLL('kernel32',use_last_error=True)
            api.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
            api.OpenProcess.restype=wintypes.HANDLE
            api.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
            api.CloseHandle.argtypes=[wintypes.HANDLE]
            handle=api.OpenProcess(0x1000,False,pid)
            if not handle: return False if ctypes.get_last_error()==87 else None
            try:
                status=wintypes.DWORD()
                return status.value==259 if api.GetExitCodeProcess(handle,ctypes.byref(status)) else None
            finally: api.CloseHandle(handle)
        os.kill(pid,0)
        return True
    except ProcessLookupError: return False
    except (OSError,ValueError,KeyError): return None
