"""Install the exact supplied YouTube package and a private offscreen adapter.

The .deb's maintainer scripts are never executed. Original TiVo resources are
not involved. This root-only preparer is repeatable and keeps the user profile.
"""
import hashlib,io,json,os,re,shutil,struct,tarfile
from pathlib import Path

APP=Path(__file__).resolve().parents[1]
PACKAGE=APP/'resources/YouTube.TV-3.0.1-x64.deb'
PACKAGE_SHA256='d83c2e3de8826b476e04082a443a5401a61e59a03314fc4052b5300a8a00266b'
INSTALL=Path('/opt/opente3/youtube')

def asar_read(blob):
    if len(blob)<16:raise ValueError('Truncated application archive')
    header_size=struct.unpack_from('<I',blob,12)[0]
    header=json.loads(blob[16:16+header_size]);base=8+struct.unpack_from('<I',blob,4)[0]
    files={}
    def walk(node,prefix=''):
        for name,row in node.get('files',{}).items():
            path=prefix+name
            if 'files' in row:walk(row,path+'/');continue
            if row.get('unpacked') or 'link' in row:raise ValueError('Unsupported application archive entry')
            start=base+int(row['offset']);end=start+int(row['size'])
            if not base<=start<=end<=len(blob):raise ValueError('Application archive entry escaped')
            files[path]=blob[start:end]
    walk(header);return files

def asar_write(files):
    header={'files':{}};payload=[];offset=0
    for name,value in files.items():
        node=header
        parts=name.split('/')
        for part in parts[:-1]:node=node['files'].setdefault(part,{'files':{}})
        node['files'][parts[-1]]={'size':len(value),'offset':str(offset)}
        payload.append(value);offset+=len(value)
    raw=json.dumps(header,separators=(',',':'),ensure_ascii=False).encode()
    # Chromium Pickle: outer uint32 (header pickle length), then string pickle.
    padded=(len(raw)+3)&~3
    return struct.pack('<IIII',4,8+padded,4+padded,len(raw))+raw+b'\0'*(padded-len(raw))+b''.join(payload)

def fingerprint():
    adapter=(APP/'tools/youtube_offscreen.js').read_bytes()
    return hashlib.sha256(adapter+Path(__file__).read_bytes()+PACKAGE_SHA256.encode()).hexdigest()

def available(root=INSTALL):
    try:
        state=json.loads((root/'prepared.json').read_text())
        return (state.get('package_sha256')==PACKAGE_SHA256 and
                state.get('adapter_sha256')==fingerprint() and
                (root/'youtube-tv').is_file() and (root/'resources/app.asar').is_file())
    except (OSError,ValueError):return False

def extract(package,destination):
    with package.open('rb') as stream:
        if stream.read(8)!=b'!<arch>\n':raise ValueError('Not a Debian package')
        while header:=stream.read(60):
            if len(header)!=60 or header[58:60]!=b'`\n':raise ValueError('Invalid package member')
            name=header[:16].decode('ascii').strip().rstrip('/');size=int(header[48:58])
            if not 0<=size<=200*1024*1024:raise ValueError('Package member is too large')
            blob=stream.read(size);stream.read(size%2)
            if not name.startswith('data.tar'):continue
            total=0
            with tarfile.open(fileobj=io.BytesIO(blob)) as archive:
                for member in archive:
                    parts=Path(member.name).parts
                    if parts==('usr','share','icons','hicolor','512x512','apps','youtube-tv.png'):
                        if not member.isfile() or not 8<=member.size<=1024*1024:
                            raise ValueError('Invalid supplied YouTube icon')
                        pixels=archive.extractfile(member).read()
                        if not pixels.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError('Invalid supplied YouTube image')
                        (destination/'youtube.png').write_bytes(pixels)
                        continue
                    if len(parts)<3 or parts[:2]!=('opt','YouTube TV'):continue
                    if '..' in parts or member.name.startswith('/') or not (member.isdir() or member.isfile()):
                        raise ValueError('Unsafe application package entry')
                    target=destination.joinpath(*parts[2:])
                    if member.isdir():target.mkdir(parents=True,exist_ok=True);continue
                    total+=member.size
                    if total>500*1024*1024:raise ValueError('Application package exceeds limit')
                    target.parent.mkdir(parents=True,exist_ok=True)
                    with archive.extractfile(member) as source,target.open('xb') as output:shutil.copyfileobj(source,output)
                    target.chmod(0o755 if member.mode&0o111 else 0o644)
            return
    raise ValueError('Package data is missing')

