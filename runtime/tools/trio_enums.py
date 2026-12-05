"""Inspect original generated Trio enum definitions."""
import csv,json,struct
from pathlib import Path
from mips_elf import MipsElf
ROOT=Path(__file__).resolve().parents[1]
symbols={row['name']:(int(row['address'],16),int(row['size'])) for row in csv.DictReader((ROOT/'research/brf/libtrio-symbols/tcdui-symbols.csv').open())}
elf=MipsElf((ROOT/'research/extracted/root/lib/libtrio.so').read_bytes())
address,size=symbols['_ZN4trio6Schema9vEnumDefGE']
print('count',struct.unpack('>I',elf.at(symbols['_ZN4trio6Schema9nEnumDefGE'][0],4))[0],'bytes',size)
for offset in range(0,min(size,96),16):print([hex(v) for v in struct.unpack('>4I',elf.at(address+offset,16))])
