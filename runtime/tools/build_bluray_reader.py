"""Build the small native-host Blu-ray pipe reader, never a TiVo binary.

Requires Linux cc and the checked-in LGPL public API header. Runtime dependency:
libbluray.so.2 version1.3.4; the library is dynamically loaded, not embedded.
"""
import argparse,datetime,hashlib,json,os,shutil,subprocess,sys,tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path);args=parser.parse_args()
    if sys.platform!='linux':raise SystemExit('Build the host reader on Linux')
    compiler=shutil.which('cc')
    if not compiler:raise SystemExit('A Linux C compiler is required')
    if args.output:output=args.output.resolve()
    else:
        from setup_linux_translation import data_root
        output=data_root()/'adapters/opente3-bluray-reader'
    output.parent.mkdir(parents=True,exist_ok=True)
    sources=[ROOT/'native/opente3_bluray_reader.c',ROOT/'native/bluray-1.3.4.h']
    before={str(path.relative_to(ROOT)):digest(path) for path in sources}
    descriptor,pending=tempfile.mkstemp(prefix='.'+output.name+'-',suffix='.new',dir=output.parent);os.close(descriptor)
    try:
        subprocess.run([compiler,'-std=c11','-O2','-Wall','-Wextra','-Werror','-fstack-protector-strong','-D_FORTIFY_SOURCE=2',str(sources[0]),'-ldl','-Wl,-z,relro,-z,now','-o',pending],check=True)
        if before!={str(path.relative_to(ROOT)):digest(path) for path in sources}:raise RuntimeError('Reader source changed during compilation')
        Path(pending).chmod(0o755);os.replace(pending,output)
    finally:
        if Path(pending).exists():Path(pending).unlink()
    report={'schema':1,'built_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'kind':'native-host-bluray-reader','runtime_library':'libbluray.so.2','runtime_version':[1,3,4],'inputs':before,'output':str(output),'bytes':output.stat().st_size,'sha256':digest(output)}
    output.with_name(output.name+'.build.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8');print(json.dumps(report))

if __name__=='__main__':main()
