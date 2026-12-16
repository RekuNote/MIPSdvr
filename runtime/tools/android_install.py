"""Install the inspected private APK through our verified Android container.

Waydroid's IPlatform install can return zero without installing on this ATV
build. Direct PackageManager installation was verified against its actual
installed base APK. No security policy or container privilege is changed.
"""
import ast,hashlib,os,re,stat,subprocess,uuid
from pathlib import Path

MAX_APK_BYTES=2*1024**3
PROC=Path('/proc')
HELPER=Path('/usr/lib/waydroid/tools/helpers/lxc.py')

def _guard(runtime):
    state=runtime.session_state()
    if not state:raise RuntimeError('An owned Android session is required')
    owner=(state['pid'],state['start']);container=tuple(state.get('container',()))
    if (len(container)!=2 or type(container[0]) is not int or container[0]<=0 or
        not isinstance(container[1],str) or not container[1]):
        raise RuntimeError('Owned Android container identity is unavailable')
    def owned():
        if runtime.owned_session_token()!=owner or runtime.container_identity()!=container:
            raise RuntimeError('Owned Android container changed')
    owned()
    if runtime.container_state()!='RUNNING':raise RuntimeError('Android must be running before installation')
    return container,owned

def _mapped_root(pid,name):
    with (PROC/str(pid)/name).open() as source:lines=source.read(16384).splitlines()
    for line in lines:
        inside,outside,length=map(int,line.split())
        if inside==0 and length>0:return outside
    raise RuntimeError('Android root identity is unavailable')

def _environment(root_fd):
    # Match the installed helper's literal environment without importing or
    # executing its Python, then overlay only generated Android classpaths.
    with HELPER.open(encoding='utf-8') as source:raw=source.read(262145)
    if len(raw)>262144:raise RuntimeError('Android environment source exceeds limit')
    tree=ast.parse(raw)
    entries=[node.value for node in tree.body if isinstance(node,ast.Assign) and
        any(isinstance(target,ast.Name) and target.id=='ANDROID_ENV' for target in node.targets)]
    if len(entries)!=1:raise RuntimeError('Android environment is unavailable')
    values=ast.literal_eval(entries[0])
    if not isinstance(values,dict) or len(values)>40:raise RuntimeError('Invalid Android environment')
    descriptors=[]
    try:
        current=root_fd;flags=os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC|os.O_NOFOLLOW
        for component in ('data','system','environ'):
            current=os.open(component,flags,dir_fd=current);descriptors.append(current)
        descriptor=os.open('classpath',os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=current)
        with os.fdopen(descriptor,'r',encoding='utf-8') as source:
            info=os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size>65536:raise RuntimeError('Invalid Android classpath')
            generated=source.read(65537)
            if len(generated)>65536:raise RuntimeError('Android classpath exceeds limit')
        for line in generated.splitlines():
            parts=line.split(' ',2)
            if len(parts)==3 and parts[0]=='export' and parts[1] in (
                'BOOTCLASSPATH','DEX2OATBOOTCLASSPATH','SYSTEMSERVERCLASSPATH','STANDALONE_SYSTEMSERVER_JARS'):
                values[parts[1]]=parts[2]
    except FileNotFoundError:pass
    finally:
        for descriptor in reversed(descriptors):os.close(descriptor)
    options=[]
    for key,value in sorted(values.items()):
        if (not isinstance(key,str) or not re.fullmatch('[A-Za-z_][A-Za-z0-9_]*',key) or
            not isinstance(value,str) or len(value)>4096 or any(c in value for c in '\0\r\n')):
            raise RuntimeError('Invalid Android environment value')
        options.extend(('--set-var',key+'='+value))
    return options

def _pm_result(result):
    if result.returncode==0 and re.fullmatch(r'\s*Success\s*',result.stdout):return 'Success\n'
    # Raw Android output can include private paths or application content.
    # Expose only its fixed symbolic installer failure, when present.
    match=re.search(r'\b(INSTALL_(?:FAILED|PARSE_FAILED)_[A-Z0-9_]{1,100})\b',result.stdout+'\n'+result.stderr)
    raise RuntimeError('Android package installation failed'+(': '+match[1] if match else ''))


