from pathlib import Path
import os,subprocess,tempfile
def main():
    here=Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix='paused-seek-test-') as folder:
        output=Path(folder)/'paused-seek'
        subprocess.run(['cc','-std=c11','-O1','-g','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-omit-frame-pointer',str(here/'test-paused-seek.c'),'-o',str(output)],check=True)
        subprocess.run([str(output)],check=True,env={**os.environ,'ASAN_OPTIONS':'detect_leaks=1'})
if __name__=='__main__':main()
