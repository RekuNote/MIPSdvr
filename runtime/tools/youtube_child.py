"""Tie the private app's lifetime to the viewer without a fork-time callback."""
import ctypes,os,signal,sys
if __name__=='__main__':
    if len(sys.argv)<2:raise SystemExit(2)
    original_parent=os.getppid();libc=ctypes.CDLL(None,use_errno=True)
    if libc.prctl(1,signal.SIGTERM):raise OSError(ctypes.get_errno(),'Unable to bind application lifetime')
    if original_parent==1 or os.getppid()!=original_parent:raise SystemExit(1)
    os.execv(sys.argv[1],sys.argv[1:])
