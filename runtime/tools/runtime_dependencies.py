"""Versioned Linux package readiness shared by installation and USB updates."""
import argparse,hashlib,json,os,re,stat,subprocess,sys,tempfile
from pathlib import Path

PACKAGES=('openssh-server openssl sudo python3 python3-tk python3-av python3-pil libsdl2-2.0-0 '
    'ffmpeg libbluray2 tesseract-ocr tesseract-ocr-eng bubblewrap slirp4netns libfuse2t64 iptables libpixman-1-0 '
    'avahi-daemon nftables lightdm lxde-core pipewire-audio pulseaudio-utils '
    'libgtk-3-0t64 libnotify4 libnss3 libxss1 libxtst6 libatspi2.0-0t64 libuuid1 libsecret-1-0 libgbm1 libasound2t64 '
    'libusb-1.0-0 libhidapi-hidraw0').split()
REVISION=hashlib.sha256('\n'.join(PACKAGES).encode()).hexdigest()
MARKER=Path('/etc/opentivo/dependencies-ready.json')
INSTALLED_APP=Path('/opt/opente3/project')
INSTALLED_VERSION=Path('/etc/opentivo/version.json')
HOST_READER=Path('/var/lib/opente3/adapters/opente3-bluray-reader')


def prepare_adapters():
    """Repair only the exact installed host reader before runtime startup.

    Older authenticated USB updaters copy a newly introduced adapter as0644.
    Their restart loads this release's unit, so an explicit root ExecStartPre
    supplies its execute bit after that transaction has installed the file.
    Missing optional reader is permitted. No player, service or image is opened.
    """
    if sys.platform!='linux' or not hasattr(os,'geteuid') or os.geteuid()!=0:
        raise RuntimeError('Reader permission preparation requires Linux root')
    if not HOST_READER.is_absolute() or HOST_READER.name!='opente3-bluray-reader':
        raise RuntimeError('Invalid installed reader path')
    directory=os.open('/',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    descriptor=None
    try:
        for part in HOST_READER.parent.parts[1:]:
            try:child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=directory)
            except FileNotFoundError:return False
            os.close(directory);directory=child
        try:descriptor=os.open(HOST_READER.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,dir_fd=directory)
        except FileNotFoundError:return False
        before=os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):raise RuntimeError('Installed host reader is not a regular file')
        header=os.read(descriptor,20)
        if (len(header)!=20 or header[:7]!=b'\x7fELF\x02\x01\x01' or
            header[16:18] not in (b'\x02\x00',b'\x03\x00') or header[18:20]!=b'\x3e\x00'):
            raise RuntimeError('Installed host reader is not an amd64 ELF executable')
        if stat.S_IMODE(before.st_mode)!=0o755:
            os.fchmod(descriptor,0o755);os.fsync(descriptor);os.fsync(directory)
        after=os.stat(HOST_READER.name,dir_fd=directory,follow_symlinks=False)
        if (after.st_dev,after.st_ino)!=(before.st_dev,before.st_ino) or stat.S_IMODE(after.st_mode)!=0o755:
            raise RuntimeError('Installed host reader changed during permission preparation')
        return True
    finally:
        if descriptor is not None:os.close(descriptor)
        os.close(directory)


def normalize_staged_application():
    """Bootstrap old updaters which extract signed directories under umask0077.

    Their existing pre-exchange dependency check executes this signed candidate
    as root. Limit the repair to its root-private update stage, before retained
    downloads are linked in. Ordinary installed checks never change permissions.
    """
    if sys.platform!='linux' or not hasattr(os,'geteuid') or os.geteuid()!=0:return False
    candidate=Path(__file__).resolve().parents[1]
    try:relative=candidate.relative_to((INSTALLED_APP.parent/'.updates').resolve())
    except ValueError:return False
    if len(relative.parts)!=2 or relative.parts[1]!='project' or not re.fullmatch('[0-9a-f]{64}-[0-9]+',relative.parts[0]):return False
    for path in (candidate.parent,candidate):
        info=path.lstat()
        if path.is_symlink() or info.st_uid!=0 or not stat.S_ISDIR(info.st_mode):
            raise RuntimeError('The update application stage is not root-owned')
    if candidate.parent.stat().st_mode&0o077:
        raise RuntimeError('The update application stage is not private')
    from usb_updates import normalize_public_application
    normalize_public_application(candidate)
    return True


