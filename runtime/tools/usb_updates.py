"""USB/WiFi discovery and transactional background MIPSdvr updates.

This installed service never executes a script directly from removable media.
It authenticates a release, copies it locally and verifies the local copy again.
The active TiVo runtime continues using its mapped binaries while staging.
"""
import contextlib,ctypes,errno,fcntl,hashlib,json,os,pwd,re,shutil,signal,stat,subprocess,sys,tarfile,threading,time
from pathlib import Path
from usb_update_manifest import read_release,InvalidRelease,RELEASE,SIGNATURE,PUBLIC_KEY
from usb_update_state import ROOT,active

APP=Path('/opt/opente3/project')
DATA=Path('/var/lib/opente3')
WORK=Path('/var/cache/opentivo-update')
VERSION=Path('/etc/opentivo/version.json')
UNIT_ROOT=Path('/etc/systemd/system')
RESERVE=512*1024*1024


class RollbackIncomplete(RuntimeError):pass


def refresh_companions(unit_root=UNIT_ROOT,run=None):
    """Adopt updated helper code after commit, without enabling their features."""
    run=run or subprocess.run
    for name in ('opentivo-desktop.service','opentivo-local-channels-setup.service','opentivo-torrents-setup.service'):
        if not (Path(unit_root)/name).is_file():continue
        try:
            run(['systemctl','enable',name],check=True,timeout=15)
            run(['systemctl','restart',name],check=True,timeout=30)
        except (OSError,subprocess.SubprocessError):
            # The software transaction already committed. An optional helper
            # failure must neither skip the remaining helpers nor undo it.
            print('OPENTIVO_COMPANION_START_DEFERRED unit='+name,flush=True)


def directory(path,create=False,mode=0o755):
    """Open every directory component without following links, returning an FD."""
    path=Path(path)
    if not path.is_absolute() or '..' in path.parts:raise InvalidRelease('Invalid update directory')
    descriptor=os.open('/',os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        for part in path.parts[1:]:
            if create:
                try:os.mkdir(part,mode=mode,dir_fd=descriptor);os.fsync(descriptor)
                except FileExistsError:pass
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=descriptor)
            os.close(descriptor);descriptor=child
        return descriptor
    except BaseException:
        os.close(descriptor);raise


def allowed_target(target):
    target=Path(target)
    if not target.is_absolute() or '..' in target.parts:return False
    if target in (VERSION,DATA/'firmware-manifest.json'):return True
    if target.parent==UNIT_ROOT and re.fullmatch(r'opent(?:ivo|e3)-[a-z0-9-]+\.service',target.name):return True
    try:relative=target.relative_to(DATA)
    except ValueError:return False
    return len(relative.parts)>1 and relative.parts[0] in ('adapters','toolchain')


@contextlib.contextmanager
def target_directory(target,create=False):
    if not allowed_target(target):raise InvalidRelease('Invalid update destination')
    try:descriptor=directory(Path(target).parent,create)
    except OSError as error:raise InvalidRelease('Update destination directory is not a real directory') from error
    try:yield descriptor
    finally:os.close(descriptor)


def target_status(descriptor,name):
    try:value=os.stat(name,dir_fd=descriptor,follow_symlinks=False)
    except FileNotFoundError:return None
    if not stat.S_ISREG(value.st_mode):raise InvalidRelease('Update destination is not a regular file')
    return value


def private_copy(source,destination,metadata=None):
    """Copy an already checked FD/path into a new file inside root-private WORK."""
    parent=directory(destination.parent,True,0o700);descriptor=None
    try:
        descriptor=os.open(destination.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=parent)
        with (os.fdopen(os.dup(source),'rb') if isinstance(source,int) else open(source,'rb')) as incoming:
            with os.fdopen(descriptor,'wb') as outgoing:
                descriptor=None;shutil.copyfileobj(incoming,outgoing,1<<20);outgoing.flush()
                if metadata:
                    os.fchown(outgoing.fileno(),metadata['uid'],metadata['gid'])
                    os.fchmod(outgoing.fileno(),metadata['mode'])
                os.fsync(outgoing.fileno())
        os.fsync(parent)
    finally:
        if descriptor is not None:os.close(descriptor)
        os.close(parent)
    return destination


