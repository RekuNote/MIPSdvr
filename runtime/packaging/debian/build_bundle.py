"""Assemble the private offline payload without including connection secrets."""
import gzip
import hashlib
import io
import json
import os
import shutil
import sqlite3
import stat
import tarfile
from pathlib import Path

BASE=Path('D:/OpenTE3-Translation')
ROOT=BASE/'project'
STAGE=BASE/'debian-deploy'


def copy_adapters(source,destination):
    destination.mkdir(parents=True,exist_ok=True)
    for name in ('libopente3-linux-user.so','libopente3-linux-nexus.so','libopente3-linux-clock.so','pod-socket','tvbus-switcher','opente3-bluray-reader'):
        target=destination/name
        shutil.copyfile(source/name,target)
        if name=='opente3-bluray-reader':target.chmod(0o755)


def cpio_file(name,content,mode=0o100644):
    name=name.encode()+b'\0'
    fields=[1,mode,0,0,1,0,len(content),0,0,0,0,len(name),0]
    record=b'070701'+b''.join(f'{v:08x}'.encode() for v in fields)+name
    record+=b'\0'*(-len(record)%4)
    record+=content
    return record+b'\0'*(-len(record)%4)


def build():
    STAGE.mkdir(exist_ok=True)
    with tarfile.open(STAGE/'application.tar.gz','w:gz',compresslevel=1) as archive:
        def include(info):
            if '__pycache__' in info.name or info.name.endswith(('.pyc','.log','.i64','.idb')):return None
            if info.isfile():
                info.mode=0o755 if info.name.endswith('.sh') or info.name.endswith('/busybox') else 0o644
            return info
        for name in ('tools','native','packaging/debian'):
            archive.add(ROOT/name,arcname='project/'+name,filter=include)
        netflix=ROOT/'resources/netflix-linux-main.zip'
        if netflix.is_file():archive.add(netflix,arcname='project/resources/netflix-linux-main.zip',filter=include)
        archive.add(ROOT/'Start-OpenTE3-Linux.sh',arcname='project/Start-OpenTE3-Linux.sh',filter=include)
        archive.add(ROOT/'research/brf/boot/bin/busybox',arcname='project/research/brf/boot/bin/busybox',filter=include)
    for name in ('install.sh','install-target.sh','install-dependencies.sh','preseed.cfg'):
        shutil.copyfile(ROOT/'packaging/debian'/name,STAGE/name)
    copy_adapters(BASE/'adapters',STAGE/'adapters')
    for name in ('x86_64','python'):
        shutil.copytree(BASE/'toolchain'/name,STAGE/'toolchain'/name,dirs_exist_ok=True)
    (STAGE/'storage').mkdir(exist_ok=True)
    with sqlite3.connect((BASE/'storage/premiere-overlay.sqlite3').as_uri()+'?mode=ro',uri=True) as source:
        with sqlite3.connect(STAGE/'storage/premiere-overlay.sqlite3') as output:source.backup(output)
    digest=hashlib.file_digest((ROOT/'research/extracted/root/tvbin/tivoapp').open('rb'),'sha256').hexdigest()
    (STAGE/'firmware-manifest.json').write_text(json.dumps({'tivoapp_sha256':digest},indent=2))
    shutil.copyfile(BASE/'remote-client-ed25519.pub',STAGE/'opente3-client.pub')
    preseed=(STAGE/'preseed.cfg').read_bytes()
    extra=cpio_file('preseed.cfg',preseed)+cpio_file('TRAILER!!!',b'',0)
    with (STAGE/'installer-initrd.gz').open('rb') as source,(STAGE/'initrd-opente3.gz').open('wb') as destination:
        shutil.copyfileobj(source,destination)
        destination.write(gzip.compress(extra,compresslevel=9,mtime=0))
    (STAGE/'boot-menu.cfg').write_text('''menuentry "Install Debian LXDE with MIPSdvr" --hotkey=o {
    linux /install/gtk/vmlinuz vga=788 --- quiet
    initrd /install/gtk/initrd-opente3.gz
}
''')
    (STAGE/'README.txt').write_text('''Choose "Install Debian LXDE with MIPSdvr" from the USB boot menu.
Complete Debian's normal disk, username and password questions. Choose the
laptop's intended installation disk; the USB storage disk is not preselected.
MIPSdvr and its original process translation runtime are deployed at the end.
Connect to a network during installation so Debian can install dependencies.
If a package download fails, the installed client retries after connecting.

On the desktop, open OpenTiVo Connection Settings and sign into Jellyfin.
The desktop OpenTE3 Settings.ini controls autoboot, fullscreen and audio.
Enable autoboot then reboot for automatic login and fullscreen OpenTiVo.
SSH uses your Debian username and password, or the project client key.
''')
    files=[STAGE/name for name in ('application.tar.gz','runtime.ext4.gz','premiere.vhd.gz','data-manifest.json',
        'firmware-manifest.json','opente3-client.pub','install.sh','install-target.sh','install-dependencies.sh','preseed.cfg','boot-menu.cfg','README.txt')]
    for name in ('adapters','toolchain','storage'):files.extend(p for p in (STAGE/name).rglob('*') if p.is_file())
    lines=[]
    for path in sorted(files):
        digest=hashlib.file_digest(path.open('rb'),'sha256').hexdigest()
        lines.append(digest+'  '+path.relative_to(STAGE).as_posix())
    (STAGE/'SHA256SUMS').write_text('\n'.join(lines)+'\n')
    (STAGE/'payload-files.json').write_text(json.dumps([str(p.relative_to(STAGE)) for p in files]+['SHA256SUMS'],indent=2))
    print(json.dumps({'payload_files':len(files)+1,'payload_bytes':sum(p.stat().st_size for p in files),
        'custom_initrd_bytes':(STAGE/'initrd-opente3.gz').stat().st_size,
        'application_bytes':(STAGE/'application.tar.gz').stat().st_size},indent=2))


if __name__=='__main__':build()
