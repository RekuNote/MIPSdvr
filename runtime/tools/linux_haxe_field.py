"""Read a compiled Trio field descriptor at the original UI parser crash."""
import json,os,struct
from pathlib import Path
data=Path('/mnt/d/OpenTE3-Translation');view=json.loads((data/'viewer-session.json').read_text())
session=data/'linuxfs/sessions'/view['session_id'];target=json.loads((session/'namespace.json').read_text())['child_pid']
namespace=os.readlink(f'/proc/{target}/ns/pid')
for process in Path('/proc').iterdir():
    if not process.name.isdigit():continue
    try:
        if os.readlink(process/'ns/pid')!=namespace or b'/tvbin/haxeapps/tivo_tcdui/tcdui\0' not in (process/'cmdline').read_bytes():continue
        with (process/'mem').open('rb',buffering=0) as memory:
            memory.seek(0x4a7c804);raw=memory.read(32);words=struct.unpack('>8I',raw)
            print('Compiled field descriptor:',*[hex(word) for word in words])
            length,pointer=words[2:4]
            if 0<length<128:
                memory.seek(pointer);name=memory.read(length*2)
                print('Field name bytes',name[:length].decode('utf-8',errors='replace'))
    except (FileNotFoundError,PermissionError) as error:print(type(error).__name__)
