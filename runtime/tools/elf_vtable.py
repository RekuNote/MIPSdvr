"""Resolve selected original ELF vtable slots without executing the firmware."""
import argparse,csv,struct
from pathlib import Path
from mips_elf import MipsElf

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('binary',type=Path)
    cli.add_argument('symbols',type=Path)
    cli.add_argument('base',type=lambda value:int(value,0))
    cli.add_argument('offset',nargs='+',type=lambda value:int(value,0))
    args=cli.parse_args()
    elf=MipsElf(args.binary.read_bytes())
    names={int(row['address'],16):row['name'] for row in csv.DictReader(args.symbols.open())}
    for offset in args.offset:
        target=struct.unpack('>I',elf.at(args.base+offset,4))[0]
        print(f'{offset:#x} {target:#x} {names.get(target,"unnamed")}')
