"""Native TiVo-disk DVR (emulated tuners): on by default since Release53.

The mode is enabled by the data-root flag `native-tuners`, created at service
start unless the user opted out with `native-tuners-disabled`. It is inactive
during first-run setup: without a Jellyfin connection there is no tuner feed,
and the firmware's HpkTsSwitch threads then assert and reboot repeatedly.
"""
import os
from pathlib import Path

FLAG='native-tuners'
OPT_OUT='native-tuners-disabled'


def enable_default(data):
    """Create the flag once, unless the user disabled the mode."""
    data=Path(data)
    if not (data/OPT_OUT).exists() and not (data/FLAG).exists():
        (data/FLAG).touch(mode=0o644)
        return True
    return False


def active(data):
    return (Path(data)/FLAG).is_file() and os.environ.get('OPENTE3_FIRST_RUN_NATIVE')!='1'


def storage_cap_gib(store,native_dvr):
    """Overlay cap for native DVR recordings, bounded by host free space.

    A long-running TiVo session can legitimately write well beyond 64 GiB
    (recordings and MFS bookkeeping share the same copy-on-write overlay).
    Let the overlay use the host's available space, retaining a small 1 GiB
    safety reserve so Linux can still service the runtime and SSH.
    """
    if not native_dvr:return 1
    import shutil
    overlay=store/'premiere-overlay.sqlite3'
    used=overlay.stat().st_size if overlay.is_file() else 0
    room=(shutil.disk_usage(store).free+used-(1<<30))>>30
    return max(1,room)
