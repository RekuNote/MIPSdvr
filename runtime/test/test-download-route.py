"""Compile the production dispatcher against host firmware service stubs."""
from pathlib import Path
import os,subprocess,tempfile
def main():
    here=Path(__file__).resolve().parent
    default=here.parent/'native/download_route.c'
    if not default.is_file():default=here/'download_route.c'
    candidate=Path(os.environ.get('OPENTE3_DOWNLOAD_ROUTE_SOURCE',default)).resolve()
    with tempfile.TemporaryDirectory(prefix='download-route-test-') as folder:
        out=Path(folder)/'dispatch'
        subprocess.run(['cc','-std=c11','-g','-O1','-Wall','-Wextra',
            '-Wno-unused-function','-fsanitize=address,undefined','-fno-omit-frame-pointer',
            '-DOPENTE3_DOWNLOAD_ROUTE_SOURCE="'+str(candidate)+'"',
            str(here/'test-download-route.c'),'-o',str(out),'-ldl'],check=True)
        subprocess.run([str(out)],check=True,env={**os.environ,'ASAN_OPTIONS':'detect_leaks=1'})

if __name__=='__main__':main()
