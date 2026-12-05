"""Use the same private video library for every MIPSdvr host service."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if sys.platform == 'linux' and 'microsoft' in Path('/proc/sys/kernel/osrelease').read_text().lower():
    sys.path.insert(0, '/mnt/d/OpenTE3-Translation/toolchain/python-av/usr/lib/python3/dist-packages')
elif sys.platform == 'linux':
    sys.path.insert(0, str(ROOT / 'vendor/pyav-19.0.2'))
else:
    sys.path.insert(0, str(ROOT / 'vendor/python'))

import av
