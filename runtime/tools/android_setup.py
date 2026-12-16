"""Optional Android prerequisites from signed Debian repositories and official OTA.

No APK, Google account, image, translation bridge or DRM module is copied into
a project build. Device setup downloads the user's selected Android TV build
directly from its author; no existing account or Android data is reset.
"""
import argparse,json,os,platform,re,shutil,stat,subprocess,sys,tempfile,time
from pathlib import Path

PACKAGES=('waydroid','weston','gstreamer1.0-pipewire','gstreamer1.0-tools',
          'gstreamer1.0-plugins-base','pipewire-bin','lxc')
SOURCE=Path('/etc/apt/sources.list.d/opentivo-android.sources')
REPOSITORY='Types: deb\nURIs: https://deb.debian.org/debian\nSuites: trixie-backports\nComponents: main\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n'

def helpers_ready():
    commands=('waydroid','weston','gst-launch-1.0','gst-inspect-1.0','pw-dump',
              'lxc-info','lxc-attach','lxc-freeze','lxc-unfreeze','lxc-stop')
    if not all(shutil.which(name) for name in commands):return False
    result=subprocess.run(['dpkg-query','-W','-f','${Package}\t${db:Status-Status}\n',*PACKAGES],
        capture_output=True,text=True,timeout=5)
    if result.returncode not in (0,1):raise RuntimeError('Android dependencies could not be checked')
    states=dict(line.split('\t',1) for line in result.stdout.splitlines() if '\t' in line)
    return all(states.get(name)=='installed' for name in PACKAGES)

def folder(data=None):
    from android_apps import data_root
    return Path(data or data_root())/'android'

def state(data=None):
    path=folder(data)/'setup.json'
    try:
        value=json.loads(path.read_text());return {k:value[k] for k in ('phase','message','updated') if k in value}
    except (OSError,ValueError):return {'phase':'not-installed','message':'Android support is not installed.'}

def report(phase,message,data=None):
    destination=folder(data);destination.mkdir(mode=0o700,parents=True,exist_ok=True)
    temporary=destination/'setup.new'
    temporary.write_text(json.dumps({'phase':phase,'message':message,'updated':time.time()}));temporary.chmod(0o600)
    temporary.replace(destination/'setup.json')

def plan():
    result=subprocess.run(['apt-get','--simulate','--no-install-recommends','--no-remove','install',*PACKAGES],
        capture_output=True,text=True,timeout=90)
    if result.returncode:raise RuntimeError('Android packages are unavailable from the configured Debian repositories')
    rows=[line for line in result.stdout.splitlines() if line.startswith(('Inst ','Remv '))]
    if any(line.startswith('Remv ') or re.match(r'Inst \S+ \[',line) for line in rows):
        raise RuntimeError('Android setup requires unrelated package changes; keep the existing system and review them first')
    return rows