def stage_replacement(source,target,name,package,index):
    """Prepare one replacement and a separately preserved original backup."""
    with target_directory(target,create=True) as descriptor:
        if os.fstat(descriptor).st_dev!=package.stat().st_dev:
            raise OSError(errno.EXDEV,'Update target is on another filesystem')
        old=target_status(descriptor,target.name)
        mode=old.st_mode&0o7777 if old else (0o755 if name.startswith('toolchain/') and '.' not in target.name else 0o644)
        metadata={'mode':mode,'uid':old.st_uid if old else os.geteuid(),'gid':old.st_gid if old else os.getegid()}
        incoming_metadata=dict(metadata)
        if name=='adapters/opente3-bluray-reader':incoming_metadata['mode']=0o755
        pending=private_copy(source,package/'pending'/str(index),incoming_metadata)
        saved=package/'backup'/name
        if old:
            previous=os.open(target.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=descriptor)
            try:
                opened=os.fstat(previous)
                if not stat.S_ISREG(opened.st_mode) or (opened.st_dev,opened.st_ino)!=(old.st_dev,old.st_ino):
                    raise InvalidRelease('Update destination changed before backup')
                private_copy(previous,saved,metadata)
            finally:os.close(previous)
    return pending,{'target':str(target),'backup':str(saved) if old else None,'metadata':metadata}


def replace_private(pending,target):
    # The byte source is inaccessible to the runtime account. The destination
    # is a directory FD, so a renamed parent cannot redirect this root write.
    with target_directory(target) as descriptor:
        target_status(descriptor,target.name)
        if os.stat(pending).st_dev!=os.fstat(descriptor).st_dev:
            raise OSError(errno.EXDEV,'Update target is on another filesystem')
        os.replace(pending,target.name,dst_dir_fd=descriptor);os.fsync(descriptor)


def restore_files(journal,package):
    restored_units=False
    for index,row in reversed(list(enumerate(journal['files']))):
        target=Path(row['target']);saved=Path(row['backup']) if row['backup'] else None
        with target_directory(target,create=True) as descriptor:
            target_status(descriptor,target.name)
            if saved:
                if not saved.resolve().is_relative_to(package.resolve()):raise InvalidRelease('Invalid backup path')
                source=os.open(saved,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
                try:
                    info=os.fstat(source)
                    if not stat.S_ISREG(info.st_mode):raise InvalidRelease('Invalid backup file')
                    metadata=row.get('metadata') or {'mode':info.st_mode&0o7777,'uid':info.st_uid,'gid':info.st_gid}
                    pending=package/'rollback'/(str(index)+'-'+str(time.time_ns()))
                    private_copy(source,pending,metadata)
                finally:os.close(source)
                if pending.stat().st_dev!=os.fstat(descriptor).st_dev:raise OSError(errno.EXDEV,'Rollback target is on another filesystem')
                os.replace(pending,target.name,dst_dir_fd=descriptor)
            else:
                try:os.unlink(target.name,dir_fd=descriptor)
                except FileNotFoundError:pass
            os.fsync(descriptor)
        restored_units|=target.parent==UNIT_ROOT
    return restored_units


def atomic_json(path,value,mode=0o644):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix(path.suffix+'.new')
    with temporary.open('w') as stream:
        json.dump(value,stream,ensure_ascii=False);stream.write('\n');stream.flush();os.fsync(stream.fileno())
    temporary.chmod(mode);os.replace(temporary,path)
    descriptor=directory(path.parent)
    try:os.fsync(descriptor)
    finally:os.close(descriptor)


def installed():
    return json.loads(VERSION.read_text())


def firmware():
    return json.loads((DATA/'firmware-manifest.json').read_text())['tivoapp_sha256']


def exchange(first,second):
    """Linux atomic directory exchange, retaining the previous application."""
    libc=ctypes.CDLL(None,use_errno=True)
    rename=libc.renameat2
    rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    if rename(-100,os.fsencode(first),-100,os.fsencode(second),2):
        error=ctypes.get_errno();raise OSError(error,os.strerror(error))


def sync_application_locations(previous):
    for parent in {APP.parent,Path(previous).parent}:
        if not parent.exists():continue
        descriptor=directory(parent)
        try:os.fsync(descriptor)
        finally:os.close(descriptor)


def copy_verified(source,destination,row,progress):
    destination.parent.mkdir(parents=True,exist_ok=True)
    digest=hashlib.sha256();done=0
    flags=os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)
    fd=os.open(source,flags)
    with os.fdopen(fd,'rb') as inp,destination.open('xb') as out:
        if not stat.S_ISREG(os.fstat(inp.fileno()).st_mode):raise InvalidRelease('Update file changed')
        while chunk:=inp.read(1<<20):
            done+=len(chunk)
            if done>row['size']:raise InvalidRelease('Update file grew while copying')
            out.write(chunk);digest.update(chunk);progress(len(chunk))
        out.flush();os.fsync(out.fileno())
    if done!=row['size'] or digest.hexdigest()!=row['sha256']:raise InvalidRelease('Copied update checksum mismatch')
    destination.chmod(0o644)


