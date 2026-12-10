"""Compile/run the shared Search Options commit with local native fixtures."""
from pathlib import Path
import os
import subprocess
import tempfile

def main():
    here=Path(__file__).resolve().parent
    source=Path(os.environ.get('OPENTE3_SEARCH_OPTIONS_SOURCE',here.parent/'native/torrents_search_options.c')).resolve()
    with tempfile.TemporaryDirectory(prefix='search-options-commit-') as folder:
        output=Path(folder)/'commit'
        subprocess.run(['cc','-std=c11','-O1','-g','-Wall','-Wextra',
                        '-Wno-unused-function','-Wno-unused-variable','-Wno-int-to-pointer-cast',
                        '-fsanitize=address,undefined','-fno-omit-frame-pointer',
                        '-DOPENTE3_SEARCH_OPTIONS_SOURCE="'+str(source)+'"',
                        str(here/'test-torrents-search-commit.c'),'-o',str(output),'-ldl'],check=True)
        subprocess.run([str(output)],check=True,env={**os.environ,'ASAN_OPTIONS':'detect_leaks=1'})

if __name__=='__main__':main()