def uninstall(package,*,timeout=60):
    """Remove a registry-confirmed app for Android user0 through the owned PM."""
    if os.geteuid()!=0:raise RuntimeError('Android removal requires the system helper')
    from android_apps import PACKAGE
    if not isinstance(package,str) or not PACKAGE.fullmatch(package):raise ValueError('Invalid Android application')
    import android_runtime as runtime
    container,owned=_guard(runtime)
    descriptor=os.open(PROC/str(container[0])/'root',os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        owned();environment=_environment(descriptor);owned()
        command=['lxc-attach','-P',str(runtime.LXC),'-n','waydroid','--clear-env',*environment,
                 '--','/system/bin/pm','uninstall','--user','0',package]
        result=subprocess.run(command,capture_output=True,text=True,timeout=min(60,max(.1,timeout)))
        owned()
        if result.returncode==0 and re.fullmatch(r'\s*Success\s*',result.stdout):return 'Success\n'
        match=re.search(r'\b(DELETE_FAILED_[A-Z0-9_]{1,100})\b',result.stdout+'\n'+result.stderr)
        raise RuntimeError('Android package removal failed'+(': '+match[1] if match else ''))
    finally:os.close(descriptor)

def install(apk,*,timeout=180):
    if os.geteuid()!=0:raise RuntimeError('Android installation requires the system helper')
    import android_runtime as runtime
    container,owned=_guard(runtime);pid=container[0]
    uid=_mapped_root(pid,'uid_map');gid=_mapped_root(pid,'gid_map')
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC;nofollow=flags|os.O_NOFOLLOW
    descriptors=[];stage=None;stage_fd=None;file_identity=None
    try:
        # Only this procfs link is followed, after checking init PID/start.
        # All later paths stay relative to held, non-symlink directory FDs.
        root_fd=os.open(PROC/str(pid)/'root',flags);descriptors.append(root_fd);owned()
        environment=_environment(root_fd);owned()
        current=root_fd
        for component in ('data','local','tmp'):
            current=os.open(component,nofollow,dir_fd=current);descriptors.append(current)
        tmp_fd=current;stage='opentivo-install-'+uuid.uuid4().hex
        os.mkdir(stage,mode=0o700,dir_fd=tmp_fd)
        stage_fd=os.open(stage,nofollow,dir_fd=tmp_fd);descriptors.append(stage_fd)
        os.fchown(stage_fd,uid,gid);os.fchmod(stage_fd,0o700);stage_identity=os.fstat(stage_fd)
        if (stage_identity.st_uid,stage_identity.st_gid)!=(uid,gid):raise RuntimeError('Android staging ownership changed')
        source_fd=os.open(apk,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(source_fd,'rb') as source:
            before=os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode) or not 0<before.st_size<=MAX_APK_BYTES:
                raise ValueError('Choose a regular APK of 2 GiB or less')
            expected=hashlib.file_digest(source,'sha256').hexdigest();source.seek(0)
            file_fd=os.open('package.apk',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=stage_fd)
            with os.fdopen(file_fd,'wb') as output:
                file_identity=os.fstat(output.fileno());checksum=hashlib.sha256();total=0
                while block:=source.read(1024*1024):
                    total+=len(block)
                    if total>MAX_APK_BYTES:raise ValueError('Android APK exceeds size limit')
                    output.write(block);checksum.update(block)
                output.flush();os.fsync(output.fileno());os.fchown(output.fileno(),uid,gid);os.fchmod(output.fileno(),0o400)
                file_identity=os.fstat(output.fileno())
            if total!=before.st_size or checksum.hexdigest()!=expected:raise ValueError('Android APK changed while staging')
        owned()
        entry=os.stat(stage,dir_fd=tmp_fd,follow_symlinks=False)
        if (entry.st_dev,entry.st_ino)!=(stage_identity.st_dev,stage_identity.st_ino):raise RuntimeError('Android staging directory changed')
        entry=os.stat('package.apk',dir_fd=stage_fd,follow_symlinks=False)
        if ((entry.st_dev,entry.st_ino)!=(file_identity.st_dev,file_identity.st_ino) or
            (entry.st_uid,entry.st_gid)!=(uid,gid) or not stat.S_ISREG(entry.st_mode)):
            raise RuntimeError('Android staged APK changed')
        argv=['lxc-attach','-P',str(runtime.LXC),'-n','waydroid','--clear-env',*environment,
            '--','/system/bin/pm','install','-r','/data/local/tmp/'+stage+'/package.apk']
        result=subprocess.run(argv,capture_output=True,text=True,timeout=min(60,max(.1,timeout)))
        owned()
        # Controller independently verifies Android's installed base APK SHA
        # before it publishes the registry row or consumes the confirmed input.
        return _pm_result(result)
    finally:
        if stage_fd is not None:
            try:
                present=os.stat('package.apk',dir_fd=stage_fd,follow_symlinks=False)
                if file_identity and (present.st_dev,present.st_ino)==(file_identity.st_dev,file_identity.st_ino):
                    os.unlink('package.apk',dir_fd=stage_fd)
            except FileNotFoundError:pass
        if stage is not None:
            try:
                present=os.stat(stage,dir_fd=tmp_fd,follow_symlinks=False)
                if stage_fd is not None:
                    held=os.fstat(stage_fd)
                    if (present.st_dev,present.st_ino)==(held.st_dev,held.st_ino):os.rmdir(stage,dir_fd=tmp_fd)
            except OSError:pass
        for descriptor in reversed(descriptors):os.close(descriptor)