def install_scoped(command,policy=Path('/usr/sbin/policy-rc.d')):
    created=None
    try:
        try:descriptor=os.open(policy,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_CLOEXEC',0),0)
        except FileExistsError:
            if not policy.is_file():raise RuntimeError('Invalid existing service policy')
        else:
            info=os.fstat(descriptor);created=(info.st_dev,info.st_ino);os.close(descriptor)
        with tempfile.TemporaryDirectory(prefix='opentivo-android-package-') as directory:
            private=Path(directory)/'policy-rc.d';private.write_text('#!/bin/sh\nexit 101\n');private.chmod(0o755)
            # One private namespace: a normal root bind is nodev, so bind the
            # existing /dev with device access before running Debian postinst.
            subprocess.run(['/usr/bin/bwrap','--die-with-parent','--bind','/','/',
                '--dev-bind','/dev','/dev','--ro-bind',str(private),str(policy),'--',*command],
                check=True,env=dict(os.environ,NEEDRESTART_MODE='l',SYSTEMD_OFFLINE='1'))
    finally:
        if created:
            info=policy.lstat()
            if (info.st_dev,info.st_ino)==created and stat.S_ISREG(info.st_mode):policy.unlink()

def install(data=None):
    if os.geteuid()!=0:raise RuntimeError('Android setup requires the system helper')
    values=dict(line.split('=',1) for line in Path('/etc/os-release').read_text().splitlines() if '=' in line)
    if values.get('ID','').strip('"')!='debian' or values.get('VERSION_CODENAME','').strip('"')!='trixie':
        raise RuntimeError('This Android installer supports Debian 13')
    if platform.machine()!='x86_64':raise RuntimeError('This appliance build requires x86-64')
    from android_runtime import images_present
    existing=images_present()
    if existing and helpers_ready():
        report('ready','Android support is installed. Existing Android data was kept.',data)
        return {'existing_android_images_preserved':True,'google_accounts_added':False}
    if not existing and shutil.disk_usage('/var/lib').free<8*1024**3:raise RuntimeError('Android needs at least 8 GiB free')
    if SOURCE.is_symlink() or SOURCE.exists() and SOURCE.read_text()!=REPOSITORY:
        raise RuntimeError('An existing Android repository configuration needs review')
    report('packages','Installing Android support...',data)
    if not SOURCE.exists():
        with SOURCE.open('x') as target:target.write(REPOSITORY)
        SOURCE.chmod(0o644)
    subprocess.run(['nice','-n','19','apt-get','-o','Acquire::Retries=0',
        '-o','Acquire::http::Timeout=30','update'],check=True,timeout=300)
    reviewed=plan()
    install_scoped(['nice','-n','19','apt-get','-y',
        '--no-install-recommends','--no-remove','--no-upgrade','install',*PACKAGES])
    if not helpers_ready():raise RuntimeError('Android dependencies did not finish installing')
    if existing:
        report('ready','Android support dependencies repaired. Existing Android data was kept.',data)
        return {'new_packages':len(reviewed),'existing_android_images_preserved':True,'google_accounts_added':False}
    report('images','Downloading verified WayDroid-ATV Android TV images...',data)
    if images_present():
        raise RuntimeError('Existing Android installation was kept; select its runtime explicitly')
    from android_images import prepare
    provenance=prepare('VANILLA')
    report('initializing','Preparing Android TV...',data)
    subprocess.run(['nice','-n','19','waydroid','init','-r','lineage','-s','VANILLA',
        '-c','https://waydroid-atv.github.io/ota/a16-tv/system',
        '-v','https://waydroid-atv.github.io/ota/a16-tv/vendor'],check=True,timeout=600)
    if not images_present():raise RuntimeError('Android image initialization did not finish')
    props=Path('/var/lib/waydroid/waydroid_base.prop')
    if props.is_symlink():raise RuntimeError('Invalid Android property file')
    lines=[line for line in props.read_text().splitlines() if not line.startswith('atv.setup.bt_remote_pairing=')]
    lines.append('atv.setup.bt_remote_pairing=false');props.write_text('\n'.join(lines)+'\n')
    report('ready','Android support installed. Enable Android TV Apps to start it.',data)
    return {'new_packages':len(reviewed),'images':provenance,'google_accounts_included':False}

def request_install(data=None):
    if state(data).get('phase') in ('packages','images','initializing'):return False
    report('packages','Preparing Android support...',data)
    subprocess.run(['systemd-run','--unit=opentivo-android-setup','--collect',
        '--property=Nice=19','--property=CPUQuota=20%','--property=IOWeight=10',
        '--setenv=OPENTE3_TRANSLATION_DATA='+str(folder(data).parent),
        '/usr/bin/python3','-B',str(Path(__file__).resolve()),'install'],check=True,timeout=10)
    return True

def enable(enabled,data=None):
    from android_apps import Registry
    from android_runtime import available
    destination=folder(data);marker=destination/'enabled'
    if enabled and not available():raise RuntimeError('Install Android support first')
    Registry(data).enable(enabled)
    if enabled:
        marker.touch(mode=0o600)
        subprocess.run(['systemctl','enable','opentivo-android.service'],check=True,timeout=10)
        subprocess.run(['systemctl','start','--no-block','opentivo-android.service'],check=True,timeout=10)
        subprocess.run(['systemctl','enable','--now','opentivo-android-presenter.service'],check=True,timeout=10)
    else:
        marker.unlink(missing_ok=True)
        subprocess.run(['systemctl','disable','--now','opentivo-android-presenter.service'],check=True,timeout=20)
        subprocess.run(['systemctl','disable','--now','opentivo-android.service'],check=True,timeout=30)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=('install','plan'))
    args=parser.parse_args()
    try:print(json.dumps(install() if args.action=='install' else plan()))
    except Exception:
        report('error','Android setup could not finish. Existing recordings and settings were kept.')
        raise
