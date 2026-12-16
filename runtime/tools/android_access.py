"""Read-only app catalogue and narrow IPC for the appliance login account."""
import json,os,stat,tempfile
from pathlib import Path

def production(data):return Path(data).resolve()==Path('/var/lib/opente3')
def folder(data):return Path(data)/'android-presentation'

def prepare(data):
    if os.geteuid()!=0:raise RuntimeError('Android presentation preparation requires root')
    from android_runtime import identity
    user,_=identity();base=folder(data)
    for path in (base,base/'control',base/'icons'):
        if path.is_symlink():raise ValueError('Invalid Android presentation folder')
        path.mkdir(mode=0o755,parents=True,exist_ok=True)
        if path.stat().st_uid!=0:raise ValueError('Android presentation folder is not service owned')
        path.chmod(0o755)
    event=base/'control/native-transition'
    fd=os.open(event,os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o660)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):raise ValueError('Invalid Android transition marker')
        os.fchown(fd,0,user.pw_gid);os.fchmod(fd,0o660)
    finally:os.close(fd)
    return user,base

def publish(path,raw):
    if path.parent.is_symlink() or path.parent.stat().st_uid!=0:raise ValueError('Invalid Android publication folder')
    fd,name=tempfile.mkstemp(prefix='.publish-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as output:output.write(raw)
        os.chmod(name,0o644);os.replace(name,path)
    finally:Path(name).unlink(missing_ok=True)

def catalogue(data,value):
    if not production(data) or os.geteuid()!=0:return
    _,base=prepare(data)
    for package,row in value['apps'].items():
        if row.get('icon'):
            source=Path(data)/'android'/row['icon']
            if source.is_symlink() or source.stat().st_size>1024**2:raise ValueError('Invalid Android icon')
            publish(base/row['icon'],source.read_bytes())
    publish(base/'registry.json',json.dumps(value).encode())
