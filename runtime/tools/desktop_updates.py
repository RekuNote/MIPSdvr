"""Stage authenticated Desktop uploads for the existing native updater."""
import contextlib,hashlib,json,os,shutil,stat,uuid,zipfile
from pathlib import Path
from usb_update_manifest import read_release,InvalidRelease,allowed_name,PUBLIC_KEY,RELEASE,SIGNATURE

WORK=Path('/var/cache/opentivo-update')
MAX_UPLOAD=1024**3
MAX_UNPACKED=3*1024**3
RESERVE=512*1024**2

def private(path):
    path=Path(path);path.mkdir(parents=True,mode=0o700,exist_ok=True)
    info=path.lstat()
    if not stat.S_ISDIR(info.st_mode) or path.is_symlink():raise InvalidRelease('Invalid update staging directory')
    if hasattr(os,'geteuid') and info.st_uid!=os.geteuid():raise InvalidRelease('Update staging ownership differs')
    path.chmod(0o700)
    return path

def atomic(path,value):
    pending=path.with_name(path.name+'.'+uuid.uuid4().hex+'.new')
    with pending.open('x',encoding='utf-8') as stream:
        json.dump(value,stream);stream.flush();os.fsync(stream.fileno())
    pending.chmod(0o600);os.replace(pending,path)

def unpack(archive,target):
    """Reject archive paths/links/bombs before creating any member files."""
    with zipfile.ZipFile(archive) as package:
        rows=package.infolist();seen=set();total=0
        if not 5<=len(rows)<=4098:raise InvalidRelease('Invalid update archive')
        for row in rows:
            name=row.filename;mode=row.external_attr>>16
            if (name.casefold() in seen or '\\' in name or row.is_dir() or
                name not in (RELEASE,SIGNATURE) and not allowed_name(name) or
                stat.S_IFMT(mode) not in (0,stat.S_IFREG) or row.flag_bits&1):
                raise InvalidRelease('Unsafe update archive member')
            seen.add(name.casefold());total+=row.file_size
            if row.file_size>2**31 or total>MAX_UNPACKED:raise InvalidRelease('Update archive is too large')
            if row.file_size>max(1,row.compress_size)*1000:raise InvalidRelease('Invalid update compression ratio')
        if not {RELEASE,SIGNATURE,'application.tar.gz','version.json','firmware-manifest.json'}<=seen:
            raise InvalidRelease('Update archive is incomplete')
        manifest=package.getinfo(RELEASE)
        if manifest.file_size>512*1024:raise InvalidRelease('Update manifest is too large')
        try:expected={row['path'].casefold() for row in json.loads(package.read(manifest))['files']}
        except (ValueError,KeyError,TypeError,AttributeError):raise InvalidRelease('Invalid update manifest') from None
        if seen!=expected|{RELEASE,SIGNATURE}:raise InvalidRelease('Update archive file list differs')
        if shutil.disk_usage(target.parent).free<total+RESERVE:raise OSError('Insufficient update staging space')
        target.mkdir(mode=0o700)
        for row in rows:
            destination=target/row.filename
            destination.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            with package.open(row) as source,destination.open('xb') as output:
                shutil.copyfileobj(source,output,1<<20);output.flush();os.fsync(output.fileno())
            destination.chmod(0o600)

@contextlib.contextmanager
def staging_lock(work=WORK):
    folder=private(work)
    with (folder/'desktop-staging.lock').open('a+b') as lock:
        if os.name=='posix':
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX)
        try:yield
        finally:
            if os.name=='posix':fcntl.flock(lock,fcntl.LOCK_UN)


def clean_incoming(work=WORK,keep=None):
    """Only root-owned upload scratch folders, serialized against installation."""
    incoming=Path(work)/'incoming'
    if not incoming.is_dir() or incoming.is_symlink():return
    for folder in incoming.iterdir():
        if folder==keep or not __import__('re').fullmatch('[0-9a-f]{32}',folder.name):continue
        info=folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or folder.is_symlink():continue
        if hasattr(os,'geteuid') and (info.st_uid!=os.geteuid() or info.st_mode&0o077):continue
        if folder.parent.resolve()!=incoming.resolve():continue
        shutil.rmtree(folder)


def stage(stream,length,current,firmware,*,work=WORK,public_key=PUBLIC_KEY,progress=None,can_publish=None):
    if type(length) is not int or not 0<length<=MAX_UPLOAD:raise InvalidRelease('Invalid update upload length')
    work=private(work);incoming=private(work/'incoming')
    folder=incoming/uuid.uuid4().hex;folder.mkdir(mode=0o700)
    archive=folder/'upload.zip';complete=False
    try:
        if shutil.disk_usage(folder).free<length+RESERVE:raise OSError('Insufficient update upload space')
        remaining=length
        with archive.open('xb') as output:
            while remaining:
                chunk=stream.read(min(1<<20,remaining))
                if not chunk:raise InvalidRelease('Update upload was interrupted')
                output.write(chunk);remaining-=len(chunk)
                if progress:progress(length-remaining,length)
            output.flush();os.fsync(output.fileno())
        media=folder/'payload';unpack(archive,media)
        release=read_release(media,current,public_key=public_key,firmware=firmware)
        with staging_lock(work):
            if can_publish is not None and not can_publish():raise InvalidRelease('Another update started during upload')
            # Only a complete signature/hash-verified copy can be discovered by
            # the updater. Uploading never requests installation or confirmation.
            atomic(work/'desktop-candidate.json',{'path':str(media),'release_id':release['release_id']})
            complete=True
            clean_incoming(work,keep=folder)
        return {key:release[key] for key in ('version','release_sequence','release_id','bytes')}
    finally:
        # The archive is an owned upload scratch file, never user media.
        if archive.exists():archive.unlink()
        if not complete and folder.parent==incoming:shutil.rmtree(folder)

def candidate_media(work=WORK):
    """Return only an owned private incoming payload; verify release separately."""
    work=Path(work);marker=work/'desktop-candidate.json'
    try:
        info=marker.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size>4096:return []
        if hasattr(os,'geteuid') and (info.st_uid!=os.geteuid() or info.st_mode&0o077):return []
        value=json.loads(marker.read_text());path=Path(value['path'])
        root=(work/'incoming').resolve()
        if not path.is_absolute() or path.is_symlink() or path.name!='payload' or path.parent.parent.resolve()!=root:return []
        for item in (path,path.parent,work/'incoming',work):
            status=item.lstat()
            if not stat.S_ISDIR(status.st_mode) or item.is_symlink():return []
            if hasattr(os,'geteuid') and status.st_mode&0o077:return []
            if hasattr(os,'geteuid') and status.st_uid!=os.geteuid():return []
        return [path]
    except (OSError,ValueError,KeyError,TypeError):return []
