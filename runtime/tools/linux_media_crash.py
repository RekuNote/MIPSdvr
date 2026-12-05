"""Resolve original media setup crash addresses using its own loader map."""
import json,re
from pathlib import Path
data=Path('/mnt/d/OpenTE3-Translation');session=data/'linuxfs/sessions'/json.loads((data/'viewer-session.json').read_text())['session_id']
text=(session/'process.log').read_text(errors='replace');modules=[]
for base,low,high,name in re.findall(r'OPENTE3_MEDIA_LIBRARY base=(0x[0-9a-f]+|0) low=(0x[0-9a-f]+) high=(0x[0-9a-f]+) name=(.*)',text):
    modules.append((int(base,16),int(low,16),int(high,16),name))
at=text.rfind('assert: Tmk Assertion Failure');start=at
fragment=text[max(0,start-80):start+2200] if start>=0 else text[-500:]
for address in dict.fromkeys(int(value,16) for value in re.findall(r'0x[0-9a-f]{6,8}',fragment)):
    for base,low,high,name in modules:
        if low<=address<high:print(hex(address),name or 'tivoapp',hex(address-base));break
print(fragment[:380])
