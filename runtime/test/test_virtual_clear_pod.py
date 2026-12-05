"""Run the real virtual-POD adapter fixture on a separate Linux development host."""
from pathlib import Path
import argparse,json,os,subprocess,tempfile
HERE=Path(__file__).resolve().parent
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--native',type=Path,default=HERE.parent/'native')
    args=parser.parse_args()
    if not hasattr(os,'geteuid') or os.geteuid()!=0:parser.error('Linux root on a development host is required')
    with tempfile.TemporaryDirectory(prefix='opente3-pod-fixture-') as folder:
        binary=Path(folder)/'test-virtual-clear-pod'
        source=(args.native/'linux_user_disk.c').resolve()
        subprocess.run(['cc','-std=gnu11','-O1','-g','-Wall','-Wextra','-fsanitize=address,undefined','-fno-omit-frame-pointer',
            '-DOPENTE3_TEST_NATIVE_DISK_SOURCE='+json.dumps(str(source)),
            '-I',str(args.native),str(HERE/'test_virtual_clear_pod.c'),'-ldl','-o',str(binary)],check=True)
        result=subprocess.run(['unshare','--mount','--propagation','private',str(binary)],check=True,text=True,capture_output=True,
            env={**os.environ,'ASAN_OPTIONS':'detect_leaks=1:halt_on_error=1','UBSAN_OPTIONS':'halt_on_error=1'},timeout=15)
        print(result.stdout.strip())
        if result.stderr:print(result.stderr)
if __name__=='__main__':main()
