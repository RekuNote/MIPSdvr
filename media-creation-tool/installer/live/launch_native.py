"""Boot the USB into original SD firmware using private, volatile RAM data."""
import argparse
import configparser
import gzip
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import time

ROOT = Path('/run/opentivo-live')


def origin_identity(media):
    match=re.search(r'(?:^|\s)opentivo.media_uuid=([0-9A-Fa-f]{4}-[0-9A-Fa-f]{4})(?:\s|$)',Path('/proc/cmdline').read_text())
    if not match:raise RuntimeError('Installer boot entry has no filesystem identity')
    uuid=match[1].upper();device=Path('/dev/disk/by-uuid')/uuid
    if not device.exists():raise RuntimeError('Installer USB is no longer connected')
    source=json.loads(subprocess.check_output(['findmnt','-J','-T',str(media)],text=True))['filesystems'][0]['source']
    if Path(source).resolve()!=device.resolve():raise RuntimeError('Installer files are on an unexpected filesystem')
    tree=json.loads(subprocess.check_output(['lsblk','-J','-s','-p','-o','PATH,TYPE',str(device.resolve())],text=True))
    def walk(node):
        yield node
        for child in node.get('children') or []:yield from walk(child)
    parents=[n['path'] for root in tree['blockdevices'] for n in walk(root) if n['type']=='disk']
    if len(set(parents))!=1:raise RuntimeError('Cannot identify the installer USB disk')
    return dict(uuid=uuid,disk=parents[0],partition=str(device.resolve()))


def runs_from_usb():
    """True when live-memory kept the Linux base on the USB (under ~7 GB RAM)."""
    result=subprocess.run(['findmnt','-rn','-o','FSTYPE','/run/live/medium'],capture_output=True,text=True)
    return bool(result.stdout.strip()) and result.stdout.strip()!='tmpfs'


class Status:
    """Text shown by live_status.py until the native installer has a window."""
    def __init__(self,media,small):
        self.path=Path('/run/opentivo-live-status');self.process=None;self.last=None
        self.note='Keep the USB drive connected.' if small else 'This can take a few minutes.'
        if not os.environ.get('DISPLAY'):return
        self('Starting the MIPSdvr installer...')
        # The text window is a convenience: its failure must not stop the installer.
        try:self.process=subprocess.Popen([sys.executable,str(media/'live_status.py'),str(self.path)])
        except OSError:pass
    def __call__(self,text,done=None,total=None):
        if total:text+=f' {min(100,done*100//total)}%'
        if text==self.last:return
        self.last=text;temporary=self.path.with_suffix('.new')
        try:temporary.write_text(text+'\n'+self.note+'\n');temporary.replace(self.path)
        except OSError:pass
    def close(self):
        self.path.unlink(missing_ok=True)
        if self.process:
            try:self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait()


def compressed_swap():
    """Swap into compressed RAM on small computers. Never uses a physical disk."""
    if any('zram' in line for line in Path('/proc/swaps').read_text().splitlines()):return
    try:
        total=int(re.search(r'MemTotal:\s+(\d+)',Path('/proc/meminfo').read_text())[1])
        subprocess.run(['modprobe','zram'],check=True)
        device=subprocess.run(['zramctl','--find','--algorithm','zstd','--size',str(total)+'KiB'],
                              capture_output=True,text=True,check=True).stdout.strip()
        if not re.fullmatch(r'/dev/zram\d+',device):raise RuntimeError('No zram device')
        subprocess.run(['mkswap',device],check=True,stdout=subprocess.DEVNULL)
        subprocess.run(['swapon','-p','100',device],check=True)
    except (OSError,RuntimeError,subprocess.CalledProcessError) as error:
        print('Compressed swap is unavailable:',error,flush=True)


def release_media(origin):
    if 'toram=filesystem.squashfs' not in Path('/proc/cmdline').read_text().split():
        raise RuntimeError('The live Linux base must be loaded into RAM before USB removal')
    # No forced/lazy unmount: a live filesystem dependency must fail visibly,
    # rather than telling the user that an in-use USB is safe to unplug.
    result=subprocess.run(['findmnt','-J','-S',origin['partition']],capture_output=True,text=True)
    for mount in json.loads(result.stdout or '{"filesystems":[]}').get('filesystems',[]):
        subprocess.run(['umount',mount['target']],check=True)


def expand_verified(source, destination, expected, report=lambda done,total:None):
    """Sparse RAM file: zero ranges cost no resident memory, hashes include them."""
    destination.parent.mkdir(parents=True,exist_ok=True)
    digest=hashlib.sha256();size=0
    with gzip.open(source,'rb') as src,destination.open('xb') as dst:
        while block:=src.read(1<<20):
            digest.update(block);size+=len(block);report(size,expected['source_bytes'])
            if block.count(0)==len(block):dst.seek(len(block),1)
            else:dst.write(block)
        dst.truncate(size)
    if size!=expected['source_bytes'] or digest.hexdigest()!=expected['sha256']:
        raise RuntimeError('Live runtime checksum mismatch')


