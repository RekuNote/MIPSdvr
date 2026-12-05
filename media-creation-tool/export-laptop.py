"""Read-only snapshot of the installed application, separate from its checkout."""
from pathlib import Path
import tarfile,hashlib,json,sqlite3,shutil,datetime,sys

APPLICATION_PATHS=('tools','native','packaging/debian','resources',
    'Start-OpenTE3-Linux.sh','research/brf/boot/bin/busybox')

def public_application_file(name):
    parts=Path(name).parts
    return '__pycache__' not in parts and not str(name).endswith(('.pyc','.log','.i64','.idb'))

def source_inventory(base):
    result={}
    for name in APPLICATION_PATHS:
        source=base/name
        paths=source.rglob('*') if source.is_dir() else (source,)
        for path in paths:
            relative=path.relative_to(base).as_posix()
            if path.is_file() and public_application_file(relative):result[relative]=digest(path)
    return result

root=Path('/opt/opente3/project'); data=Path('/var/lib/opente3')
out=Path.home()/'opentivo-media-export-20261125';out.mkdir(exist_ok=True)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
sources=source_inventory(root)
with tarfile.open(out/'application.tar.gz','w:gz',compresslevel=1) as t:
    def filt(i):
        if not public_application_file(i.name):return None
        return i
    for name in APPLICATION_PATHS:
        if (root/name).exists():t.add(root/name,arcname='project/'+name,filter=filt)
for name in ('adapters','toolchain','storage'):(out/name).mkdir(exist_ok=True)
for name in ('libopente3-linux-user.so','libopente3-linux-nexus.so','libopente3-linux-clock.so','pod-socket','tvbus-switcher'):
    shutil.copy2(data/'adapters'/name,out/'adapters'/name)
shutil.copytree(data/'toolchain',out/'toolchain',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
with sqlite3.connect((data/'storage/premiere-overlay.sqlite3').as_uri()+'?mode=ro',uri=True) as src:
    with sqlite3.connect(out/'storage/premiere-overlay.sqlite3') as dst:src.backup(dst)
after=source_inventory(root)
if sources!=after:raise RuntimeError('Application changed during snapshot; repeat after the concurrent edit completes.')
meta={'snapshot_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'source_host':'OpenTiVo','source_root':str(root),'source_hashes':sources,'vhd_sha256':digest(root/'downloads/TCD746320-20.7.4d.RC15.vhd'),'tivoapp_sha256':digest(data/'linuxfs/firmware/tvbin/tivoapp'),'runtime':'qemu-linux-user','native_dvr':'research only; Jellyfin DVR transport present','connection_credentials_included':False}
(out/'build.json').write_text(json.dumps(meta,indent=2))
with tarfile.open(out/'laptop-snapshot.tar.gz','w:gz',compresslevel=1) as t:
    for name in ('application.tar.gz','adapters','toolchain','storage','build.json'):t.add(out/name,arcname=name)
print(json.dumps({'snapshot':str(out/'laptop-snapshot.tar.gz'),'bytes':(out/'laptop-snapshot.tar.gz').stat().st_size,'source_files':len(sources)}))
