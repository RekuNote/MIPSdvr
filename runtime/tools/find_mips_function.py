"""Find a nearby MIPS PIC prologue for a stripped crash address."""
import argparse,struct
from pathlib import Path
from mips_elf import MipsElf
parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('binary',type=Path);parser.add_argument('pc',type=lambda v:int(v,0))
args=parser.parse_args();elf=MipsElf(args.binary.read_bytes())
def prologue(at):
    words=struct.unpack('>3I',elf.at(at,12))
    return words[0]&0xffff0000==0x3c1c0000 and words[1]&0xffff0000==0x279c0000 and words[2]==0x0399e021
start=next(at for at in range(args.pc,args.pc-65536,-4) if prologue(at))
end=next(at for at in range(start+12,start+65536,4) if prologue(at))
print(hex(start)+':'+hex(end))
