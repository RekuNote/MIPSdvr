"""Prepare a file-backed Linux filesystem in MIPSdvr's own storage.

Only a newly created regular image file may be formatted. Never accepts a
block device, and never formats an existing file or a USB partition.
"""
import hashlib,json,os,shutil,stat,subprocess,sys
from pathlib import Path
from setup_linux_translation import ROOT,data_root
from linux_host import runtime_account

def sha(path):
    with path.open('rb') as source:return hashlib.file_digest(source,'sha256').hexdigest()

def ensure_capacity(image,target,gib):
    """Grow only this verified loop-backed regular file; never shrink it."""
    if image.is_symlink() or not stat.S_ISREG(image.lstat().st_mode):raise RuntimeError('Runtime capacity target is not a regular file')
    wanted=gib*1024**3;before=image.stat().st_size
    if before>=wanted:return False
    mount=json.loads(subprocess.check_output(['findmnt','-J','-T',str(target)],text=True))['filesystems'][0]
    loop=mount['source']
    if not loop.startswith('/dev/loop') or Path(mount['target']).resolve()!=target.resolve():
        raise RuntimeError('Private runtime mount identity differs')
    device=json.loads(subprocess.check_output(['losetup','--list','--json',loop],text=True))['loopdevices'][0]
    if Path(device['back-file']).resolve()!=image.resolve():raise RuntimeError('Loop device is not this runtime image')
    reserve=(64 if gib>12 else 8)*1024**3
    if shutil.disk_usage(image.parent).free-(wanted-before)<reserve:
        raise RuntimeError('Insufficient free space to grow MIPSdvr while preserving system headroom')
    with image.open('r+b') as file:file.truncate(wanted);file.flush();os.fsync(file.fileno())
    subprocess.run(['losetup','-c',loop],check=True)
    subprocess.run(['resize2fs',loop],check=True)
    print('Expanded only the private MIPSdvr image to',gib,'GiB; existing files preserved',flush=True)
    return True

def main():
    if sys.platform!='linux':raise SystemExit('Run inside Linux or WSL')
    if os.geteuid()!=0:raise SystemExit('Mounting this private image requires root; run this helper with sudo')
    data=data_root();data.mkdir(parents=True,exist_ok=True)
    image=data/'runtime.ext4';target=data/'linuxfs'
    host=Path('/etc/opente3/host.json')
    gib=int(json.loads(host.read_text()).get('runtime_image_gib',12)) if host.is_file() else 12
    gib=int(os.environ.get('OPENTE3_RUNTIME_IMAGE_GIB',gib))
    live=os.environ.get('OPENTIVO_LIVE_INSTALLER')=='1'
    if live:
        # The checksum-verified clean seed is sparse-expanded into RAM by the
        # USB launcher. Keep its existing size; no host disk or installed
        # runtime image is eligible for this exception.
        if not data.resolve().is_relative_to(Path('/run/opentivo-live')) or not image.is_file() or image.is_symlink() or image.stat().st_size!=4294967296:
            raise ValueError('Live installer requires its private 4 GiB RAM seed')
        gib=4
    elif not 12<=gib<=4096:raise ValueError('Invalid private filesystem capacity')
    if not image.exists():
        reserve=(64 if gib>12 else 8)*1024**3
        if shutil.disk_usage(data).free-gib*1024**3<reserve:raise RuntimeError('Not enough space to create the private image and preserve system headroom')
        with image.open('xb') as created:created.truncate(gib*1024**3)
        mode=image.lstat().st_mode
        if not stat.S_ISREG(mode) or image.is_symlink():raise RuntimeError('Image is not the newly created regular file')
        print('Formatting new regular image file:',image,flush=True)
        subprocess.run(['mkfs.ext4','-q','-L','OpenTE3Runtime','-E','lazy_itable_init=1,lazy_journal_init=1','-F',str(image)],check=True)
    else:
        if not image.is_file() or image.is_symlink():raise RuntimeError('Existing image is not a regular file')
        with image.open('rb') as source:source.seek(1080);magic=source.read(2)
        if magic!=b'\x53\xef':raise RuntimeError('Existing file is not an ext4 image; it was not formatted')
    target.mkdir(exist_ok=True)
    if not os.path.ismount(target):
        if any(target.iterdir()):raise RuntimeError('Mount directory is not empty')
        subprocess.run(['mount','-o','loop,nosuid,nodev',str(image),str(target)],check=True)
    if not live:ensure_capacity(image,target,gib)
    # A killed FUSE worker leaves only our private transport disconnected.
    # Recover that mount before directory checks; never operate on host disks.
    import errno
    transport=target/'disk-views'
    try:transport.stat()
    except FileNotFoundError:pass
    except OSError as error:
        if error.errno!=errno.ENOTCONN:raise
        subprocess.run(['umount',str(transport)],check=True)
    source=ROOT/'research/extracted/root';firmware=target/'firmware'
    if not firmware.exists():
        print('Copying original firmware resources into private Linux filesystem',flush=True)
        shutil.copytree(source,firmware,symlinks=True)
    copied=sha(firmware/'tvbin/tivoapp')
    # An installed bundle holds firmware inside the preserved ext4 image,
    # whose full hash was checked at install time; no NTFS copy is required.
    if (source/'tvbin/tivoapp').is_file():original=sha(source/'tvbin/tivoapp')
    else:
        manifest=json.loads((data/'firmware-manifest.json').read_text())
        original=manifest['tivoapp_sha256']
    if original!=copied:raise RuntimeError('Firmware copy checksum mismatch')
    sessions=target/'sessions';sessions.mkdir(exist_ok=True)
    # The selected Debian host's existing user owns only this task directory.
    account=runtime_account();uid,gid=account.pw_uid,account.pw_gid
    os.chown(sessions,uid,gid);sessions.chmod(0o755)
    runtime=target/'runtime';runtime.mkdir(exist_ok=True);os.chown(runtime,uid,gid)
    if not (runtime/'db').exists():
        candidates=[p for p in sessions.glob('*/db') if (p/'TrioDb.sqlite').is_file() and (p/'LdrDb.sqlite').is_file()]
        if candidates:
            previous=max(candidates,key=lambda p:p.parent.name)
            shutil.copytree(previous,runtime/'db',symlinks=True)
            print('Preserved firmware-created SQLite databases from:',previous,flush=True)
    if (runtime/'db').exists():
        os.chown(runtime/'db',uid,gid)
        for path in (runtime/'db').rglob('*'):os.chown(path,uid,gid,follow_symlinks=False)
    metadata={'image':str(image),'firmware':str(firmware),'source_sha256':original,
              'copy_sha256':copied,'source_unchanged':True,'inode':(firmware/'product/neutron').stat().st_ino}
    (data/'linux-filesystem.json').write_text(json.dumps(metadata,indent=2))
    print(json.dumps(metadata,indent=2))

if __name__=='__main__':main()
