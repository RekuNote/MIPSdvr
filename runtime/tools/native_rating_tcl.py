"""Fixed root-only runner for one worker-generated Tcl file; no client intake."""
import hashlib,os,stat,sys
from pathlib import Path


def main():
    if sys.platform!='linux' or os.geteuid()!=0 or len(sys.argv)!=5:raise RuntimeError('Worker runner arguments')
    from native_rating_queue import session
    script=Path(sys.argv[1]);root=Path(sys.argv[2]).resolve();lease=session(sys.argv[3]);timeout=int(sys.argv[4])
    expected=Path('/run/opente3-native-ratings')/hashlib.sha256(str(root).encode()).hexdigest()/lease/'metadata'
    if script.parent!=expected or script.is_symlink() or not script.name.startswith('provision-') or script.suffix!='.tcl':
        raise RuntimeError('Worker-generated Tcl path')
    info=script.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode&0o077 or not 0<info.st_size<=131072 or timeout!=30:
        raise RuntimeError('Worker-generated Tcl ownership')
    from linux_guest import DATA,execute
    if DATA.resolve()!=root:raise RuntimeError('Native executor data root')
    sys.stdout.write(execute(script,timeout=timeout,session_id=lease))


if __name__=='__main__':main()
