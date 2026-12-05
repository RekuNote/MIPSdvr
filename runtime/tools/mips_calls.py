"""Find PIC GOT call sites without running whole-binary IDA autoanalysis."""
import argparse,json,struct
from pathlib import Path
from mips_elf import MipsElf

def calls(path, targets):
    data=Path(path).read_bytes();elf=MipsElf(data)
    h=struct.unpack_from('>HHIIIIIHHHHHH',data,16)
    sections=[struct.unpack_from('>10I',data,h[5]+i*h[10]) for i in range(h[11])]
    result=[];functions=[];cache={}
    for section in sections:
        if section[1]!=1 or not section[2]&4:continue
        code=data[section[4]:section[4]+section[5]];gp=None;callee=None;start=section[3]
        for pos in range(0,len(code)-8,4):
            address=section[3]+pos;word=struct.unpack_from('>I',code,pos)[0]
            if word>>16==0x3c1c and struct.unpack_from('>I',code,pos+4)[0]>>16==0x279c:
                second=struct.unpack_from('>h',code,pos+6)[0]
                gp=(address+((word&65535)<<16)+second)&0xffffffff
                start=address;functions.append(start);callee=None
            if gp is None:continue
            if word>>16==0x8f99: # lw t9, offset(gp)
                offset=gp+struct.unpack('>h',struct.pack('>H',word&65535))[0]
                if offset not in cache:
                    try:cache[offset]=struct.unpack('>I',elf.at(offset,4))[0]
                    except ValueError:cache[offset]=None
                callee=cache[offset]
            elif word==0x0320f809: # jalr t9; call-clobbered afterwards
                if callee in targets:
                    result.append(dict(function=hex(start),instruction=hex(address),target=hex(callee)))
                callee=None
            elif (word>>26 in (8,9,12,13,15,32,33,35,36,37) and (word>>16)&31==25 or
                  word>>26==0 and (word>>11)&31==25):
                callee=None
    for record in result:
        start=int(record['function'],16)
        record['end']=hex(next((f for f in functions if f>start),start+4096))
    return result

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('binary',type=Path)
    cli.add_argument('target',nargs='+',type=lambda v:int(v,0));cli.add_argument('--output',type=Path)
    args=cli.parse_args();result=calls(args.binary,set(args.target));text=json.dumps(result,indent=2)
    if args.output:args.output.write_text(text+'\n')
    print(text)