def extract_owned(archive, destination):
    with tarfile.open(archive) as tar:
        # Python's data filter rejects device nodes and links escaping this
        # task-owned RAM directory. No host path is an extraction destination.
        tar.extractall(destination,filter='data')


def compressed_vhd(media,app,expected,small=False,report=lambda done,total:None):
    """Keep the immutable disk compressed in RAM; index reads, never expand it.

    This leaves headroom alongside the Linux base's toram filesystem on an
    8 GiB device. The gzip bytes and index are in RAM before any USB removal.
    A small computer runs from the USB anyway, so there only the index is in RAM.
    """
    private=ROOT/'python'
    if not private.exists():shutil.copytree(media/'live-python',private)
    sys.path.insert(0,str(private))
    os.environ['PYTHONPATH']=str(private)+(os.pathsep+os.environ['PYTHONPATH'] if os.environ.get('PYTHONPATH') else '')
    from indexed_gzip import IndexedGzipFile
    target=ROOT/'premiere.vhd.gz';index=Path(str(target)+'.gzidx')
    if not index.exists():
        target.unlink(missing_ok=True)
        if small:target.symlink_to(media/expected['file'])
        else:shutil.copyfile(media/expected['file'],target);target.chmod(0o444)
        digest=hashlib.sha256();size=0
        with IndexedGzipFile(str(target),spacing=1<<20) as src:
            while block:=src.read(1<<20):digest.update(block);size+=len(block);report(size,expected['source_bytes'])
            if size!=expected['source_bytes'] or digest.hexdigest()!=expected['sha256']:
                raise RuntimeError('Premiere image checksum mismatch')
            src.export_index(str(index))
        index.chmod(0o444)
    link=app/'downloads/TCD746320-20.7.4d.RC15.vhd';link.parent.mkdir(parents=True,exist_ok=True)
    if not link.exists():link.symlink_to(target)
    return link


