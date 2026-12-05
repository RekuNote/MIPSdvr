"""Resolve the JSON field name from the firmware's own parser crash dump."""
import json,re,struct
from pathlib import Path
from mips_elf import MipsElf
data=Path('/mnt/d/OpenTE3-Translation');session=data/'linuxfs/sessions'/json.loads((data/'viewer-session.json').read_text())['session_id']
text=(session/'process.log').read_text(errors='replace');at=text.rfind('Thread tcdui')
registers=text[text.rfind('Process  /tvbin/haxeapps',0,at):]
match=re.search(r'R21 0x([0-9a-f]+)',registers)
if not match:raise SystemExit('No HD parser crash in selected session')
descriptor=int(match[1],16)
match=re.search(r'Start of TOP stack dump, address: 0x([0-9a-f]+) onwards\n(.*?)End of TOP stack dump',registers,re.S)
if not match:raise SystemExit('No coherent stack dump')
base=int(match[1],16);words=[]
for line in match[2].splitlines():
    if re.fullmatch(r'(?:0x[0-9a-f]+\s*)+',line):words.extend(int(v,16) for v in line.split())
memory=b''.join(struct.pack('>I',word) for word in words)
offset=descriptor-base
print('Descriptor',hex(descriptor),'stack',hex(base),'offset',offset)
values=struct.unpack_from('>7I',memory,offset);print('Fields:',*[hex(word) for word in values])
length,pointer=values[2:4]
if 0<length<200:
    elf=MipsElf((Path(__file__).resolve().parents[1]/'research/extracted/root/tvbin/haxeapps/tivo_tcdui/tcdui').read_bytes())
    print('JSON field:',elf.at(pointer,length).decode('utf-8',errors='replace'))
