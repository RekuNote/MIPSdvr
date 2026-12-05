"""Inspect mappings only for the original MyWorld in our private namespace."""
import json,os
from pathlib import Path
data=Path('/mnt/d/OpenTE3-Translation');session=data/'linuxfs/sessions'/json.loads((data/'viewer-session.json').read_text())['session_id']
target=json.loads((session/'namespace.json').read_text())['child_pid'];namespace=os.readlink(f'/proc/{target}/ns/pid')
for process in Path('/proc').iterdir():
    if not process.name.isdigit():continue
    try:
        if os.readlink(process/'ns/pid')!=namespace or b'/tvbin/myworld\0' not in (process/'cmdline').read_bytes():continue
        print('Original MyWorld host PID',process.name)
        for line in (process/'maps').read_text().splitlines():
            if any(s in line for s in ('libopente3','libtmk.so','clock.so')):print(line)
    except (FileNotFoundError,PermissionError):pass