def normalize_public_application(app):
    """Make only signed public code usable by the runtime account.

    The caller keeps the enclosing update stage private. Retained media and
    firmware/resource symlink targets keep their original permissions.
    """
    app=Path(app)
    for parent,dirs,files in os.walk(app,followlinks=False):
        if Path(parent)==app:dirs[:]=[name for name in dirs if name!='downloads']
        Path(parent).chmod(0o755)
        for name in files:
            path=Path(parent)/name
            if not path.is_symlink():path.chmod(0o755 if path.stat().st_mode&0o111 else 0o644)


def unpack_application(archive,destination):
    """The signed application may only populate its own new project tree."""
    total=0;members=[];names=set()
    with tarfile.open(archive,'r:gz') as package:
        for member in package:
            parts=Path(member.name).parts
            if not parts or parts[0]!='project' or '..' in parts or member.name.startswith('/') or '\\' in member.name:
                raise InvalidRelease('Application archive has an unsafe path')
            if member.name in names:raise InvalidRelease('Application archive has duplicate paths')
            names.add(member.name)
            if len(parts)>1 and parts[1]=='downloads' and not member.isdir():
                raise InvalidRelease('Software updates cannot replace the Premiere source disk')
            if member.issym():
                # The original snapshot contains this read-only firmware link.
                # Recreate it from our fixed installed path after extraction.
                if member.name.rstrip('/')=='project/research/extracted/root':continue
                if member.linkname.startswith('/') or '..' in Path(member.linkname).parts:
                    raise InvalidRelease('Application archive link leaves its project')
            if not (member.isfile() or member.isdir() or member.issym()):raise InvalidRelease('Unsupported application member')
            total+=member.size
            if total>3*2**30:raise InvalidRelease('Unpacked application is too large')
            members.append(member)
        if shutil.disk_usage(destination.parent).free<total+RESERVE:raise OSError('Insufficient space for the updated application')
        package.extractall(destination,members=members,filter='data')
    app=destination/'project'
    for name in ('tools/debian_runtime.py','tools/firmware_sdl.py','packaging/debian/deploy.py'):
        if not (app/name).is_file():raise InvalidRelease('Application is incomplete')
    link=app/'research/extracted/root';link.parent.mkdir(parents=True,exist_ok=True)
    if not link.exists() and not link.is_symlink():link.symlink_to(DATA/'linuxfs/firmware',target_is_directory=True)
    # Signed snapshots can carry their author's private 0700/0600 modes.
    # The public code tree is extracted while staging is still root-private;
    # it must be readable by the unprivileged runtime after directory exchange.
    # Do this before retained downloads are hard-linked in, and never follow
    # firmware/resource symlinks or change user data permissions.
    normalize_public_application(app)
    return app


def staged_units(app,folder):
    """Render project-owned units without changing desktop/SSH/user settings."""
    folder.mkdir(mode=0o700,exist_ok=True)
    command=('import json,sys,pwd;from pathlib import Path;'
        'sys.path.insert(0,str(Path(sys.argv[1])/"tools"));'
        'sys.path.insert(0,str(Path(sys.argv[1])/"packaging/debian"));'
        'import deploy;from debian_config import host_settings;'
        'a=pwd.getpwnam(host_settings()["user"]);print(json.dumps(deploy.service_definitions(a)))')
    result=subprocess.run([sys.executable,'-c',command,str(app)],check=True,capture_output=True,text=True,timeout=30)
    units=json.loads(result.stdout)
    if not isinstance(units,dict) or len(units)>32:raise InvalidRelease('Invalid startup unit list')
    for name,body in units.items():
        if not re.fullmatch(r'opent(?:ivo|e3)-[a-z0-9-]+\.service',name) or not isinstance(body,str) or len(body)>65536:
            raise InvalidRelease('Invalid startup unit')
        (folder/name).write_text(body);(folder/name).chmod(0o644)
    return [(path,UNIT_ROOT/path.name) for path in folder.iterdir()]


