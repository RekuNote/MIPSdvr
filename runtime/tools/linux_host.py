"""Host account and path selection shared by Debian and WSL launchers."""
import os
import pwd
from pathlib import Path


def runtime_account():
    name = os.environ.get('OPENTE3_RUNTIME_USER') or os.environ.get('SUDO_USER')
    if name and name != 'root':
        return pwd.getpwnam(name)
    if os.getuid() != 0:
        return pwd.getpwuid(os.getuid())
    candidates = [p for p in pwd.getpwall() if 1000 <= p.pw_uid < 65534 and p.pw_shell not in ('/usr/sbin/nologin', '/bin/false')]
    if not candidates:
        raise ValueError('Set OPENTE3_RUNTIME_USER to an existing non-root account')
    return min(candidates, key=lambda p: p.pw_uid)


def user_command(*arguments):
    return ['runuser', '-u', runtime_account().pw_name, '--', *map(str, arguments)]


def viewer_path(path):
    # The Windows viewer consumes paths through its D: mount. Native Debian
    # consumes ordinary Linux paths from the same session protocol.
    path = str(path)
    if path.startswith('/mnt/d/') and 'microsoft' in Path('/proc/sys/kernel/osrelease').read_text().lower():
        return 'D:/' + path[len('/mnt/d/'):]
    return path