def install(package=PACKAGE,root=INSTALL):
    package=Path(package);root=Path(root)
    if available(root):return False
    if not package.is_file():return False  # Older installations have no app.
    with package.open('rb') as stream:
        if hashlib.file_digest(stream,'sha256').hexdigest()!=PACKAGE_SHA256:
            raise ValueError('YouTube package checksum mismatch')
    if root.is_symlink():raise ValueError('Application target cannot be a link')
    root.parent.mkdir(parents=True,exist_ok=True)
    stage=root.with_name('.youtube-prepare-'+str(os.getpid()))
    stage.mkdir(mode=0o755)
    try:
        extract(package,stage)
        archive=stage/'resources/app.asar';files=asar_read(archive.read_bytes())
        main=files['main.js'].decode('utf-8')
        if main.count('yield this.checkUpdates();')!=1:raise ValueError('Unexpected YouTube main entry')
        main='require("./opentivo.js").install();\n'+main.replace('yield this.checkUpdates();','yield Promise.resolve();')
        files['main.js']=main.encode('utf-8');files['opentivo.js']=(APP/'tools/youtube_offscreen.js').read_bytes()
        renderer='renderers/main/main.renderer.js';text=files[renderer].decode('utf-8')
        if text.count('setResEmulator(emuWidth = 7680, emuHeight = 4320)')!=1:
            raise ValueError('Unexpected YouTube renderer')
        if text.count('new electron_1.BrowserWindow(')!=1:raise ValueError('Unexpected YouTube window factory')
        text=text.replace('new electron_1.BrowserWindow(','new (require("../../opentivo.js").Window)(')
        # The desktop wrapper emulates an 8K display using fractional DIP
        # viewport dimensions. The host already owns the exact TV viewport;
        # applying that desktop emulation to an offscreen surface makes it 1px.
        text,count=re.subn(r'this\.window\.webContents\.enableDeviceEmulation\(\{.*?\}\);',
                          '/* MIPSdvr owns the full TV viewport. */',text,flags=re.S)
        if count!=1:raise ValueError('Unexpected YouTube display emulation')
        files[renderer]=text.replace('setResEmulator(emuWidth = 7680, emuHeight = 4320)',
                                    'setResEmulator(emuWidth = 1280, emuHeight = 720)').encode('utf-8')
        archive.write_bytes(asar_write(files))
        defaults=stage/'resources/data/persistence.placeholder.json'
        value=json.loads(defaults.read_text());value.setdefault('DIAL',{})['enabled']=False
        defaults.write_text(json.dumps(value),encoding='utf-8')
        if os.geteuid()==0:
            sandbox=stage/'chrome-sandbox';os.chown(sandbox,0,0);sandbox.chmod(0o4755)
        (stage/'prepared.json').write_text(json.dumps({'package_sha256':PACKAGE_SHA256,'adapter_sha256':fingerprint()}))
        old=root.with_name('.youtube-previous')
        if old.exists():
            if old.is_symlink() or not old.is_dir():raise ValueError('Unexpected previous application target')
            shutil.rmtree(old)
        if root.exists():root.rename(old)
        try:stage.rename(root)
        except BaseException:
            if old.exists() and not root.exists():old.rename(root)
            raise
        if old.exists():shutil.rmtree(old)
        return True
    finally:
        if stage.exists():shutil.rmtree(stage)

if __name__=='__main__':
    if os.geteuid()!=0:raise SystemExit('YouTube package preparation requires root')
    print('YouTube offscreen runtime prepared' if install() else 'YouTube runtime already prepared or package absent')
