"""Compile/run scoped original-list refresh with ABI stubs; no runtime/mounts."""
from pathlib import Path
import os
import subprocess
import tempfile


def main():
    here = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix='torrent-refresh-test-') as folder:
        output = Path(folder) / 'refresh'
        subprocess.run(['cc', '-std=c11', '-O1', '-g', '-Wall', '-Wextra',
                        '-Wno-unused-function', '-fsanitize=address,undefined',
                        '-fno-omit-frame-pointer', str(here / 'test-torrents-refresh.c'),
                        '-o', str(output), '-ldl'], check=True)
        subprocess.run([str(output)], check=True,
                       env={**os.environ, 'ASAN_OPTIONS': 'detect_leaks=1'})


if __name__ == '__main__':
    main()
