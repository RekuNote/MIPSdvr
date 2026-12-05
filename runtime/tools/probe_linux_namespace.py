"""Test namespace-local binary dispatch without changing host registrations."""
import json,subprocess,sys
from pathlib import Path
from setup_linux_translation import data_root

def main():
    target=data_root()/'binfmt-probe';target.mkdir(exist_ok=True)
    if '--inside' in sys.argv:
        subprocess.run(['mount','--make-rprivate','/'],check=True)
        result=subprocess.run(['mount','-t','binfmt_misc','none',str(target)],capture_output=True,text=True)
        if result.returncode:
            print(json.dumps({'private_binfmt_mount':False,'reason':result.stderr.strip()}));return 1
        try:print(json.dumps({'private_binfmt_mount':True,'status':(target/'status').read_text().strip()}))
        finally:subprocess.run(['umount',str(target)],check=True)
        return 0
    before=sorted(p.name for p in Path('/proc/sys/fs/binfmt_misc').iterdir())
    result=subprocess.run(['unshare','--user','--map-root-user','--mount',sys.executable,__file__,'--inside'])
    after=sorted(p.name for p in Path('/proc/sys/fs/binfmt_misc').iterdir())
    if before!=after:raise RuntimeError('Host binary registrations changed unexpectedly')
    print('Host binary registrations unchanged')
    return result.returncode

if __name__=='__main__':raise SystemExit(main())
