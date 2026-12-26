"""Install the selected Debian Live system. Called only after explicit disk confirmation."""
import collections,hashlib,json,math,os,re,shutil,subprocess,sys,threading,time
from pathlib import Path

# Progress reporting. The installer UI passes progress(message, percent) and
# log(line); every command's output is streamed to log as it runs.
_log=lambda line:None
_pct=lambda value:None
_task=lambda message:None
DEFAULT_INSTALL_PASSWORD='alpine'

def target_environment():
    """Configure the installed system without the live RAM session's flags."""
    # Keep the parent's live flags for disk exclusion and RAM-only safety.
    # C is available before the target's selected locale has been generated.
    env={key:value for key,value in os.environ.items()
         if not key.startswith(('OPENTE3_','OPENTIVO_'))}
    env.update(DEBIAN_FRONTEND='noninteractive',LANG='C',LANGUAGE='C',LC_ALL='C',PYTHONUTF8='1')
    return env


def _python_failure(line):
    # Retain the leaf error before long, nested CalledProcessError tracebacks
    # push the useful cause out of the ordinary command-output tail.
    match=re.match(r'^(?:[A-Za-z_]\w*\.)*([A-Za-z_]\w*(?:Error|Exception)):\s*(.+)',line.strip())
    return line.strip() if match and match[1]!='CalledProcessError' else None


def _apt_fraction(line):
    # apt-get status lines: download is the first half, dpkg the second.
    m=re.match(r'(dlstatus|pmstatus):[^:]*:([0-9.]+):(.*)',line)
    if not m:return None
    value=float(m[2])/100;return (value/2 if m[1]=='dlstatus' else .5+value/2),m[3]

def _unsquash_fraction(line):
    return (int(line)/100,None) if line.strip().isdigit() else None

def run(args,input=None,env=None,span=None,expect=60,parse=None,apt_status=False,task=None):
    """Run a command, streaming its output to the installer log.
    span=(start,end) is this command's share of overall percent. Without a
    parser, progress inside the span is estimated from the expected duration.
    apt_status=True gives apt-get a separate status pipe for progress. It must
    not be stdout: apt then breaks the output of package scripts, which makes
    update-initramfs fail with "echo: I/O error"."""
    args=list(args);status_r=status_w=None
    if task:_task(task)
    if apt_status:
        status_r,status_w=os.pipe();i=args.index('apt-get')+1
        args[i:i]=['-o',f'APT::Status-Fd={status_w}']
    _log('$ '+' '.join(str(a) for a in args))
    p=subprocess.Popen(args,stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,errors='replace',env=env,bufsize=1,pass_fds=(status_w,) if apt_status else ())
    if apt_status:os.close(status_w)
    if input is not None:p.stdin.write(input);p.stdin.close()
    tail=collections.deque(maxlen=12);done=threading.Event();seen=[0.0]
    reader=None;dpkg_errors=[];python_errors=[];prev=['']
    if apt_status:
        def read_status():
            with os.fdopen(status_r,'r',errors='replace') as fh:
                for line in fh:
                    got=parse(line.rstrip('\n')) if parse else None
                    if got is None:continue
                    f,desc=got
                    if span and f>=seen[0]:seen[0]=f;_pct(span[0]+(span[1]-span[0])*min(f,1))
                    if desc and desc!=getattr(run,'_last',None):run._last=desc;_log(desc);_task(desc)
        reader=threading.Thread(target=read_status,daemon=True);reader.start()
    if span and not parse:
        def tick():
            t0=time.monotonic()
            while not done.wait(1):
                f=.95*(1-math.exp(-(time.monotonic()-t0)/expect))
                _pct(span[0]+(span[1]-span[0])*f)
        threading.Thread(target=tick,daemon=True).start()
    try:
        for line in p.stdout:
            line=line.rstrip('\n')
            if not line.strip():continue
            got=parse(line) if parse and not apt_status else None
            if got is not None:
                f,desc=got
                if span and f>=seen[0]:seen[0]=f;_pct(span[0]+(span[1]-span[0])*min(f,1))
                if desc and desc!=getattr(run,'_last',None):run._last=desc;_log(desc);_task(desc)
                continue
            m=re.match(r'dpkg: error processing (?:package|archive) (\S+)',line)
            if m and len(dpkg_errors)<5:dpkg_errors.append((m[1],prev[0]))
            failure=_python_failure(line)
            if failure and failure not in python_errors and len(python_errors)<8:python_errors.append(failure)
            prev[0]=line;tail.append(line);_log(line)
        rc=p.wait()
        if reader:reader.join(10)
    finally:
        done.set();p.stdout.close()
    name=os.path.basename(str(args[2] if args[0]=='chroot' and len(args)>2 else args[0]))
    if rc and dpkg_errors:
        pkg,why=dpkg_errors[0]
        raise RuntimeError(f'{name} failed (exit {rc}): package {pkg} could not be set up'+(f': {why.strip()}' if why.strip() and not why.startswith("dpkg:") else ''))
    if rc:
        if python_errors:raise RuntimeError(f'{name} failed (exit {rc}): '+python_errors[0])
        useful=[l for l in tail if re.search(r'error|fail|cannot|can.t|unable|busy|denied|no such|invalid|not found|in use|no longer than|must|too ',l,re.I)]
        useful=useful or [l for l in tail if not re.match(r'^\S+ [0-9][0-9.]* \([0-9-]+\)$',l.strip())]
        raise RuntimeError(f'{name} failed (exit {rc}): '+(useful[-1] if useful else tail[-1] if tail else ''))
    if span:_pct(span[1])

