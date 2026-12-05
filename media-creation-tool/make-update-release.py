"""Build/sign only the software update portion of the installer payload."""
import argparse,hashlib,json,os,shutil,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'runtime-source/project/tools'))
from usb_update_manifest import allowed_name


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--key',type=Path,default=Path.home()/'.opentivo/release-signing.pem')
    args=parser.parse_args();payload=ROOT/'payload'
    version=json.loads((payload/'version.json').read_text());build=json.loads((payload/'build.json').read_text())
    files=[]
    for path in sorted(payload.rglob('*')):
        name=path.relative_to(payload).as_posix()
        if not path.is_file() or not allowed_name(name):continue
        with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
        files.append(dict(path=name,size=path.stat().st_size,sha256=digest))
    release=dict(schema=1,architecture='x86_64',minimum_updater=1,version=version['version'],
        release_sequence=version['release_sequence'],firmware_sha256=build['tivoapp_sha256'],files=files)
    target=payload/'update-release.json'
    target.write_text(json.dumps(release,sort_keys=True,separators=(',',':'))+'\n',newline='\n')
    subprocess.run([shutil.which('openssl') or 'openssl','pkeyutl','-sign','-inkey',str(args.key),'-rawin',
        '-in',str(target),'-out',str(payload/'update-release.sig')],check=True,capture_output=True)
    print('Signed USB software release:',version['version'],len(files),'files')


if __name__=='__main__':main()
