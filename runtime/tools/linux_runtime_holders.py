"""Inspect task-owned references preventing private runtime unmount."""
import os
from pathlib import Path
prefix='/mnt/d/OpenTE3-Translation/linuxfs'
for process in Path('/proc').iterdir():
    if not process.name.isdigit():continue
    matches=[]
    for link in [process/'cwd',process/'root',*(process/'fd').glob('*')]:
        try:value=os.readlink(link)
        except (FileNotFoundError,PermissionError,OSError):continue
        if value==prefix or value.startswith(prefix+'/'):matches.append(value)
    if matches:
        try:name=(process/'comm').read_text().strip()
        except OSError:name='?'
        print(process.name,name,'references',len(matches),matches[0])