def prepare_dependencies(app):
    """Install authenticated release prerequisites before changing live code."""
    checker=app/'tools/runtime_dependencies.py'
    if not checker.is_file():return # Backward compatibility with older releases.
    checked=subprocess.run([sys.executable,str(checker),'check'],check=False)
    if checked.returncode==0:return
    if checked.returncode!=1:raise RuntimeError('Could not check the update Linux packages')
    environment=os.environ.copy()
    environment['OPENTIVO_DEPENDENCY_APP']=str(app)
    environment['OPENTIVO_DEPENDENCIES_NO_SERVICE_START']='1'
    subprocess.run([sys.executable,str(checker),'install-scoped','/bin/bash',str(app/'packaging/debian/install-dependencies.sh')],
        check=True,env=environment,timeout=900)
    subprocess.run([sys.executable,str(checker),'check'],check=True)


def wait_healthy(previous_session,timeout=1200):
    """Require a stable new native Central, independently of channel availability.

    An older dual-core machine can need about 14 minutes to reach it."""
    deadline=time.monotonic()+timeout
    candidate=None;since=None;seen_central=False;observed_at=None
    while time.monotonic()<deadline:
        healthy=False
        try:
            view=json.loads((DATA/'viewer-session.json').read_text());session=view['session_id']
            central=DATA/'system-info/central-visible'
            if candidate!=session:
                candidate=session;since=None;seen_central=False;observed_at=time.time()
            screen=central.read_text().split()[0]
            heartbeat_at=central.stat().st_mtime
            # A still-fresh Central marker may belong to the prior session.
            # Only a heartbeat written after observing this candidate can
            # establish its Central latch; later navigation remains allowed.
            fresh=observed_at<=heartbeat_at<=time.time()<heartbeat_at+3
            if fresh and screen=='1':seen_central=True
            healthy=(session!=previous_session and view.get('running',False) and seen_central and fresh)
        except (OSError,ValueError,KeyError,IndexError):pass
        if healthy:
            if since is None:since=time.monotonic()
            elif time.monotonic()-since>=5:return
        else:since=None
        time.sleep(1)
    raise RuntimeError('The updated firmware did not finish starting')


