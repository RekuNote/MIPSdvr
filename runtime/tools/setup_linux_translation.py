"""Obtain only the Linux translation tools needed by MIPSdvr.

Uses the host's signed APT package metadata. Extracts individual tools into
MIPSdvr's own storage instead of installing every CPU target system-wide.
"""
import argparse,hashlib,io,json,os,platform,shutil,subprocess,sys,tarfile,urllib.request
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def data_root():
    configured=os.environ.get('OPENTE3_TRANSLATION_DATA')
    if configured:return Path(configured).expanduser().resolve()
    external=Path('/mnt/d/OpenTE3-Translation')
    return external if external.is_dir() else ROOT/'research/usermode'

def package_tool(package,names,target,cache):
    if target.is_file():return
    folder=cache/package;folder.mkdir(parents=True,exist_ok=True)
    packages=list(folder.glob('*.deb'))
    if not packages:
        subprocess.run(['apt-get','download',package],cwd=folder,check=True)
        packages=list(folder.glob('*.deb'))
    if len(packages)!=1:raise RuntimeError(f'Expected one downloaded {package} package')
    archive=packages[0];found=False
    command=subprocess.Popen(['dpkg-deb','--fsys-tarfile',str(archive)],stdout=subprocess.PIPE)
    try:
        with tarfile.open(fileobj=command.stdout,mode='r|') as contents:
            for item in contents:
                name=item.name.removeprefix('./')
                if name in names and item.isfile():
                    if found:continue
                    stream=contents.extractfile(item)
                    target.parent.mkdir(parents=True,exist_ok=True)
                    with target.open('wb') as output:shutil.copyfileobj(stream,output)
                    target.chmod(0o755);found=True
        if command.wait():raise RuntimeError(f'Could not read {package} package')
    finally:
        command.stdout.close()
        if command.poll() is None:command.terminate();command.wait()
    if not found:raise RuntimeError(f'{package} did not contain the required executable')
    metadata={'package':package,'version':subprocess.check_output(['dpkg-deb','-f',str(archive),'Version'],text=True).strip(),
              'package_sha256':hashlib.file_digest(archive.open('rb'),'sha256').hexdigest(),
              'binary_sha256':hashlib.file_digest(target.open('rb'),'sha256').hexdigest()}
    target.with_suffix('.provenance.json').write_text(json.dumps(metadata,indent=2))

def package_extensions(cache,target):
    if (target/'libxt_tcp.so').is_file():return
    archive=next((cache/'iptables').glob('*.deb'))
    process=subprocess.Popen(['dpkg-deb','--fsys-tarfile',str(archive)],stdout=subprocess.PIPE)
    target.mkdir(parents=True,exist_ok=True)
    try:
        with tarfile.open(fileobj=process.stdout,mode='r|') as contents:
            for item in contents:
                path=Path(item.name.removeprefix('./'));prefix=Path('usr/lib/x86_64-linux-gnu/xtables')
                if item.isfile() and path.parent==prefix:
                    with (target/path.name).open('wb') as output:shutil.copyfileobj(contents.extractfile(item),output)
        if process.wait():raise RuntimeError('Could not read native firewall extensions')
    finally:
        process.stdout.close()
        if process.poll() is None:process.terminate();process.wait()

def main():
    if sys.platform!='linux':raise SystemExit('Run this setup inside Linux or WSL')
    for name in ('apt-get','dpkg-deb'):
        if not shutil.which(name):raise SystemExit(f'{name} is required; this bootstrap supports Debian/Ubuntu hosts')
    data=data_root();folder=data/'toolchain'/platform.machine();cache=data/'packages'
    folder.mkdir(parents=True,exist_ok=True);cache.mkdir(parents=True,exist_ok=True)
    package_tool('qemu-user',{'usr/bin/qemu-mips','usr/bin/qemu-mips-static'},folder/'qemu-mips',cache)
    package_tool('bubblewrap',{'usr/bin/bwrap','bin/bwrap'},folder/'bwrap',cache)
    package_tool('libfuse2t64',{'lib/x86_64-linux-gnu/libfuse.so.2.9.9','usr/lib/x86_64-linux-gnu/libfuse.so.2.9.9'},folder/'libfuse.so.2',cache)
    package_tool('slirp4netns',{'usr/bin/slirp4netns'},folder/'slirp4netns',cache)
    package_tool('libslirp0',{'usr/lib/x86_64-linux-gnu/libslirp.so.0.4.0'},folder/'libslirp.so.0',cache)
    package_tool('iptables',{'usr/sbin/xtables-nft-multi'},folder/'xtables-nft-multi',cache)
    package_tool('libxtables12',{'usr/lib/x86_64-linux-gnu/libxtables.so.12.7.0'},folder/'libxtables.so.12',cache)
    package_extensions(cache,folder/'xtables')
    python=data/'toolchain/python';python.mkdir(exist_ok=True)
    if not (python/'fusepy.provenance.json').is_file():
        with urllib.request.urlopen('https://pypi.org/pypi/fusepy/3.0.1/json',timeout=30) as response:metadata=json.load(response)
        archive=next(item for item in metadata['urls'] if item['packagetype']=='sdist')
        with urllib.request.urlopen(archive['url'],timeout=30) as response:payload=response.read()
        if hashlib.sha256(payload).hexdigest()!=archive['digests']['sha256']:raise RuntimeError('fusepy package checksum mismatch')
        with tarfile.open(fileobj=io.BytesIO(payload)) as contents:
            for item in contents:
                name=Path(item.name).name
                if item.isfile() and (name=='fuse.py' or name.lower().startswith('license')):
                    (python/name).write_bytes(contents.extractfile(item).read())
        (python/'fusepy.provenance.json').write_text(json.dumps({'package':'fusepy','version':'3.0.1',
            'sha256':archive['digests']['sha256'],'source':archive['url']},indent=2))
    dispatch=folder/'opente3-dispatch';source=ROOT/'native/linux_user_dispatch.c'
    if not dispatch.is_file() or source.stat().st_mtime>dispatch.stat().st_mtime:
        subprocess.run(['gcc','-static','-O2','-Wall','-Wextra','-o',str(dispatch),str(source)],check=True)
    for program in (folder/'qemu-mips',folder/'bwrap'):
        subprocess.run([str(program),'--version'],check=True)
    print('Translation tools ready:',folder)

if __name__=='__main__':main()
