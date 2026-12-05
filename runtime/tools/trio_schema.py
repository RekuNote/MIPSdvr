"""Inspect field names in the firmware's original Trio schema metadata.

The pFieldNamesGE strings and 12-byte vFieldInfoGE records are generated data,
not executable code. Record zero is the common object type discriminator;
the remaining records name fields through 16-bit offsets into that string pool.
"""
import argparse,csv,json,struct
from pathlib import Path
from mips_elf import MipsElf


def fields(name,elf,symbols):
    prefix=f'_ZN10trioschema{len(name)}{name}'
    start,size=symbols[prefix+'11vFieldInfoGE']
    if size%12 or size<12: raise ValueError('Invalid Trio field vector')
    pointer=struct.unpack('>I',elf.at(symbols[prefix+'12pFieldNamesGE'][0],4))[0]
    result=[]
    for index in range(1,size//12):
        descriptor=elf.at(start+index*12,12)
        if descriptor == bytes.fromhex('0000ae000000000000000000'):
            continue # deleted/reserved schema slot, also used by record zero
        position=pointer+struct.unpack_from('>H',descriptor,8)[0]
        raw=bytearray()
        while True:
            value=elf.at(position,1)[0]; position+=1
            if not value: break
            raw.append(value)
            if len(raw)>256: raise ValueError('Invalid Trio field name')
        if not raw: raise ValueError('Empty Trio public field name')
        result.append(dict(name=raw.decode('ascii'),
                           descriptor=descriptor.hex()))
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('names',nargs='+')
    cli.add_argument('--binary',type=Path,default=Path('research/extracted/root/lib/libtrio.so'))
    cli.add_argument('--symbols',type=Path,default=Path('research/brf/libtrio-symbols/tcdui-symbols.csv'))
    cli.add_argument('--output',type=Path)
    args=cli.parse_args()
    with args.symbols.open() as source:
        symbols={row['name']:(int(row['address'],16),int(row['size'])) for row in csv.DictReader(source)}
    elf=MipsElf(args.binary.read_bytes())
    result={name:fields(name,elf,symbols) for name in args.names}
    text=json.dumps(result,indent=2)+'\n'
    if args.output: args.output.write_text(text)
    else: print(text)
