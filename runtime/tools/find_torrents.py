"""Optional authored entry data for the firmware's original Find menu."""
import os
import tempfile
from pathlib import Path

MAGIC = b'MIPSdvr Find Torrents 1\n'
GUEST = '/etc/opente3-find-torrents'


def publish(data, state, config=None):
    """Publish only a public button label, never helper or provider secrets."""
    folder = Path(data) / 'torrents/native-find'
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = folder / 'entry'
    if not isinstance(state, dict) or state.get('ready') is not True or state.get('enabled') is not True:
        target.unlink(missing_ok=True)
        return folder
    from torrents import label
    name = label(config)
    name = ''.join(c for c in name if c.isprintable()).strip() or 'Torrents'
    body = MAGIC + name.encode('utf-8') + b'\n'
    if len(name) > 40 or len(body) > 192:
        raise ValueError('Invalid native Find entry label')
    # Atomic replacement is visible inside the read-only directory bind.
    try:
        if target.read_bytes() == body:
            return folder
    except FileNotFoundError:
        pass
    descriptor, temporary = tempfile.mkstemp(prefix='entry.', suffix='.tmp', dir=folder)
    pending = Path(temporary)
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(body)
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)
    return folder


def refresh(state):
    """Refresh an existing session wire; never install/start any service."""
    from setup_linux_translation import data_root
    data = data_root()
    if (data / 'torrents/native-find').is_dir():
        publish(data, state)


def arguments(data):
    from torrents import status
    folder = publish(data, status())
    # Bind the directory even while disabled; a subsequent native menu
    # reconstruction can read a newly enabled entry without another restart.
    return ['--ro-bind', str(folder), GUEST,
            '--setenv', 'OPENTE3_FIND_TORRENTS', GUEST + '/entry']