class Installer:
    def __init__(self,report):self.report=report

    def run(self,media,release):
        from desktop_updates import staging_lock,clean_incoming
        with staging_lock(WORK):
            self._run(media,release)
            clean_incoming(WORK)
            (WORK/'desktop-candidate.json').unlink(missing_ok=True)

    def _run(self,media,release):
        from usb_update_state import support_installing
        if support_installing():raise InvalidRelease('Wait for Local Channels support to finish installing')
        self.report('validating',1,'Validating OpenTiVo update')
        expected_identity=release.get('release_id')
        if not isinstance(expected_identity,str) or not re.fullmatch('[0-9a-f]{64}',expected_identity):
            raise InvalidRelease('Update confirmation has no release identity')
        try:previous_session=json.loads((DATA/'viewer-session.json').read_text())['session_id']
        except (OSError,ValueError,KeyError):previous_session=None
        current=installed()
        release=read_release(media,current,firmware=firmware(),progress=lambda p:self.report('validating',1+9*p,'Validating OpenTiVo update'))
        if release['release_id']!=expected_identity:raise InvalidRelease('The confirmed update changed; select it again')
        package=WORK/(release['release_id']+'-'+str(time.time_ns()))
        package.mkdir(parents=True,mode=0o700)
        local=package/'payload'
        if local.exists():
            # A failed copy can be retried without trusting its partial files.
            if local.resolve().parent!=package.resolve():raise InvalidRelease('Invalid update staging directory')
            shutil.rmtree(local)
        local.mkdir(mode=0o700)
        if shutil.disk_usage(package).free<release['bytes']+RESERVE:raise OSError('Insufficient space for the update')
        copied=0
        def progress(amount):
            nonlocal copied
            copied+=amount;self.report('copying',10+25*copied/max(1,release['bytes']),'Staging the verified update files')
        for row in release['files']:copy_verified(Path(media)/row['path'],local/row['path'],row,progress)
        for name in (RELEASE,SIGNATURE):shutil.copyfile(Path(media)/name,local/name)
        copied_release=read_release(local,current,firmware=firmware())
        if copied_release['release_id']!=expected_identity:raise InvalidRelease('The confirmed update changed while copying')
        # USB removal from this point cannot interrupt the update.
        self.report('preparing',36,'Preparing the updated firmware runtime')
        release_root=APP.parent/'.updates'/package.name
        release_root.mkdir(parents=True,mode=0o700,exist_ok=False)
        new_app=unpack_application(local/'application.tar.gz',release_root)
        marker=new_app/'.opentivo-release-id'
        marker.write_text(release['release_id']+'\n');marker.chmod(0o644)
        self.report('preparing',55,'Checking Linux base application libraries')
        prepare_dependencies(new_app)
        downloads=APP/'downloads'
        if downloads.exists():
            shutil.copytree(downloads,new_app/'downloads',dirs_exist_ok=True,symlinks=True,copy_function=os.link)
        self.report('preparing',60,'Preparing software and hardware adapters')
        journal={'phase':'prepared','release':release['version'],'release_id':release['release_id'],'app':str(new_app),'files':[]}
        backup=package/'backup';backup.mkdir(mode=0o700,exist_ok=True)
        replacements=[]
        updates=[]
        for row in release['files']:
            name=row['path']
            if name.startswith(('adapters/','toolchain/')):
                target=DATA/name
            elif name=='firmware-manifest.json':target=DATA/name
            elif name=='version.json':target=VERSION
            else:continue
            updates.append((local/name,target,name))
        for source,target in staged_units(new_app,package/'units'):
            updates.append((source,target,'unit/'+target.name))
        for index,(source,target,name) in enumerate(updates):
            pending,record=stage_replacement(source,target,name,package,index)
            replacements.append((pending,target))
            journal['files'].append(record)
        atomic_json(package/'transaction.json',journal,0o600)
        self.report('installing',75,'Installing OpenTiVo '+release['version'])
        migration=new_app/'tools/migrate_library_cache.py'
        if migration.is_file():
            try:
                result=subprocess.run([sys.executable,str(migration),str(APP/'tools/app_identity.py')],
                    capture_output=True,timeout=120,check=False)
                if result.returncode:print('OPENTIVO_CACHE_MIGRATION_DEFERRED',flush=True)
            except (OSError,subprocess.SubprocessError):print('OPENTIVO_CACHE_MIGRATION_DEFERRED',flush=True)
        try:
            journal['phase']='committing';atomic_json(package/'transaction.json',journal,0o600)
            exchange(APP,new_app)
            journal['exchanged']=True;sync_application_locations(new_app)
            atomic_json(package/'transaction.json',journal,0o600)
            for pending,target in replacements:replace_private(pending,target)
            self.report('finalizing',90,'Configuring startup services')
            subprocess.run(['systemctl','daemon-reload'],check=True)
            # Prepare the bundled offscreen app before the new runtime can
            # launch it. Older signed releases without that unit still work.
            if (UNIT_ROOT/'opentivo-youtube-prepare.service').is_file():
                subprocess.run(['systemctl','restart','opentivo-youtube-prepare.service'],check=True,timeout=180)
            os.sync()
            journal['phase']='restarting';atomic_json(package/'transaction.json',journal,0o600)
            self.report('restarting',97,'Starting the updated OpenTiVo runtime...')
            subprocess.run(['systemctl','restart','opente3-runtime.service'],check=True,timeout=90)
            wait_healthy(previous_session)
            journal['phase']='committed';atomic_json(package/'transaction.json',journal,0o600)
        except BaseException as original:
            try:
                if journal.get('exchanged'):exchange(APP,new_app);sync_application_locations(new_app)
                restore_files(journal,package)
                subprocess.run(['systemctl','daemon-reload'],check=True)
                journal['phase']='rolled-back';atomic_json(package/'transaction.json',journal,0o600)
                subprocess.run(['systemctl','restart','opente3-runtime.service'],check=False,timeout=90)
            except BaseException as recovery_error:
                journal['phase']='rollback-failed'
                try:atomic_json(package/'transaction.json',journal,0o600)
                except OSError:pass # The earlier committing journal remains retryable.
                raise RollbackIncomplete('The update failed and automatic recovery could not finish') from recovery_error
            raise original
        # Helpers adopt the new code only after the firmware has booted.
        audio_policy=APP/'tools/audio_output_policy.py'
        if audio_policy.is_file():
            try:subprocess.run([sys.executable,str(audio_policy),'--ensure-user-session'],check=True,timeout=25)
            except (OSError,subprocess.SubprocessError):print('OPENTIVO_AUDIO_POLICY_START_DEFERRED',flush=True)
        try:subprocess.run(['systemctl','try-restart','opentivo-hardware.service','opente3-library-cache.service'],check=False,timeout=30)
        except (OSError,subprocess.SubprocessError):
            # The new release has already booted and committed. A deferred
            # helper restart must not claim that the previous release was kept.
            print('OPENTIVO_USB_HELPER_RESTART_DEFERRED',flush=True)
        refresh_companions()
        self.report('complete',100,'OpenTiVo updated')