def prepare(media,user='tivo',small=False,status=lambda text,done=None,total=None:None):
    if os.geteuid()!=0:raise RuntimeError('Native live bootstrap requires root')
    if ROOT.is_symlink():raise RuntimeError('Invalid live runtime directory')
    ROOT.mkdir(mode=0o755,exist_ok=True)
    if not ROOT.is_mount():
        subprocess.run(['mount','-t','tmpfs','-o','size=70%,mode=755','opentivo-live',str(ROOT)],check=True)
    filesystem=json.loads(subprocess.check_output(['findmnt','-J','-T',str(ROOT)],text=True))['filesystems'][0]
    if filesystem['fstype']!='tmpfs':raise RuntimeError('Live runtime must reside only in RAM')
    app=ROOT/'project';data=ROOT/'data';data.mkdir(exist_ok=True)
    manifest=json.loads((media/'data-manifest.json').read_text())
    manifest['runtime.ext4']=json.loads((media/'live-runtime-manifest.json').read_text())
    if not app.exists():status('Unpacking the MIPSdvr software...');extract_owned(media/'application.tar.gz',ROOT)
    target=data/'runtime.ext4'
    if not target.exists():expand_verified(media/manifest['runtime.ext4']['file'],target,manifest['runtime.ext4'],
        lambda done,total:status('Preparing the installer... step 1 of 2,',done,total))
    vhd=compressed_vhd(media,app,manifest['premiere.vhd'],small,
        lambda done,total:status('Checking your TiVo image... step 2 of 2,',done,total))
    status('Starting the TiVo installer...')
    for name in ('adapters','toolchain','storage'):
        if not (data/name).exists():shutil.copytree(media/name,data/name)
    shutil.copyfile(media/'firmware-manifest.json',data/'firmware-manifest.json')
    for path in (data/'toolchain').rglob('*'):
        if path.is_file() and path.suffix not in ('.json','.py','.txt'):path.chmod(0o755)
    if not small:vhd.chmod(0o444)  # the USB itself is mounted read-only
    extracted=app/'research/extracted';extracted.mkdir(parents=True,exist_ok=True)
    root=extracted/'root'
    if not root.exists() and not root.is_symlink():root.symlink_to(data/'linuxfs/firmware',target_is_directory=True)
    account=pwd.getpwnam(user)
    for folder,dirs,files in os.walk(data):
        os.chown(folder,account.pw_uid,account.pw_gid)
        for name in files:os.chown(Path(folder)/name,account.pw_uid,account.pw_gid)
    config=ROOT/'settings.ini'
    if not config.exists():
        c=configparser.ConfigParser(interpolation=None)
        c['startup']={'autoboot':'true','fullscreen':'true'};c['jellyfin']={};c['audio']={'enabled':'false'}
        with config.open('w') as out:c.write(out)
        config.chmod(0o600);os.chown(config,account.pw_uid,account.pw_gid)
    # The VHD and its COW transport identity are private copies. The original
    # source image and every physical disk remain untouched during live boot.
    sys.path.insert(0,str(app/'tools'))
    from inspect_vhd import VHD
    import sqlite3
    overlay=data/'storage/premiere-overlay.sqlite3'
    if not (data/'live-prepared').exists():
        source=VHD(vhd)
        with sqlite3.connect(overlay) as db:
            db.execute("UPDATE metadata SET value=? WHERE name='source'",(json.dumps(dict(source=str(vhd.resolve()),size=source.size,file_size=vhd.stat().st_size)),))
        source.f.close();(data/'live-prepared').touch()
    return app,data,config


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--media',type=Path,default=Path(__file__).resolve().parent)
    cli.add_argument('--user',default='tivo');cli.add_argument('--prepare-only',action='store_true')
    cli.add_argument('--preview',action='store_true',help='Fixture drives; installation disabled')
    args=cli.parse_args();media=args.media.resolve()
    origin=None if args.preview else origin_identity(media)
    small=not args.preview and runs_from_usb();status=Status(media,small)
    if small:compressed_swap()
    try:app,data,config=prepare(media,args.user,small,status)
    except BaseException:status.close();raise
    if args.prepare_only:
        status.close()
        print(json.dumps(dict(application=str(app),data=str(data),config=str(config))));return
    # No installed/provider configuration is inherited by the live runtime.
    environment={k:v for k,v in os.environ.items() if not k.startswith('OPENTE3_JELLYFIN_')}
    environment.update(OPENTE3_TRANSLATION_DATA=str(data),OPENTE3_RUNTIME_USER=args.user,
                       OPENTE3_CONFIG=str(config),OPENTE3_FIRST_RUN_NATIVE='1',OPENTIVO_LIVE_INSTALLER='1',
                       OPENTE3_RUNTIME_IMAGE_GIB='4')
    os.environ.update(environment)
    if origin:
        marker=ROOT/'origin.json';marker.write_text(json.dumps(origin));marker.chmod(0o644)
        os.environ['OPENTIVO_INSTALLER_ORIGIN']=str(marker)
        environment['OPENTIVO_INSTALLER_ORIGIN']=str(marker)
    from native_installer import Controller
    backend=None
    if args.preview:
        import types
        backend=types.SimpleNamespace(disks=lambda:[dict(path='/dev/preview',model='Preview SSD',size=64_000_000_000,serial='preview')],existing_install=lambda _:None)
    def finished(controller):
        if small:
            # The running system is on this USB; it can only be removed after
            # the restart has begun.
            controller.completion_page('Unplug the USB drive when the screen goes dark',ready=True);return
        release_media(origin)
        def watch():
            removed=False
            controller.completion_page('Unplug the USB drive, then plug it back in')
            while True:
                present=(Path('/dev/disk/by-uuid')/origin['uuid']).exists()
                if not present and not removed:
                    removed=True;controller.completion_page('USB removed. Plug it back in to continue')
                if removed and present:
                    controller.completion_page('USB reconnected. Ready to restart',ready=True);return
                time.sleep(.5)
        import threading
        threading.Thread(target=watch,daemon=True).start()
    controller=Controller(media,data,backend=backend,preview=args.preview,completion=finished if origin else None);servers=controller.serve()
    command=[sys.executable,str(app/'tools/run_linux_translation_host.py'),'--linux-adapter','--graphics','--storage','--ui-session',
             '--seconds','86400','--probe-library',str(data/'adapters/libopentivo-live-installer.so')]
    stop=data/'live-stop.flag';stop.unlink(missing_ok=True);command+=['--stop-file',str(stop)]
    log=(data/'live-runtime.log').open('ab')
    process=subprocess.Popen(command,env=environment,stdout=log,stderr=subprocess.STDOUT)
    def terminate(*_):stop.touch()
    signal.signal(signal.SIGTERM,terminate);signal.signal(signal.SIGINT,terminate)
    try:
        from firmware_sdl import Viewer
        def start(report):
            report('Starting original TiVo SD installer')
            while process.poll() is None and not stop.exists():
                try:
                    session=json.loads((data/'viewer-session.json').read_text())
                    if session.get('running') and (data/'first-run-rendered').exists():return session
                except (OSError,ValueError):pass
                time.sleep(.1)
            raise RuntimeError('Native installer runtime stopped; see its private log')
        status.close()
        Viewer(start,lambda session:None,fps=60,audio=False,video=False,fullscreen=True,kiosk=True,boot_image=media/'boot-splash.png').run()
    finally:
        status.close();stop.touch()
        try:process.wait(timeout=40)
        except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=10)
        for server in servers:server.shutdown();server.server_close()
        log.close()


if __name__=='__main__':main()
