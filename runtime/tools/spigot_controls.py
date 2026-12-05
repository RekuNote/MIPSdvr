"""Recover the firmware's native control-definition table without IDB guesses."""
import json,re,struct,sys
from pathlib import Path
from mips_elf import MipsElf


def definitions(path):
    data=Path(path).read_bytes();elf=MipsElf(data)
    def address(offset):
        return next(base+offset-file for kind,file,base,_,size,*rest in elf.headers
                    if kind==1 and file<=offset<file+size)
    name=address(data.index(b'FGridGuideFeature\0'))
    pointer=data.index(struct.pack('>I',name))
    seed=pointer-4
    def record(offset):
        control,kind,pointer,default=struct.unpack_from('>HHII',data,offset)
        try:label=elf.at(pointer,100).split(b'\0',1)[0].decode('ascii')
        except (ValueError,UnicodeDecodeError):return None
        if not re.fullmatch('[A-Z][A-Za-z0-9_]+',label) or kind>10:return None
        return dict(id=control,kind=kind,name=label,default=default,address=hex(address(offset)))
    assert record(seed)['name']=='FGridGuideFeature'
    start=seed
    while start>=12 and record(start-12):start-=12
    result=[]
    while item:=record(start):result.append(item);start+=12
    return result


if __name__=='__main__':
    print(json.dumps(definitions(sys.argv[1]),indent=2))
