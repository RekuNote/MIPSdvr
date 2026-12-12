from pathlib import Path,PurePosixPath
import tarfile,hashlib,json,io,shutil,subprocess,sys
root=Path(__file__).resolve().parent;p=root/'payload'
source_root=root/'runtime-source'
sys.path.insert(0,str(source_root/'project/tools'))
from nexus_adapter_check import validate as validate_nexus_adapter
validate_nexus_adapter(p/'adapters/libopente3-linux-nexus.so')
# Factory images are inputs, never a snapshot of a working device. Reject
# contaminated or uninspected seeds before changing versions or signing.
sys.path.insert(0,str(source_root/'project/packaging/debian'))
from factory_seed import validate_factory_seed
validate_factory_seed(p)
factory_manifest=json.loads((p/'factory-clean.json').read_text(encoding='utf-8'))
base=json.loads((p/'data-manifest.json').read_text(encoding='utf-8'))
runtime_seed=factory_manifest['runtime']
if any(base['runtime.ext4'].get(key)!=value for key,value in {
        'file':runtime_seed['file'],'sha256':runtime_seed['source_sha256'],
        'source_bytes':runtime_seed['source_bytes']}.items()):
    raise ValueError('Runtime deployment manifest differs from the inspected factory seed')
if base['runtime.ext4'].get('compressed_bytes',(p/runtime_seed['file']).stat().st_size)!=(p/runtime_seed['file']).stat().st_size:
    raise ValueError('Runtime deployment compressed size differs from the factory seed')
build=json.loads((p/'build.json').read_text(encoding='utf-8'))
build['source_snapshot_hashes']=build.get('source_snapshot_hashes',build['source_hashes'].copy())
build['source_hashes']={path.relative_to(source_root/'project').as_posix():hashlib.sha256(path.read_bytes()).hexdigest()
    for path in (source_root/'project').rglob('*')
    if path.is_file() and '__pycache__' not in path.parts and path.suffix!='.pyc'
    and path.relative_to(source_root/'project').as_posix() not in ('resources/version.json','vc140.pdb')}
fingerprint=hashlib.sha256()
for name,digest in sorted(build['source_hashes'].items()):fingerprint.update((name+' '+digest+'\n').encode())
# Installer-only repairs also need a distinct, reproducible release identity.
# Hash reviewed input files, never build output, caches or signing material.
build['installer_hashes']={path.relative_to(root).as_posix():hashlib.sha256(path.read_bytes()).hexdigest()
    for path in sorted((root/'installer').rglob('*'))
    if path.is_file() and '__pycache__' not in path.parts and path.suffix!='.pyc'}
tool_inputs=set()
for pattern in ('*.cs','*.xaml','*.csproj','*.ps1','app.manifest','prepare-payload.py','make-update-release.py'):
    tool_inputs.update(root.glob(pattern))
tool_inputs.update(path for path in (root/'assets').rglob('*') if path.is_file())
build['media_tool_hashes']={path.relative_to(root).as_posix():hashlib.sha256(path.read_bytes()).hexdigest()
    for path in sorted(tool_inputs) if path.is_file()}
# Personal Desktop generation must have a distinct identity when either the
# asset-free template, extractor tool or shared package validator changes.
build['desktop_generator_hashes']={path.relative_to(root).as_posix():hashlib.sha256(path.read_bytes()).hexdigest()
    for path in sorted((root/'desktop-bundle').rglob('*')) if path.is_file()}
desktop=root.parent/'desktop'
desktop_inputs=set()
for pattern in ('*.cs','*.xaml','*.csproj','app.manifest'):
    desktop_inputs.update(desktop.glob(pattern))
desktop_inputs.update((desktop/'PcLibraries').rglob('*.cs'))
desktop_inputs.update((desktop/'assets/icons').glob('*.svg'))
build['desktop_source_hashes']={'../desktop/'+path.relative_to(desktop).as_posix():hashlib.sha256(path.read_bytes()).hexdigest()
    for path in sorted(desktop_inputs) if path.is_file()}
for group in ('installer_hashes','media_tool_hashes','desktop_generator_hashes','desktop_source_hashes'):
    for name,digest in sorted(build[group].items()):fingerprint.update((name+' '+digest+'\n').encode())
for path in sorted((p/'adapters').glob('*')):
    if path.is_file():
        with path.open('rb') as handle:fingerprint.update(path.name.encode()+hashlib.file_digest(handle,'sha256').digest())
try:previous=json.loads((p/'version.json').read_text(encoding='utf-8'))
except (OSError,ValueError):previous={}
sequence=previous.get('release_sequence',0)+(previous.get('source_fingerprint')!=fingerprint.hexdigest())
# Separately signed test updates also consume a sequence. Keep the next
# factory release newer without modifying the existing published payload.
reservations=root/'release-sequence-reservations.json'
if reservations.is_file():
    issued=json.loads(reservations.read_text(encoding='utf-8'))['releases']
    highest=max((item['release_sequence'] for item in issued),default=0)
    if highest>previous.get('release_sequence',0):sequence=max(sequence,highest+1)
version={'version':'0.1.5+'+fingerprint.hexdigest()[:12],'source_fingerprint':fingerprint.hexdigest(),'release_sequence':max(1,sequence)}
build['version']=version['version']
for target in (p/'version.json',source_root/'project/resources/version.json'):
    target.write_text(json.dumps(version,indent=2)+'\n',encoding='utf-8',newline='\n')
