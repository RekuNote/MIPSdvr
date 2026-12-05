"""A requested Linux desktop boot leaves the saved autoboot setting intact."""
from pathlib import Path

REQUEST=Path('/etc/opentivo/desktop-once')
ACTIVE=Path('/run/opentivo-desktop-session')


def desktop_session():
    return ACTIVE.exists()


def consume_request(request=REQUEST,active=ACTIVE):
    if request.exists():
        active.parent.mkdir(parents=True,exist_ok=True)
        active.write_text('1\n');active.chmod(0o644)
        request.unlink()
    return active.exists()


def request_reboot(data):
    """The privileged power helper acknowledges this fixed, payload-free flag."""
    marker=Path(data)/'reboot-desktop-request'
    marker.write_text('1\n')
    return marker.is_file()


def handle_reboot_request(data,reboot):
    marker=Path(data)/'reboot-desktop-request'
    if not marker.is_file():return False
    REQUEST.parent.mkdir(parents=True,exist_ok=True)
    REQUEST.write_text('1\n');REQUEST.chmod(0o600)
    marker.unlink()
    reboot()
    return True