def disks():
    data=json.loads(subprocess.check_output(['lsblk','-J','-b','-o','PATH,TYPE,SIZE,MODEL,SERIAL,RM,LABEL,MOUNTPOINTS']))
    origin=os.environ.get('OPENTIVO_INSTALLER_ORIGIN')
    excluded=set()
    if os.environ.get('OPENTIVO_LIVE_INSTALLER')=='1':
        # toram can unmount the USB, so mountpoint exclusion alone is unsafe.
        # Fail closed if its physical disk identity has not been established.
        if not origin:raise RuntimeError('Installer USB identity is unavailable')
        record=json.loads(Path(origin).read_text());excluded.add(record['disk'])
    def mounted(node):
        points=node.get('mountpoints') or []
        return (node['path'] in excluded or
                any(p and (p=='/' or '/live/' in p or p in ('/cdrom','/run/live/medium','/run/opentivo-media')) for p in points) or
                any(mounted(c) for c in node.get('children',[])))
    return [dict(path=x['path'],size=int(x['size']),model=(x.get('model') or 'Drive').strip(),serial=x.get('serial') or '') for x in data['blockdevices'] if x['type']=='disk' and not mounted(x) and int(x['size'])>=32*1024**3]

def _tree(node):
    yield node
    for child in node.get('children') or []:yield from _tree(child)

def unmount_disk(disk):
    """Stop the live system using anything on the target disk (no erasing)."""
    data=json.loads(subprocess.check_output(['lsblk','-J','-p','-o','PATH,TYPE,FSTYPE,MOUNTPOINTS',disk]))
    nodes=[n for top in data['blockdevices'] for n in _tree(top) if n['path']!=disk]
    for n in reversed(nodes):
        for point in n.get('mountpoints') or []:
            if not point:continue
            if point=='[SWAP]':run(['swapoff',n['path']])
            else:run(['umount',n['path']])
    for n in reversed(nodes):
        if n['type'] in ('lvm','crypt','dm'):run(['dmsetup','remove',n['path']])
        elif n['type'].startswith('raid'):run(['mdadm','--stop',n['path']])
    for line in Path('/proc/swaps').read_text().splitlines()[1:]:
        dev=line.split()[0]
        if dev.startswith(disk):run(['swapoff',dev])
    return nodes

def release_disk(disk):
    """Stop the live system using anything on the target disk. Debian Live
    turns on swap partitions it finds, and earlier mounts keep the kernel on
    the old partition table, which makes the new partitions unusable."""
    nodes=unmount_disk(disk)
    for n in reversed(nodes):
        if n['type']=='part':subprocess.run(['wipefs','--all','--quiet',n['path']],check=False)