snapshot=tarfile.open(root/'laptop-snapshot.tar.gz')
app=snapshot.extractfile('application.tar.gz')
seen=set()
def public_application_mode(info):
    # The source snapshot was captured from a private working directory.
    # Published application code must be readable/traversable by the runtime
    # account after a root-owned atomic update. No user data is in this tar.
    if info.isdir():info.mode=0o755
    elif info.isfile():info.mode=0o755 if info.mode&0o111 else 0o644
    return info
def ensure_application_parents(archive,name):
    # Old updaters inherit umask0077 for directories missing from the tar.
    # Emit every parent explicitly, including project itself and new folders.
    for parent in reversed(PurePosixPath(name).parents):
        parent=parent.as_posix()
        if parent=='.' or parent in seen:continue
        directory=tarfile.TarInfo(parent);directory.type=tarfile.DIRTYPE;directory.mode=0o755
        archive.addfile(directory);seen.add(parent)
# The nested application is already compressed. Stream it from the snapshot
# rather than retaining two complete compressed copies during preparation.
with app,tarfile.open(fileobj=app,mode='r|gz') as src,tarfile.open(p/'application.tar.gz','w:gz',compresslevel=1) as dst:
    for info in src:
        if info.name=='project/vc140.pdb':continue
        if not info.isfile() and not info.isdir() and not info.issym():continue
        name=info.name.rstrip('/')
        # Source overrides must not inherit a snapshot's stale bytecode,
        # especially for same-size edits whose archived mtime is unchanged.
        if '__pycache__' in PurePosixPath(name).parts or name.endswith('.pyc'):continue
        ensure_application_parents(dst,name)
        if info.isdir() and name in seen:continue
        data=src.extractfile(info).read() if info.isfile() else None
        override=source_root/info.name
        if info.isfile() and override.is_file():data=override.read_bytes();info.size=len(data)
        if info.name=='project/packaging/debian/settings.ini':data=data.replace(b'autoboot = false',b'autoboot = true');info.size=len(data)
        dst.addfile(public_application_mode(info),io.BytesIO(data) if data is not None else None)
        seen.add(info.name.rstrip('/'))
    for path in sorted((source_root/'project').rglob('*')):
        name=path.relative_to(source_root).as_posix()
        if name in seen or name=='project/vc140.pdb' or not path.is_file() or '__pycache__' in path.parts or path.suffix=='.pyc':continue
        ensure_application_parents(dst,name)
        data=path.read_bytes();info=tarfile.TarInfo(name);info.size=len(data);info.mode=0o755 if path.suffix=='.sh' else 0o644
        dst.addfile(info,io.BytesIO(data))
snapshot.close()
for name in ('install.sh','install-target.sh','install-dependencies.sh','preseed.cfg'):
    shutil.copyfile(source_root/'project/packaging/debian'/name,p/name)
shutil.copyfile(source_root/'project/tools/ensure_debian_sources.py',p/'ensure-debian-sources.py')
shutil.copyfile(root/'installer/black-boot.py',p/'black-boot.py')
# Start-up splash shown by Plymouth before the kiosk (black when absent).
if (root/'installer/boot-splash.png').is_file():shutil.copyfile(root/'installer/boot-splash.png',p/'boot-splash.png')
else:(p/'boot-splash.png').unlink(missing_ok=True)
# Public releases must never authorize anyone's SSH key (Release54).
(p/'opente3-client.pub').unlink(missing_ok=True)
# The preserved clean filesystem contains this exact original tivoapp. Current
# host application/adapters come from the live laptop snapshot, not that seed.
build['clean_runtime_seed']=base['runtime.ext4']
build['installer_features']=['UEFI amd64','whole USB or empty FAT32 partition','original TiVo SD live installer','five native progress stages','tivo account','autoboot default true','local SSH','boot-only splash']
build['firmware_first_run_setup']='Original Premiere SD setup screen, native field/keyboard and password masking; local connection controller; automatic handoff to TiVo Central'
build['first_run_adapter_sha256']=hashlib.sha256((p/'adapters/libopentivo-first-run.so').read_bytes()).hexdigest()
(p/'build.json').write_text(json.dumps(build,indent=2),newline='\n')
(p/'firmware-manifest.json').write_text(json.dumps({'tivoapp_sha256':build['tivoapp_sha256']},indent=2),newline='\n')
(p/'data-manifest.json').write_text(json.dumps({'runtime.ext4':base['runtime.ext4'],'premiere.vhd':{'file':'premiere.vhd.gz','sha256':build['vhd_sha256'],'source_bytes':base['premiere.vhd']['source_bytes']}},indent=2),newline='\n')
subprocess.run([sys.executable,str(root/'make-update-release.py')],check=True)
files=sorted(x for x in p.rglob('*') if x.is_file() and x.name!='SHA256SUMS')
lines=[]
for x in files:
    with x.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
    lines.append(digest+'  '+x.relative_to(p).as_posix())
(p/'SHA256SUMS').write_text('\n'.join(lines)+'\n',newline='\n')
print(json.dumps({'source_files':len(build['source_hashes']),'payload_files':len(files),'bytes':sum(x.stat().st_size for x in files),'snapshot_utc':build['snapshot_utc']}))
