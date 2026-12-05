"""Compile and run the real production clock header as static MIPS o32."""
import argparse
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument('header', type=Path)
parser.add_argument('--qemu', type=Path, required=True)
args = parser.parse_args()
fixture = Path(__file__).with_suffix('.c')
with tempfile.TemporaryDirectory(prefix='opente3-native-clock-') as temporary:
    binary = Path(temporary) / 'clock-test'
    subprocess.run(['mips-linux-gnu-gcc', '-D_TIME_BITS=32', '-D_FILE_OFFSET_BITS=32',
                    '-mips32', '-mabi=32', '-mfp32', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-static', '-pthread', '-I', str(args.header.parent), str(fixture), '-o', str(binary)], check=True)
    subprocess.run([str(args.qemu), str(binary)], check=True)