def existing_install(disk):
    """An MIPSdvr install on disk, or None: {root, esp, hostname}.

    Recognised by this installer's own layout (ESP labelled OPENTIVOEFI, ext4
    root labelled MIPSdvr) plus MIPSdvr's files, read from a read-only mount.
    """
    try:data=json.loads(subprocess.check_output(['lsblk','-J','-p','-o','PATH,TYPE,FSTYPE,LABEL,MOUNTPOINTS',disk],stderr=subprocess.DEVNULL))
    except (OSError,subprocess.CalledProcessError,ValueError):return None
    parts=[n for top in data['blockdevices'] for n in _tree(top) if n.get('type')=='part']
    root=next((n['path'] for n in parts if n.get('label') in ('MIPSdvr','OpenTiVo') and n.get('fstype')=='ext4'),None)
    esp=next((n['path'] for n in parts if n.get('label')=='OPENTIVOEFI' and n.get('fstype')=='vfat'),None)
    if not root or not esp:return None
    probe=Path('/mnt/opentivo-probe');probe.mkdir(exist_ok=True)
    if subprocess.run(['mount','-o','ro,noload',root,str(probe)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode:
        return None
    try:
        if not ((probe/'opt/opente3/project/tools').is_dir() and (probe/'etc/opente3/host.json').is_file()
                and (probe/'var/lib/opente3/runtime.ext4').is_file()):return None
        try:hostname=(probe/'etc/hostname').read_text().strip()
        except OSError:hostname=''
        return dict(root=root,esp=esp,hostname=hostname)
    finally:subprocess.run(['umount',str(probe)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def _part_ready(path,start_sector):
    name=os.path.basename(path)
    try:return int(Path(f'/sys/class/block/{name}/start').read_text())==start_sector and int(Path(f'/sys/class/block/{name}/size').read_text())>0 and Path(path).exists()
    except (OSError,ValueError):return False

def partition_disk(disk):
    """Erase disk and create the EFI and MIPSdvr partitions. Returns (esp, root)."""
    release_disk(disk)
    run(['wipefs','--all',disk],span=(6,6.5),expect=3,task='Clear the old partition table')
    run(['parted','--script',disk,'mklabel','gpt','mkpart','ESP','fat32','1MiB','513MiB','set','1','esp','on','mkpart','MIPSdvr','ext4','513MiB','100%'],span=(6.5,7),expect=3,task='Create the installation partitions')
    suffix='p' if disk[-1].isdigit() else ''
    esp=disk+suffix+'1';root=disk+suffix+'2'
    sector=int(subprocess.check_output(['blockdev','--getss',disk]).strip())
    esp_start=1024*1024//sector;root_start=513*1024*1024//sector
    # Make the kernel load the new table and wait for both partition nodes.
    _task('Wait for the new partitions')
    for attempt in range(20):
        if attempt in (0,6,12):
            subprocess.run(['partprobe',disk],check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            subprocess.run(['blockdev','--rereadpt',disk],check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(['udevadm','settle','--timeout=10'],check=False)
        if _part_ready(esp,esp_start) and _part_ready(root,root_start):break
        time.sleep(.5)
    else:
        _log(subprocess.run(['lsblk','-o','NAME,SIZE,TYPE,MOUNTPOINTS',disk],capture_output=True,text=True).stdout)
        raise RuntimeError('The new partitions did not appear on '+disk+'. The drive is still in use; restart the device and run the installer again.')
    for p in (esp,root):subprocess.run(['wipefs','--all','--quiet',p],check=False)
    return esp,root

def _verify_payload(media,pct,end):
    entries=[]
    for line in (media/'SHA256SUMS').read_text().splitlines():
        expected,name=line.split('  ',1); p=(media/name).resolve()
        if not p.is_relative_to(media):raise ValueError('Invalid payload manifest path')
        entries.append((expected,name,p))
    total=sum(p.stat().st_size for _,_,p in entries) or 1;checked=0
    for expected,name,p in entries:
        h=hashlib.sha256()
        with p.open('rb') as f:
            while chunk:=f.read(4<<20):h.update(chunk);checked+=len(chunk);pct(end*checked/total)
        if h.hexdigest()!=expected:raise RuntimeError('Installer payload checksum mismatch: '+name)
        _log('verified '+name)

def configure_package_downloads(media,target):
    # Debian Live's local package indexes are not copied to the installation
    # USB. Retire those sources BEFORE the first apt update, for both paths.
    run([sys.executable,str(media/'ensure-debian-sources.py'),'--root',str(target)],
        task='Configure Debian package repositories')
    # Use this live session's working DNS, including on updates whose saved
    # resolver can point into a different /run directory.
    resolver=target/'etc/resolv.conf'
    if resolver.is_symlink():resolver.unlink()
    resolver.write_bytes(Path('/etc/resolv.conf').read_bytes())

def update(media, selected, existing, progress, log=None, country=None):
    """Update MIPSdvr on a drive that already has it. Nothing is erased.

    Keeps recordings, the TiVo database, Jellyfin sign-in, settings, Wi-Fi,
    hostname and time zone; replaces the MIPSdvr software and refreshes the
    bootloader so the device starts the updated build."""
    global _log,_pct,_task
    last=[0.0]
    def pct(v):
        if v>=last[0]:last[0]=v;progress(None,v)
    _pct=pct;_log=log or (lambda line:None)
    _task=lambda message:progress(message,None)
    def stage(message,value):_log('==> '+message);progress(message,value);last[0]=max(last[0],value)
    if os.geteuid()!=0:raise RuntimeError('Installer needs root access.')
    current=next((d for d in disks() if d['path']==selected['path']),None)
    if current!=selected:raise RuntimeError('Installation disk identity changed. Select it again.')
    disk=selected['path']
    found=existing_install(disk)
    if not found or found['root']!=existing['root'] or found['esp']!=existing['esp']:
        raise RuntimeError('The MIPSdvr installation on this drive changed. Select it again.')
    media=Path(media).resolve()
    stage('Checking installation files...',0)
    _verify_payload(media,pct,15)
    target=Path('/mnt/opentivo-install')
    if target.is_mount():raise RuntimeError('Installation mount point is already in use.')
    target.mkdir(exist_ok=True)
    stage('Opening the existing MIPSdvr installation...',15)
    unmount_disk(disk)
    # Exit 1/2 mean "errors fixed"; 4 or more means it could not repair.
    checked=subprocess.run(['e2fsck','-p',found['root']],capture_output=True,text=True)
    _log(('$ e2fsck -p '+found['root']+'\n'+checked.stdout+checked.stderr).strip())
    if checked.returncode>=4:raise RuntimeError('The MIPSdvr partition has file system errors that need repair. Use Erase and Reinstall.')
    run(['mount',found['root'],str(target)])
    mounted=[]
    try:
        (target/'boot/efi').mkdir(parents=True,exist_ok=True);run(['mount',found['esp'],str(target/'boot/efi')]);mounted.append(target/'boot/efi')
        for name in ('dev','proc','sys','run'):
            (target/name).mkdir(exist_ok=True);run(['mount','--rbind','/'+name,str(target/name)]);run(['mount','--make-rslave',str(target/name)]);mounted.append(target/name)
        env=target_environment()
        def ch(args,**kwargs):
            kwargs.setdefault('env',env)
            return run(['chroot',str(target),*args],**kwargs)
        configure_package_downloads(media,target)
        # Services stay stopped inside the chroot; the update starts on reboot.
        policy=target/'usr/sbin/policy-rc.d';policy.write_text('#!/bin/sh\nexit 101\n');policy.chmod(0o755)
        if country:
            saved_country=target/'etc/opentivo/country';saved_country.parent.mkdir(parents=True,exist_ok=True)
            saved_country.write_text(country+'\n')
        network=Path('/etc/NetworkManager/system-connections')
        if network.is_dir():
            # Add networks joined in this session; existing profiles stay.
            destination=target/'etc/NetworkManager/system-connections';destination.mkdir(parents=True,exist_ok=True)
            for connection in network.iterdir():
                new=destination/connection.name
                if connection.is_file() and not connection.is_symlink() and not new.exists():
                    shutil.copyfile(connection,new);new.chmod(0o600)
        stage('Copying the MIPSdvr software...',20)
        cache=target/'var/cache/opente3-installer';cache.mkdir(parents=True,exist_ok=True)
        size=sum(p.stat().st_size for p in media.rglob('*') if p.is_file()) or 1;copied=[0]
        def copy(src,dst):
            shutil.copy2(src,dst);copied[0]+=os.path.getsize(src);pct(20+35*copied[0]/size);return dst
        shutil.copytree(media,cache,dirs_exist_ok=True,copy_function=copy)
        stage('Updating MIPSdvr...',55)
        ch(['/bin/bash','/var/cache/opente3-installer/install-target.sh','--update'],env=env,span=(55,75),expect=180)
        stage('Refreshing startup settings...',75)
        ch(['/usr/bin/python3','/var/cache/opente3-installer/post-install.py','--update'],env=env,span=(75,86),expect=60)
        stage('Refreshing the UEFI bootloader...',86)
        ch(['grub-install','--target=x86_64-efi','--efi-directory=/boot/efi','--bootloader-id=OpenTiVo','--recheck','--no-nvram'],span=(86,88),expect=10)
        ch(['grub-install','--target=x86_64-efi','--efi-directory=/boot/efi','--bootloader-id=OpenTiVo','--removable','--no-nvram'],span=(88,90),expect=10)
        if Path('/sys/firmware/efi/efivars').is_dir():
            entries=subprocess.check_output(['chroot',str(target),'efibootmgr'],text=True);_log(entries.strip())
            boot=re.search(r'^Boot([0-9A-Fa-f]{4})\*?\s+OpenTiVo\b',entries,re.M)
            if not boot:
                ch(['efibootmgr','--create','--disk',disk,'--part',re.sub(r'.*?(\d+)$',r'\1',found['esp']),'--label','OpenTiVo','--loader','\\EFI\\OpenTiVo\\shimx64.efi'])
                entries=subprocess.check_output(['chroot',str(target),'efibootmgr'],text=True)
                boot=re.search(r'^Boot([0-9A-Fa-f]{4})\*?\s+OpenTiVo\b',entries,re.M)
            if boot:ch(['efibootmgr','--bootnext',boot[1]])
        stage('Preparing the next start...',90)
        ch(['update-grub'],span=(90,98),expect=15)
        policy.unlink(missing_ok=True)
        if not cache.resolve().is_relative_to(target.resolve()):raise RuntimeError('Invalid installer cache location')
        shutil.rmtree(cache)
        stage('Writing data to disk...',98)
        run(['sync'],span=(98,99.9),expect=10)
    finally:
        for p in reversed(mounted):subprocess.run(['umount','-R',str(p)],check=False)
        subprocess.run(['umount','-R',str(target)],check=False)

# Broadcom Wi-Fi that Debian's free drivers leave unusable or very slow and
# Broadcom's own driver (Debian broadcom-sta, non-free) supports. Measured on a
# Mac mini 4,1 (4353): brcmsmac 20-180 KB/s, wl about 2400 KB/s.
BROADCOM_STA={'4311','4312','4313','4315','4328','4329','432a','432b','432c','432d','4331',
              '4353','4357','4358','4359','4365','4727','43a0','43b1'}


def broadcom_wifi(devices=Path('/sys/bus/pci/devices')):
    """PCI id of a Wi-Fi adapter that needs Broadcom's driver, or None."""
    for device in sorted(devices.glob('*')):
        try:vendor,kind,model=((device/name).read_text().strip().lower().removeprefix('0x') for name in ('vendor','class','device'))
        except OSError:continue
        if vendor=='14e4' and kind.startswith('0280') and model in BROADCOM_STA:return model
    return None


def secure_boot(variables=Path('/sys/firmware/efi/efivars')):
    """True when the firmware would refuse a locally built driver."""
    for path in variables.glob('SecureBoot-*'):
        try:return path.read_bytes()[4:5]==b'\x01'
        except OSError:return True
    return False


def add_broadcom_driver(target,ch,env,log):
    """Optional: a failure leaves the free driver in place and never stops the install."""
    model=broadcom_wifi()
    if not model:return False
    if secure_boot():log('Broadcom Wi-Fi '+model+': kept the free driver because Secure Boot is on');return False
    source=target/'etc/apt/sources.list.d/debian-non-free.sources'
    apt=['apt-get','-o','Dpkg::Use-Pty=0']
    try:
        source.write_text('Types: deb\nURIs: http://deb.debian.org/debian\nSuites: trixie\nComponents: non-free\n'
                          'Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg\n')
        ch([*apt,'update'],env=env)
        ch([*apt,'install','-y','--no-install-recommends','linux-headers-amd64','broadcom-sta-dkms'],env=env)
        # dkms builds for the running live kernel by default; build for the
        # kernels of the installed system and prove that each has the module.
        kernels=[path.name for path in sorted((target/'lib/modules').iterdir()) if (path/'build').is_symlink()]
        if not kernels:raise RuntimeError('No kernel headers')
        for kernel in kernels:
            ch(['dkms','autoinstall','-k',kernel],env=env);ch(['modinfo','-k',kernel,'wl'],env=env)
        log('Broadcom Wi-Fi '+model+': installed the Broadcom driver');return True
    except Exception as error:
        log('Broadcom Wi-Fi '+model+': kept the free driver ('+type(error).__name__+')')
        # The package blacklists the free driver, so it must not stay half installed.
        try:ch([*apt,'purge','-y','broadcom-sta-dkms'],env=env)
        except Exception:
            for path in (target/'etc/modprobe.d').glob('broadcom-sta*'):path.unlink()
        source.unlink(missing_ok=True);return False


def select_next_boot(target,ch,log,create):
    """Prefer the installed system at the next start. Some firmware, including
    Macs, refuses boot entries; EFI/BOOT/BOOTX64.EFI still starts the system."""
    def find():
        entries=subprocess.check_output(['chroot',str(target),'efibootmgr'],text=True);log(entries.strip())
        return re.search(r'^Boot([0-9A-Fa-f]{4})\*?\s+OpenTiVo\b',entries,re.M)
    try:
        boot=find()
        if create or not boot:ch(['efibootmgr','--create',*(create or [])]);boot=find() or boot
        if boot:ch(['efibootmgr','--bootnext',boot[1]])
        return bool(boot)
    except Exception as error:
        log('This computer did not accept a boot entry ('+type(error).__name__+'); its default boot file is installed');return False


def install(media, selected, region, timezone, hostname, progress, log=None, device_name=None):
    global _log,_pct,_task
    # The public MCT has a documented tivo/alpine first-login. Private source
    # builds may override that value without requiring an environment secret.
    install_password = os.environ.get('MIPSDVR_INSTALL_PASSWORD') or DEFAULT_INSTALL_PASSWORD
    if not install_password or any(c in install_password for c in '\r\n:'):
        raise RuntimeError('MIPSDVR_INSTALL_PASSWORD contains an unsupported character')
    last=[0.0]
    def pct(v):
        if v>=last[0]:last[0]=v;progress(None,v)
    _pct=pct;_log=log or (lambda line:None)
    _task=lambda message:progress(message,None)
    def stage(message,value):_log('==> '+message);progress(message,value);last[0]=max(last[0],value)
    if os.geteuid()!=0:raise RuntimeError('Installer needs root access.')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,62}',hostname):raise ValueError('Use a name containing letters, numbers and hyphens.')
    if not (Path('/usr/share/zoneinfo')/timezone).is_file() or '..' in timezone:raise ValueError('Unknown time zone')
    current=next((d for d in disks() if d['path']==selected['path']),None)
    if current!=selected:raise RuntimeError('Installation disk identity changed. Select it again.')
    media=Path(media).resolve()
    squash=media.parent/'live/filesystem.squashfs'
    if not squash.is_file():raise RuntimeError('Debian live filesystem missing')
    stage('Checking installation files...',0)
    _verify_payload(media,pct,6)
    target=Path('/mnt/opentivo-install')
    if target.is_mount():raise RuntimeError('Installation mount point is already in use.')
    target.mkdir(exist_ok=True)
    disk=selected['path']
    # No wildcard disk paths, no default disk. Identity is checked immediately
    # before erasing, including the live media exclusion above.
    stage('Erasing and partitioning '+selected['model']+'...',6)
    _task('Release the selected drive')
    esp,root=partition_disk(disk)
    run(['mkfs.vfat','-F','32','-n','OPENTIVOEFI',esp],span=(7,7.5),expect=3,task='Format the UEFI partition')
    run(['mkfs.ext4','-F','-L','MIPSdvr',root],span=(7.5,9),expect=15,task='Format the MIPSdvr partition')
    run(['mount',root,str(target)],task='Mount the MIPSdvr partition')
    mounted=[]
    try:
        stage('Copying the base system...',9)
        run(['unsquashfs','-percentage','-f','-d',str(target),str(squash)],span=(9,40),parse=_unsquash_fraction)
        (target/'boot/efi').mkdir(parents=True,exist_ok=True);run(['mount',esp,str(target/'boot/efi')],task='Mount the UEFI partition');mounted.append(target/'boot/efi')
        _task('Prepare system mount points')
        for name in ('dev','proc','sys','run'):
            (target/name).mkdir(exist_ok=True);run(['mount','--rbind','/'+name,str(target/name)]);run(['mount','--make-rslave',str(target/name)]);mounted.append(target/name)
        env=target_environment()
        def ch(args,**kwargs):
            kwargs.setdefault('env',env)
            return run(['chroot',str(target),*args],**kwargs)
        def text(path,value):p=target/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(value)
        uuid=lambda p:subprocess.check_output(['blkid','-s','UUID','-o','value',p],text=True).strip()
        _task('Write system and device settings')
        text('etc/fstab',f'UUID={uuid(root)} / ext4 defaults,noatime 0 1\nUUID={uuid(esp)} /boot/efi vfat umask=0077 0 1\n')
        # The exact name chosen in setup; the TiVo UI shows it as the DVR Name.
        text('etc/opentivo/device-name',(device_name or hostname).strip()[:32]+'\n')
        text('etc/opentivo/country',region+'\n')
        text('etc/hostname',hostname+'\n');text('etc/hosts','127.0.0.1 localhost\n127.0.1.1 '+hostname+'\n::1 localhost ip6-localhost ip6-loopback\n')
        for file in ('etc/machine-id','var/lib/dbus/machine-id'):
            p=target/file
            if p.exists() or p.is_symlink():p.unlink()
        text('etc/machine-id','')
        # The live image is not a source of installed-user credentials.
        live_users=[]
        for line in (target/'etc/passwd').read_text().splitlines():
            f=line.split(':')
            if 1000<=int(f[2])<65534:live_users.append(f[0])
        stage('Configuring the system...',40)
        for name in live_users:
            if name!='tivo':ch(['userdel','-r',name])
        _task('Create the tivo user account')
        if 'tivo' not in live_users:ch(['useradd','-m','-s','/bin/bash','tivo'])
        _task('Configure account security and permissions')
        ch(['chpasswd'], input='tivo:' + install_password + '\n')
        ch(['passwd','-l','root'])
        ch(['usermod','-aG','sudo,audio,video,plugdev,netdev','tivo'])
        for p in (target/'etc/sudoers.d').glob('*live*'):p.unlink()
        for p in (target/'etc/lightdm/lightdm.conf.d').glob('*opentivo-installer*'):p.unlink()
        for p in (target/'etc/systemd/system').glob('*live*'):
            if p.is_symlink():p.unlink()
        _task('Set the time zone and language')
        text('etc/timezone',timezone+'\n');ch(['ln','-sf','/usr/share/zoneinfo/'+timezone,'/etc/localtime'])
        locale={'United Kingdom':'en_GB.UTF-8','United States':'en_US.UTF-8','Canada':'en_CA.UTF-8','Australia':'en_AU.UTF-8'}.get(region,'en_US.UTF-8')
        text('etc/locale.gen',locale+' UTF-8\n');text('etc/default/locale','LANG='+locale+'\n')
        _task('Configure package downloads')
        configure_package_downloads(media,target)
        text('usr/sbin/policy-rc.d','#!/bin/sh\nexit 101\n');(target/'usr/sbin/policy-rc.d').chmod(0o755)
        stage('Downloading package lists...',42)
        apt=['apt-get','-o','Dpkg::Use-Pty=0']
        ch([*apt,'update'],env=env,span=(42,43),expect=30)
        # Remove the live-system packages first. live-tools replaces
        # update-initramfs with a wrapper that targets the USB medium, so the
        # new kernel's initramfs must be built after it is gone.
        stage('Removing live-system packages...',43)
        ch([*apt,'purge','-y','live-tools','live-config','live-config-systemd','live-boot','live-boot-initramfs-tools','calamares','calamares-settings-debian'],env=env,span=(43,45),parse=_apt_fraction,apt_status=True)
        stage('Installing hardware support and the UEFI bootloader...',45)
        ch([*apt,'install','-y','linux-image-amd64','grub-efi-amd64','grub-efi-amd64-signed','shim-signed','efibootmgr','firmware-sof-signed','firmware-iwlwifi','plymouth','plymouth-themes','openssh-server','systemd-timesyncd','python3-tk',
            'libgtk-3-0t64','libnotify4','libnss3','libxss1','libxtst6','libatspi2.0-0t64','libuuid1','libsecret-1-0','libgbm1','libasound2t64'],env=env,span=(45,68),parse=_apt_fraction,apt_status=True)
        if broadcom_wifi():_task('Install the Broadcom Wi-Fi driver');add_broadcom_driver(target,ch,env,_log)
        ch(['locale-gen'],env=env,span=(68,69),expect=10,task='Generate language settings')
        network=Path('/etc/NetworkManager/system-connections')
        if network.is_dir():
            _task('Save the working network connection')
            destination=target/'etc/NetworkManager/system-connections';destination.mkdir(parents=True,exist_ok=True)
            for connection in network.iterdir():
                if connection.is_file() and not connection.is_symlink():
                    new=destination/connection.name;shutil.copyfile(connection,new);new.chmod(0o600)
        stage('Copying the MIPSdvr software...',69)
        cache=target/'var/cache/opente3-installer';cache.mkdir(parents=True,exist_ok=True)
        size=sum(p.stat().st_size for p in media.rglob('*') if p.is_file()) or 1;copied=[0]
        def copy(src,dst):
            shutil.copy2(src,dst);copied[0]+=os.path.getsize(src);pct(69+4*copied[0]/size);return dst
        shutil.copytree(media,cache,dirs_exist_ok=True,copy_function=copy)
        stage('Installing MIPSdvr...',73)
        ch(['/bin/bash','/var/cache/opente3-installer/install-target.sh'],env=env,span=(73,88),expect=240)
        stage('Configuring automatic login and the boot screen...',88)
        ch(['/usr/bin/python3','/var/cache/opente3-installer/post-install.py'],env=env,span=(88,91),expect=60)
        stage('Installing the UEFI bootloader...',91)
        ch(['grub-install','--target=x86_64-efi','--efi-directory=/boot/efi','--bootloader-id=OpenTiVo','--recheck','--no-nvram'],span=(91,92),expect=10,task='Install the primary UEFI boot files')
        ch(['grub-install','--target=x86_64-efi','--efi-directory=/boot/efi','--bootloader-id=OpenTiVo','--removable','--no-nvram'],span=(92,93),expect=10,task='Install fallback UEFI boot files')
        if Path('/sys/firmware/efi/efivars').is_dir():
            _task('Set MIPSdvr as the next boot option')
            select_next_boot(target,ch,_log,['--disk',disk,'--part','1','--label','OpenTiVo','--loader','\\EFI\\OpenTiVo\\shimx64.efi'])
        stage('Preparing the first boot...',93)
        ch(['update-initramfs','-u','-k','all'],span=(93,98),expect=60,task='Build the installed-system boot image')
        ch(['update-grub'],span=(98,99),expect=15,task='Write the MIPSdvr boot menu')
        (target/'usr/sbin/policy-rc.d').unlink(missing_ok=True)
        if not cache.resolve().is_relative_to(target.resolve()):raise RuntimeError('Invalid installer cache location')
        shutil.rmtree(cache)
        stage('Writing data to disk...',99)
        run(['sync'],span=(99,99.9),expect=10)
    finally:
        for p in reversed(mounted):subprocess.run(['umount','-R',str(p)],check=False)
        subprocess.run(['umount','-R',str(target)],check=False)
