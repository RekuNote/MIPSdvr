"""Run the actual native V53 recovery gate with host firmware stubs."""
from pathlib import Path
import os
import subprocess
import tempfile


def main():
    here = Path(__file__).resolve().parent
    source = Path(os.environ.get('OPENTE3_SIGNAL_RECOVERY_SOURCE',
                                here.parent / 'native/live_signal_recovery.c')).resolve()
    with tempfile.TemporaryDirectory(prefix='native-signal-recovery-') as folder:
        output = Path(folder) / 'signal'
        subprocess.run(['cc', '-std=c11', '-O1', '-g', '-Wall', '-Wextra',
                        '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                        '-DOPENTE3_SIGNAL_RECOVERY_SOURCE="' + str(source) + '"',
                        str(here / 'test-live-signal-recovery.c'), '-o', str(output), '-pthread'],
                       check=True)
        subprocess.run([str(output)], check=True,
                       env={**os.environ, 'ASAN_OPTIONS': 'detect_leaks=1'})


if __name__ == '__main__':
    main()
