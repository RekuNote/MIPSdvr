"""Prepare the supplied MIT Netflix project and its pinned Castlabs runtime.

No upstream install scripts run. The source archive and downloaded runtime
are checked independently. Account cookies stay in the viewer's private profile.
"""
import hashlib,json,os,shutil,stat,zipfile
from pathlib import Path,PurePosixPath
from urllib.request import Request,urlopen

APP=Path(__file__).resolve().parents[1]
SOURCE=APP/'resources/netflix-linux-main.zip'
SOURCE_SHA256='45db9bb91fd2e2792d8f49ffd6fdbcd15fd99b1c1e106e607fe8db7f8926497e'
RUNTIME_URL='https://github.com/castlabs/electron-releases/releases/download/v39.1.0%2Bwvcus/electron-v39.1.0%2Bwvcus-linux-x64.zip'
RUNTIME_SHA256='b678ecdef3b69556ea401763819b6405f5388f0a65d68b7f59289b90b8ec8ad7'
INSTALL=Path('/opt/opente3/netflix')


def digest(path):
    value=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):value.update(block)
    return value.hexdigest()


def fingerprint():
    return hashlib.sha256(Path(__file__).read_bytes()+(APP/'tools/netflix_offscreen.js').read_bytes()
        +(APP/'tools/netflix_preload.js').read_bytes()+SOURCE_SHA256.encode()+RUNTIME_SHA256.encode()).hexdigest()


def available(root=INSTALL):
    try:
        value=json.loads((Path(root)/'prepared.json').read_text())
        return value.get('adapter')==fingerprint() and (Path(root)/'electron').is_file() and (Path(root)/'app/opentivo/main.js').is_file()
    except (OSError,ValueError):return False


def command():return [str(INSTALL/'electron'),str(INSTALL/'app')]


def extract(archive,destination,strip=0):
    total=0
    with zipfile.ZipFile(archive) as source:
        if len(source.infolist())>2000:raise ValueError('Application archive exceeds entry bound')
        for item in source.infolist():
            parts=PurePosixPath(item.filename).parts
            mode=(item.external_attr>>16)&0xffff
            if ('..' in parts or '\\' in item.filename or item.filename.startswith('/')
                or parts and ':' in parts[0] or stat.S_ISLNK(mode)):raise ValueError('Unsafe application archive path')
            parts=parts[strip:]
            if not parts:continue
            target=destination.joinpath(*parts)
            if item.is_dir():target.mkdir(parents=True,exist_ok=True);continue
            total+=item.file_size
            if item.file_size>350*1024*1024 or total>700*1024*1024:raise ValueError('Application archive exceeds size bound')
            target.parent.mkdir(parents=True,exist_ok=True)
            with source.open(item) as incoming,target.open('xb') as output:shutil.copyfileobj(incoming,output)
            target.chmod(0o755 if mode&0o111 else 0o644)


def install(root=INSTALL,cache=None):
    root=Path(root)
    if available(root):return False
    if not SOURCE.is_file():return False
    if digest(SOURCE)!=SOURCE_SHA256:raise ValueError('Supplied Netflix project checksum mismatch')
    if root.is_symlink():raise ValueError('Application destination is a link')
    root.parent.mkdir(parents=True,exist_ok=True)
    cache=Path(cache) if cache else root.parent/'cache/netflix'
    cache.mkdir(parents=True,exist_ok=True)
    runtime=cache/'electron-v39.1.0-wvcus-linux-x64.zip'
    if not runtime.is_file() or digest(runtime)!=RUNTIME_SHA256:
        pending=runtime.with_suffix('.pending')
        try:
            with urlopen(Request(RUNTIME_URL,headers={'User-Agent':'MIPSdvr/Netflix-runtime'}),timeout=30) as incoming,pending.open('wb') as output:
                size=0
                while block:=incoming.read(1024*1024):
                    size+=len(block)
                    if size>150*1024*1024:raise ValueError('Netflix runtime download exceeds bound')
                    output.write(block)
            if digest(pending)!=RUNTIME_SHA256:raise ValueError('Castlabs runtime checksum mismatch')
            pending.replace(runtime)
        finally:pending.unlink(missing_ok=True)
    stage=root.with_name('.netflix-stage-'+str(os.getpid()));stage.mkdir(mode=0o755)
    try:
        extract(runtime,stage)
        source=stage/'app';source.mkdir()
        extract(SOURCE,source,1)
        manifest=source/'package.json';value=json.loads(manifest.read_text())
        value['main']='opentivo/main.js';value.pop('scripts',None)
        manifest.write_text(json.dumps(value,indent=2))
        bridge=source/'opentivo';bridge.mkdir()
        shutil.copyfile(APP/'tools/netflix_offscreen.js',bridge/'main.js')
        shutil.copyfile(APP/'tools/netflix_preload.js',bridge/'preload.js')
        # Keep the supplied native browser/session and playback code. Only
        # its desktop window factory and desktop notifications are adapted.
        window=source/'src/main/managers/WindowManager.js';text=window.read_text()
        line="const { BrowserWindow, session } = require('electron');"
        if text.count(line)!=1:raise ValueError('Unexpected Netflix window entry')
        window.write_text(text.replace(line,"const { BrowserWindow, session } = require('../../../opentivo/main');"))
        notifications=source/'src/main/utils/notifications.js'
        notifications.write_text('module.exports=class NotificationService { constructor(ctx) {this.ctx=ctx;} notify() {} };\n')
        if hasattr(os,'geteuid') and os.geteuid()==0:
            sandbox=stage/'chrome-sandbox';os.chown(sandbox,0,0);sandbox.chmod(0o4755)
        (stage/'prepared.json').write_text(json.dumps({'adapter':fingerprint(),'source':SOURCE_SHA256,'runtime':RUNTIME_SHA256}))
        previous=root.with_name('.netflix-previous')
        if previous.exists():
            if previous.is_symlink() or not previous.is_dir():raise ValueError('Unexpected previous Netflix destination')
            shutil.rmtree(previous)
        if root.exists():root.rename(previous)
        try:stage.rename(root)
        except BaseException:
            if previous.exists() and not root.exists():previous.rename(root)
            raise
        if previous.exists():shutil.rmtree(previous)
        return True
    finally:
        if stage.exists():shutil.rmtree(stage)


if __name__=='__main__':
    if not hasattr(os,'geteuid') or os.geteuid()!=0:raise SystemExit('Netflix preparation requires root')
    print('OPENTIVO_NETFLIX_PREPARED changed='+str(int(install())),flush=True)
