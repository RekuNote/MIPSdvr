"""Locate PIC address construction for firmware literals without whole-ELF autoanalysis."""
import argparse
import json
from pathlib import Path
import struct
from mips_elf import MipsElf

def refs(path,needles):
    data=Path(path).read_bytes();elf=MipsElf(data)
    h=struct.unpack_from('>HHIIIIIHHHHHH',data,16)
    sections=[struct.unpack_from('>10I',data,h[5]+i*h[10]) for i in range(h[11])]
    targets={}
    for needle in needles:
        at=0
        while (at:=data.find(needle.encode()+b'\0',at))>=0:
            for kind,offset,base,_,size,_,_,_ in elf.headers:
                if kind==1 and offset<=at<offset+size:targets[base+at-offset]=needle
            at+=len(needle)+1
    result=[];cache={};functions=[]
    def word(at):
        if at not in cache:
            try:cache[at]=struct.unpack('>I',elf.at(at,4))[0]
            except ValueError:cache[at]=None
        return cache[at]
    for section in sections:
        if not section[2]&4 or section[1]!=1:continue
        code=data[section[4]:section[4]+section[5]]
        registers={};function=section[3];gp=None
        for pos in range(0,len(code)-8,4):
            address=section[3]+pos
            ins=struct.unpack_from('>I',code,pos)[0]
            op,rs,rt,rd=ins>>26,(ins>>21)&31,(ins>>16)&31,(ins>>11)&31
            imm=ins&65535;signed=imm-65536 if imm&32768 else imm
            if ins>>16==0x3c1c and struct.unpack_from('>I',code,pos+4)[0]>>16==0x279c:
                second=struct.unpack_from('>I',code,pos+4)[0]&65535
                function=address;functions.append(address)
                gp=(address+(imm<<16)+(second-65536 if second&32768 else second))&0xffffffff
                registers={28:gp};continue
            value=None;dest=None
            if op==15 and rt!=28:dest=rt;value=imm<<16
            elif op==35:
                dest=rt;base=gp if rs==28 else registers.get(rs)
                if base is not None:value=word((base+signed)&0xffffffff)
            elif op in (9,13) and rt!=28:
                dest=rt;base=registers.get(rs,0 if rs==0 else None)
                if base is not None:value=(base+signed)&0xffffffff if op==9 else base|imm
            elif op==0 and (ins&63) in (33,37) and rd!=28:
                dest=rd
                if rs==0:value=registers.get(rt)
                elif rt==0:value=registers.get(rs)
            elif op in (8,10,11,12,14):dest=rt
            elif op==0 and rd!=28:dest=rd
            if dest is not None:
                registers.pop(dest,None)
                if value is not None:
                    registers[dest]=value
                    if value in targets:result.append({'literal':targets[value],'literal_address':hex(value),
                        'instruction':hex(address),'function':hex(function)})
    for r in result:
        start=int(r['function'],16)
        r['end']=hex(next((f for f in functions if f>start),start+4096))
    return result

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('binary',type=Path)
    cli.add_argument('needles',nargs='+');cli.add_argument('--output',type=Path)
    args=cli.parse_args();r=refs(args.binary,args.needles);s=json.dumps(r,indent=2)
    if args.output:args.output.write_text(s)
    print(s)
