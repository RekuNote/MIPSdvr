"""Assemble a factory release from reviewed source and a verified prior seed.

The payload directory must contain an independently inspected factory image,
never an image or database copied from a running DVR. The private signing key
is an explicit input outside this directory and is never archived.
"""
import argparse,hashlib,io,json,os,re,subprocess,sys,tarfile,tempfile
from pathlib import Path,PurePosixPath

def digest(path):
    with path.open('rb') as source:return hashlib.file_digest(source,'sha256').hexdigest()

def assemble(source,payload,key,sequence):
    sys.path.insert(0,str(source/'runtime/packaging/debian'))
    sys.path.insert(0,str(source/'runtime/tools'))
    from factory_seed import validate_factory_seed
    from channel_number_activation import SUPPORTED_ADAPTERS,FEATURE_SIGNATURE
    adapter=payload/'adapters/libopente3-linux-user.so'
    if digest(adapter) not in SUPPORTED_ADAPTERS or FEATURE_SIGNATURE not in adapter.read_bytes():
        raise ValueError('The release adapter must pass channel-number validation before packaging')
    factory=validate_factory_seed(payload)
    if not key.is_file() or key.resolve().is_relative_to(payload.resolve()):raise ValueError('Keep the private signing key outside the public payload')
    source_files={}
    for folder in ('tools','native','packaging/debian'):
        for path in sorted((source/'runtime'/folder).rglob('*')):
            relative=path.relative_to(source/'runtime').as_posix()
            if path.is_file() and not path.is_symlink() and not any(part in ('__pycache__','.git','bin','obj') for part in path.parts):
                if path.suffix in ('.py','.c','.h','.sh','.js','.html','.css','.svg','.tcl','.lua','.desktop','.service','.timer'):
                    source_files['project/'+relative]=path
    public_key=source/'runtime/resources/update-public-key.pem'
    if not public_key.is_file():raise ValueError('The release public verification key is missing')
    source_files['project/resources/update-public-key.pem']=public_key
    forbidden=re.compile(r'(^|/)(?:\.git|\.ssh|private|sessions|android-data|channels|recordings)(/|$)|(?:^|/)(?:host|registry|watchlist|tokens|clients|credentials|sources|channels|settings)\.json$|(?:private|signing).*\.pem$|\.TVLIST$',re.I)
    archive_path=payload/'application.tar.gz';pending=payload/'.application.new.tar.gz';seen=set()
    try:
        with tarfile.open(archive_path,'r:gz') as previous,tarfile.open(pending,'w:gz',compresslevel=1) as archive:
            def add(name,body,executable=False):
                if forbidden.search(name):raise ValueError('Private state cannot be published: '+name)
                for parent in reversed(PurePosixPath(name).parents):
                    if str(parent)=='.' or str(parent) in seen:continue
                    info=tarfile.TarInfo(str(parent));info.type=tarfile.DIRTYPE;info.mode=0o755;archive.addfile(info);seen.add(str(parent))
                info=tarfile.TarInfo(name);info.size=len(body);info.mode=0o755 if executable else 0o644
                archive.addfile(info,io.BytesIO(body));seen.add(name)
            for info in previous:
                name=info.name.rstrip('/')
                if info.isdir():continue
                if any(part in ('.git','.ssh','__pycache__') for part in PurePosixPath(name).parts):continue
                # Historical snapshots accidentally acquired import-time
                # caches below research/usermode. Only this static helper is
                # a legitimate research-tree application release input.
                if name.startswith('project/research/') and name!='project/research/brf/boot/bin/busybox':continue
                if not info.isfile() or '..' in PurePosixPath(name).parts or name.startswith('/'):raise ValueError('Unsafe application member')
                if name.endswith(('.pyc','.pdb')):continue
                path=source_files.get(name)
                add(name,path.read_bytes() if path else previous.extractfile(info).read(),bool(info.mode&0o111))
            for name,path in source_files.items():
                if name not in seen:add(name,path.read_bytes(),path.suffix=='.sh')
        os.replace(pending,archive_path)
    finally:pending.unlink(missing_ok=True)
    old=json.loads((payload/'build.json').read_text())
    hashes={name.removeprefix('project/'):digest(path) for name,path in source_files.items()}
    code_hashes={str(path.relative_to(source)).replace('\\','/'):digest(path) for directory in ('desktop','media-creation-tool')
        for path in (source/directory).rglob('*') if path.is_file() and not any(p in ('payload','desktop-bundle','bin','obj','assets','tests') for p in path.relative_to(source/directory).parts)
        and path.suffix in ('.cs','.xaml','.csproj','.ps1','.py','.manifest')}
    for path in sorted((payload/'adapters').iterdir()):
        if path.is_file():hashes['adapters/'+path.name]=digest(path)
    for path in sorted((source/'media-creation-tool/desktop-bundle').rglob('*')):
        if path.is_file():code_hashes['desktop-bundle/'+path.relative_to(source/'media-creation-tool/desktop-bundle').as_posix()]=digest(path)
    fingerprint=hashlib.sha256(json.dumps({'runtime':hashes,'desktop_and_mct':code_hashes},sort_keys=True,separators=(',',':')).encode()).hexdigest()
    version={'version':'0.1.5+'+fingerprint[:12],'source_fingerprint':fingerprint,'release_sequence':sequence}
    # No host paths, device identifiers, accounts or runtime configuration in metadata.
    build={name:old[name] for name in ('vhd_sha256','tivoapp_sha256')}
    build.update(version=version['version'],source_hashes=hashes,build_input_hashes=code_hashes,
        factory_only=True,personal_configuration_included=False,channels_included=False,credentials_included=False)
    (payload/'version.json').write_text(json.dumps(version,indent=2)+'\n')
    (payload/'build.json').write_text(json.dumps(build,indent=2)+'\n')
    # Replace the application version record after calculating its code identity.
    with tarfile.open(archive_path,'r:gz') as previous,tarfile.open(pending,'w:gz',compresslevel=1) as archive:
        for info in previous:
            body=previous.extractfile(info).read() if info.isfile() else None
            if info.name=='project/resources/version.json':body=(payload/'version.json').read_bytes();info.size=len(body)
            archive.addfile(info,io.BytesIO(body) if body is not None else None)
    os.replace(pending,archive_path)
    for name in ('install.sh','install-target.sh','install-dependencies.sh','preseed.cfg'):
        path=source/'runtime/packaging/debian'/name
        if path.exists():(payload/name).write_bytes(path.read_bytes())
    for relative in ('opente3-client.pub','payload-files.json'):(payload/relative).unlink(missing_ok=True)
    from importlib.machinery import SourceFileLoader
    update=SourceFileLoader('release_update_manifest',str(source/'runtime/tools/usb_update_manifest.py')).load_module()
    files=[dict(path=p.relative_to(payload).as_posix(),size=p.stat().st_size,sha256=digest(p)) for p in sorted(payload.rglob('*')) if p.is_file() and update.allowed_name(p.relative_to(payload).as_posix())]
    release=dict(schema=1,architecture='x86_64',minimum_updater=1,version=version['version'],release_sequence=sequence,firmware_sha256=build['tivoapp_sha256'],files=files)
    (payload/'update-release.json').write_text(json.dumps(release,sort_keys=True,separators=(',',':'))+'\n')
    subprocess.run(['openssl','pkeyutl','-sign','-inkey',str(key),'-rawin','-in',str(payload/'update-release.json'),'-out',str(payload/'update-release.sig')],check=True,capture_output=True)
    subprocess.run(['openssl','pkeyutl','-verify','-pubin','-inkey',str(public_key),'-rawin','-in',str(payload/'update-release.json'),'-sigfile',str(payload/'update-release.sig')],check=True,capture_output=True)
    files=[p for p in sorted(payload.rglob('*')) if p.is_file() and p.name!='SHA256SUMS']
    (payload/'SHA256SUMS').write_text(''.join(digest(p)+'  '+p.relative_to(payload).as_posix()+'\n' for p in files))
    return {'version':version,'factory_seed':factory,'application_files':len(seen),'payload_files':len(files),'public_key_sha256':digest(public_key)}

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--source',type=Path,required=True);parser.add_argument('--payload',type=Path,required=True);parser.add_argument('--key',type=Path,required=True);parser.add_argument('--sequence',type=int,required=True);args=parser.parse_args()
    if args.sequence<61:raise ValueError('Use a new release sequence')
    print(json.dumps(assemble(args.source,args.payload,args.key,args.sequence),indent=2))