def recover_transactions():
    """Undo an interrupted commit before the TiVo service starts after boot."""
    for path in sorted(WORK.glob('*/transaction.json')):
        journal=json.loads(path.read_text())
        if journal.get('phase') not in ('prepared','committing','restarting','rollback-failed'):continue
        previous=Path(journal['app'])
        if not previous.resolve().is_relative_to((APP.parent/'.updates').resolve()):
            raise InvalidRelease('Invalid application rollback path')
        try:identity=(APP/'.opentivo-release-id').read_text().strip()
        except OSError:identity=None
        if identity==journal.get('release_id') and previous.is_dir():exchange(APP,previous)
        sync_application_locations(previous)
        restored_units=restore_files(journal,path.parent)
        # systemd may have loaded the interrupted release's unit definitions
        # before this service starts. Reload the restored files before READY.
        # If reload fails, leave the journal retryable on the next service run.
        if restored_units:subprocess.run(['systemctl','daemon-reload'],check=True)
        journal['phase']='rolled-back';atomic_json(path,journal,0o600)


class Monitor:
    def __init__(self):
        self.state={'phase':'idle','percent':0,'message':'','available':None}
        self.lock=threading.Lock();self.last_report=0;self.candidates={};self.cache={};self.owned_mounts={};self.worker=None
        from online_updates import Checker
        self.online=Checker(WORK)

    def report(self,phase,percent,message):
        with self.lock:
            now=time.monotonic()
            if phase==self.state.get('phase') and now-self.last_report<.25 and percent<100:return
            self.last_report=now
            self.state.update(phase=phase,percent=round(max(0,min(100,percent)),1),message=message)
            if active(self.state):self.state['available']=None
            self.publish()

    def publish(self):
        self.state['revision']=time.time_ns()
        atomic_json(ROOT/'state.json',self.state)

    def mounts(self):
        result=subprocess.run(['lsblk','-J','-p','-o','PATH,TYPE,TRAN,FSTYPE,LABEL,MAJ:MIN,MOUNTPOINTS'],capture_output=True,text=True,check=True,timeout=15)
        present=set();mounts=[]
        def walk(node,usb=False):
            usb=usb or node.get('tran')=='usb'
            if usb and node.get('fstype') in ('vfat','exfat','ext4','iso9660','ntfs','ntfs3') and str(node.get('label') or '').casefold()!='homeworkforprobation':
                device=node['path'];present.add(device)
                existing=[p for p in node.get('mountpoints') or [] if p]
                if existing:mounts.append(Path(existing[0]))
                else:
                    mount=ROOT/'media'/re.sub('[^0-9_]','_',node['maj:min'])
                    if device not in self.owned_mounts:
                        mount.mkdir(parents=True,exist_ok=True)
                        options='ro,nosuid,nodev,noexec'+(',noload' if node['fstype']=='ext4' else ',norecover' if node['fstype'].startswith('ntfs') else '')
                        made=subprocess.run(['mount','-o',options,device,str(mount)],capture_output=True,timeout=15)
                        if made.returncode:return
                        self.owned_mounts[device]=mount
                    mounts.append(self.owned_mounts[device])
            for child in node.get('children') or []:walk(child,usb)
        for node in json.loads(result.stdout)['blockdevices']:walk(node)
        for device,mount in list(self.owned_mounts.items()):
            if device not in present:
                subprocess.run(['umount',str(mount)],capture_output=True,timeout=10)
                self.owned_mounts.pop(device,None)
        return mounts

    def scan(self):
        from usb_update_manifest import version_key
        from desktop_updates import candidate_media
        current=installed();found={}
        media_roots=candidate_media(WORK)
        try:media_roots.extend(mount/'opente3' for mount in self.mounts())
        except (OSError,ValueError,KeyError,subprocess.SubprocessError) as error:
            print('OPENTIVO_USB_SCAN_DEFERRED '+type(error).__name__,flush=True)
        for media in media_roots:
            try:
                metadata=media/RELEASE
                key=(str(media),metadata.stat().st_mtime_ns,metadata.stat().st_size,version_key(current))
                cached=self.cache.get(key)
                if cached and time.monotonic()-cached[0]<60:release=cached[1]
                else:
                    release=read_release(media,current,firmware=firmware())
                    self.cache[key]=(time.monotonic(),release)
                found[release['release_id']]=(media,release)
            except (OSError,ValueError,KeyError,subprocess.SubprocessError):continue
        self.online.poll()
        online=self.online.candidate(current)
        if online:found[online['release_id']]=(None,online)
        self.candidates=found
        candidate=max((r for _,r in found.values()),key=version_key,default=None)
        public={k:candidate[k] for k in ('version','release_sequence','release_id')} if candidate else None
        if public and candidate.get('source')=='wifi':public['source']='wifi'
        with self.lock:
            self.state['available']=public
            if self.state['phase']=='complete':self.state['phase']='idle'
            self.publish()

    def request(self):
        marker=DATA/'usb-update-request'
        try:
            if marker.stat().st_size>128:marker.unlink();return
            identity=marker.read_text().strip();marker.unlink()
        except OSError:return
        candidate=self.candidates.get(identity)
        if not candidate:return
        def work():
            try:
                if candidate[1].get('source')=='wifi':
                    from online_updates import prepare
                    with prepare(candidate[1],installed(),firmware(),self.report,work=WORK) as verified:
                        Installer(self.report).run(*verified)
                else:Installer(self.report).run(*candidate)
            except Exception as error:
                from online_updates import OfferChanged,OfferUnavailable
                if isinstance(error,OfferChanged):
                    self.online.remember(error.release,error.etag)
                    message='The available WiFi update changed. Reopen WiFi Update to review the current release.'
                elif isinstance(error,OfferUnavailable):
                    self.online.invalidate()
                    message='That WiFi update is no longer available. Checking for the current release.'
                else:message=('Update failed and automatic recovery could not finish. Use the installer USB to recover.'
                         if isinstance(error,RollbackIncomplete) else
                         'Update failed. Your previous OpenTiVo installation has been kept.')
                self.report('failed',0,message)
                print('OPENTIVO_USB_UPDATE_FAILED '+type(error).__name__,flush=True)
        self.worker=threading.Thread(target=work,name='Verified software update',daemon=False);self.worker.start()

    def run(self):
        ROOT.mkdir(mode=0o755,exist_ok=True);ROOT.chmod(0o755);WORK.mkdir(mode=0o700,parents=True,exist_ok=True)
        with (WORK/'update.lock').open('w') as handle:
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            from online_updates import cleanup_downloads
            cleanup_downloads(WORK)
            recover_transactions()
            notify=os.environ.get('NOTIFY_SOCKET')
            if notify:
                import socket
                with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as ready:
                    ready.sendto(b'READY=1',('\0'+notify[1:]) if notify.startswith('@') else notify)
            while True:
                if self.worker and self.worker.is_alive():time.sleep(.5);continue
                if self.worker and self.state.get('phase')=='complete':
                    # The updater itself lives in the exchanged application.
                    # Adopt the newly installed monitor after its transaction
                    # and boot health checks have committed successfully.
                    os.execv(sys.executable,[sys.executable,'-u',str(APP/'tools/usb_updates.py')])
                try:self.scan();self.request()
                except (OSError,ValueError,KeyError,subprocess.SubprocessError) as error:
                    print('OPENTIVO_USB_SCAN_DEFERRED '+type(error).__name__,flush=True)
                time.sleep(3)


if __name__=='__main__':Monitor().run()