def migrate_staged_cache():
    """Compatibility preflight for an older updater invoking this candidate.

    Previous updater releases already run the signed candidate's package
    checker before exchanging applications/version.json. Installed runtime
    checks and nonroot/package-list commands never trigger a migration.
    """
    if sys.platform!='linux' or not hasattr(os,'geteuid') or os.geteuid()!=0:return
    candidate=Path(__file__).resolve().parents[1]
    identity=INSTALLED_APP/'tools/app_identity.py'
    if candidate==INSTALLED_APP.resolve() or not identity.is_file() or not INSTALLED_VERSION.is_file():return
    if not (candidate/'tools/migrate_library_cache.py').is_file():return
    try:
        from migrate_library_cache import migrate
        migrate(identity)
    except Exception as error:
        print('OPENTIVO_CACHE_MIGRATION_DEFERRED',type(error).__name__,flush=True)


def missing_packages():
    result=subprocess.run(['dpkg-query','-W','-f','${Package}\t${db:Status-Status}\n',*PACKAGES],
        capture_output=True,text=True)
    if result.returncode not in (0,1):raise RuntimeError('Could not query installed Linux packages')
    states=dict(line.split('\t',1) for line in result.stdout.splitlines() if '\t' in line)
    return [package for package in PACKAGES if states.get(package)!='installed']


def packages_ready():return not missing_packages()


def run_scoped(command,policy_path=Path('/usr/sbin/policy-rc.d')):
    """Deny package service actions only inside this private mount namespace.

    A pre-existing host policy is never modified. If no policy exists, the
    bind mount needs a non-executable empty mountpoint; remove only our inode.
    The host continues treating that mode-000 file as no executable policy.
    """
    created=None
    try:
        try:
            descriptor=os.open(policy_path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_CLOEXEC,0)
        except FileExistsError:
            if not policy_path.is_file():raise RuntimeError('Invalid existing service policy')
        else:
            try:
                info=os.fstat(descriptor);created=(info.st_dev,info.st_ino)
            finally:os.close(descriptor)
        with tempfile.TemporaryDirectory(prefix='opentivo-package-policy-') as folder:
            private=Path(folder)/'policy-rc.d';private.write_text('#!/bin/sh\nexit 101\n');private.chmod(0o755)
            environment=os.environ.copy();environment.update(NEEDRESTART_MODE='l',SYSTEMD_OFFLINE='1')
            # bubblewrap makes mount propagation private before the file bind.
            # If namespaces are unavailable, fail before changing live code.
            subprocess.run(['/usr/bin/bwrap','--die-with-parent','--bind','/','/',
                '--ro-bind',str(private),str(policy_path),'--',*command],check=True,env=environment)
    finally:
        if created:
            try:
                info=policy_path.lstat()
                if (info.st_dev,info.st_ino)==created and stat.S_ISREG(info.st_mode):policy_path.unlink()
            except FileNotFoundError:pass


def ready():
    try:revision=json.loads(MARKER.read_text()).get('revision')
    except (OSError,ValueError,AttributeError):return False
    return revision==REVISION and packages_ready()


def mark_ready():
    if not packages_ready():raise RuntimeError('Required Linux packages are not installed')
    MARKER.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
    descriptor,name=tempfile.mkstemp(prefix='.dependencies-',dir=MARKER.parent)
    try:
        with os.fdopen(descriptor,'w') as stream:
            json.dump({'revision':REVISION},stream);stream.write('\n');stream.flush();os.fsync(stream.fileno())
            os.fchmod(stream.fileno(),0o644)
        os.replace(name,MARKER)
        parent=os.open(MARKER.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(parent)
        finally:os.close(parent)
    finally:
        try:os.unlink(name)
        except FileNotFoundError:pass


def main():
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=('check','needed','packages-ready','packages','missing','mark','install-scoped','prepare-adapters'))
    parser.add_argument('command',nargs=argparse.REMAINDER)
    args=parser.parse_args();action=args.action
    if action=='prepare-adapters':prepare_adapters();return 0
    if action in ('check','needed','install-scoped'):normalize_staged_application()
    if action in ('check','needed'):migrate_staged_cache()
    if action=='check':return 0 if ready() else 1
    if action=='needed':return 1 if ready() else 0
    if action=='packages-ready':return 0 if packages_ready() else 1
    if action=='packages':print('\n'.join(PACKAGES));return 0
    if action=='missing':print('\n'.join(missing_packages()));return 0
    if action=='install-scoped':
        if not args.command:parser.error('install-scoped requires a command')
        run_scoped(args.command);return 0
    mark_ready();return 0


if __name__=='__main__':raise SystemExit(main())
