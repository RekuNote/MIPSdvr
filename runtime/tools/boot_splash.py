"""Refresh the HDMI-aware Plymouth theme after a signed software update."""
import hashlib
import os
from pathlib import Path
import subprocess

SOURCE = Path(__file__).resolve().parents[1] / 'resources/opentivo-black.script'
THEME = Path('/usr/share/plymouth/themes/opentivo-black')
STAMP = Path('/var/lib/opente3/boot-splash-applied.sha256')


def install(source=SOURCE, theme=THEME, stamp=STAMP, run=subprocess.run):
    # An image without our theme keeps its existing boot configuration.
    if not (theme / 'opentivo-black.plymouth').is_file():
        return False
    content = source.read_bytes()
    digest = hashlib.sha256(content).hexdigest() + '\n'
    target = theme / 'opentivo-black.script'
    if target.is_file() and target.read_bytes() == content and stamp.is_file() and stamp.read_text() == digest:
        return False
    temporary = target.with_suffix('.script.new')
    temporary.write_bytes(content)
    temporary.chmod(0o644)
    os.replace(temporary, target)
    # Only mark success after every installed kernel's initramfs is rebuilt;
    # a failed generation must be retried even when the script already matches.
    run(['update-initramfs', '-u', '-k', 'all'], check=True, timeout=240)
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(digest)
    stamp.chmod(0o644)
    return True


if __name__ == '__main__':
    print('Updated HDMI boot splash.' if install() else 'HDMI boot splash is current.')
