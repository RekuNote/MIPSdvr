"""Authenticate and order MIPSdvr USB software releases before offering one."""
import hashlib,json,os,re,stat,subprocess,tempfile
from pathlib import Path,PurePosixPath

SCHEMA=1
MAX_MANIFEST=512*1024
PUBLIC_KEY=Path(__file__).resolve().parents[1]/'resources/update-public-key.pem'
RELEASE='update-release.json'
SIGNATURE='update-release.sig'
REQUIRED={'application.tar.gz','version.json','firmware-manifest.json'}
SINGLE_FILES=REQUIRED


class InvalidRelease(ValueError):pass


def version_key(metadata):
    match=re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:\+[0-9A-Za-z.-]+)?',str(metadata.get('version','')))
    sequence=metadata.get('release_sequence',0)
    if not match or type(sequence) is not int or not 0<=sequence<2**63:raise InvalidRelease('Invalid release version')
    return (*map(int,match.groups()),sequence)


def newer(candidate,installed):
    return version_key(candidate)>version_key(installed)


def allowed_name(name):
    if not isinstance(name,str) or '\\' in name or ':' in name or '\0' in name:return False
    path=PurePosixPath(name)
    if path.is_absolute() or not path.parts or any(p in ('','.','..') for p in name.split('/')):return False
    return name in SINGLE_FILES or path.parts[0] in ('adapters','toolchain') and len(path.parts)>1


def regular_file(root,name):
    path=Path(root)
    for part in PurePosixPath(name).parts:
        path=path/part
        if path.is_symlink():raise InvalidRelease('Update files must not be symbolic links')
    mode=path.stat().st_mode
    if not stat.S_ISREG(mode):raise InvalidRelease('Update contains a non-regular file')
    return path


def small_file(root,name,limit):
    path=regular_file(root,name)
    if path.stat().st_size>limit:raise InvalidRelease('Update metadata is too large')
    return path.read_bytes()


def verify_signature(media,public_key=PUBLIC_KEY,*,raw=None):
    manifest=small_file(media,RELEASE,MAX_MANIFEST) if raw is None else raw
    signature=small_file(media,SIGNATURE,4096)
    # Verify the exact bytes parsed by read_release, rather than reopening
    # a removable file that could change between parsing and verification.
    with tempfile.TemporaryDirectory(prefix='opentivo-signature-') as folder:
        checked=Path(folder)/RELEASE;checked.write_bytes(manifest)
        signed=Path(folder)/SIGNATURE;signed.write_bytes(signature)
        result=subprocess.run(['openssl','pkeyutl','-verify','-pubin','-inkey',str(public_key),
            '-rawin','-in',str(checked),'-sigfile',str(signed)],capture_output=True,timeout=15)
    if result.returncode:raise InvalidRelease('Update signature is not trusted')


def read_release(media,installed,*,public_key=PUBLIC_KEY,firmware=None,verify_files=True,progress=None):
    raw=small_file(media,RELEASE,MAX_MANIFEST)
    try:release=json.loads(raw)
    except (ValueError,UnicodeError):raise InvalidRelease('Invalid update manifest') from None
    if not isinstance(release,dict) or release.get('schema')!=SCHEMA or release.get('architecture')!='x86_64':
        raise InvalidRelease('Unsupported update format')
    minimum=release.get('minimum_updater',1)
    if type(minimum) is not int or minimum<1 or minimum>SCHEMA:raise InvalidRelease('A newer updater is required')
    if not newer(release,installed):raise InvalidRelease('Update is not newer than the installed version')
    if version_key(release)[-1]<=0:raise InvalidRelease('Release has no build sequence')
    if firmware and release.get('firmware_sha256')!=firmware:raise InvalidRelease('Update uses different firmware')
    verify_signature(media,public_key,raw=raw)
    rows=release.get('files')
    if not isinstance(rows,list) or not 3<=len(rows)<=4096:raise InvalidRelease('Invalid update file list')
    seen=set();total=0
    for row in rows:
        if not isinstance(row,dict):raise InvalidRelease('Invalid file record')
        name=row.get('path')
        if not allowed_name(name) or name in seen:raise InvalidRelease('Unsafe or duplicate update path')
        seen.add(name)
        if not re.fullmatch('[0-9a-f]{64}',str(row.get('sha256',''))):raise InvalidRelease('Invalid checksum')
        size=row.get('size')
        if type(size) is not int or not 0<=size<=2**31:raise InvalidRelease('Invalid file size')
        total+=size
    if total>3*2**30 or not REQUIRED<=seen:raise InvalidRelease('Update is incomplete or too large')
    if verify_files:
        checked=0
        for row in rows:
            path=regular_file(media,row['path'])
            if path.stat().st_size!=row['size']:raise InvalidRelease('Update file size mismatch')
            digest=hashlib.sha256()
            with path.open('rb') as stream:
                while chunk:=stream.read(1<<20):
                    digest.update(chunk);checked+=len(chunk)
                    if progress:progress(checked/max(1,total))
            if digest.hexdigest()!=row['sha256']:raise InvalidRelease('Update checksum mismatch')
        version=json.loads(small_file(media,'version.json',4096))
        if version_key(version)!=version_key(release) or version['version']!=release['version']:
            raise InvalidRelease('Version metadata does not match the release')
        package_firmware=json.loads(small_file(media,'firmware-manifest.json',4096)).get('tivoapp_sha256')
        if package_firmware!=release.get('firmware_sha256'):raise InvalidRelease('Firmware manifest mismatch')
    return {**release,'release_id':hashlib.sha256(raw).hexdigest(),'bytes':total}
