"""Install the official FLIRC USB permission rule during deployment."""
from pathlib import Path
import os
import subprocess
import tempfile

RULE_PATH=Path('/etc/udev/rules.d/99-flirc.rules')
RULE='''# OpenTiVo: official FLIRC USB receiver permissions.
# The receiver stores its IR pairing internally; this only permits the
# vendor configuration utility and the normal HID input path to access it.
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="20a0", ATTR{idProduct}=="0000", MODE="0666"
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="20a0", ATTR{idProduct}=="0001", MODE="0666"
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="20a0", ATTR{idProduct}=="0002", MODE="0666"
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="20a0", ATTR{idProduct}=="0004", MODE="0666"
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="20a0", ATTRS{idProduct}=="0005", MODE="0666"
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="20a0", ATTRS{idProduct}=="0006", MODE="0666"
'''


def install_rule(path=RULE_PATH):
    """Atomically install the rule and reload udev when available."""
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.new')
    temporary.write_text(RULE,encoding='utf-8');temporary.chmod(0o644);os.replace(temporary,path)
    try:subprocess.run(['udevadm','control','--reload-rules'],check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    except OSError:pass
    return path
