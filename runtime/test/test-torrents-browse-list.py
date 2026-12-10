"""Compile and run the production native list selector with host stubs."""
from pathlib import Path
import os
import subprocess
import tempfile


def main():
    here = Path(__file__).resolve().parent
    source = Path(os.environ.get('OPENTE3_TORRENT_LIST_SOURCE',
                                here.parent / 'native/torrents_browse_list.c')).resolve()
    with tempfile.TemporaryDirectory(prefix='torrent-list-test-') as folder:
        output = Path(folder) / 'list-scope'
        subprocess.run(['cc', '-std=c11', '-O1', '-g', '-Wall', '-Wextra',
                        '-Wno-unused-function', '-fsanitize=address,undefined',
                        '-fno-omit-frame-pointer',
                        '-DOPENTE3_TORRENT_LIST_SOURCE="' + str(source) + '"',
                        str(here / 'test-torrents-browse-list.c'), '-o', str(output), '-ldl'],
                       check=True)
        subprocess.run([str(output)], check=True,
                       env={**os.environ, 'ASAN_OPTIONS': 'detect_leaks=1'})


if __name__ == '__main__':
    main()
