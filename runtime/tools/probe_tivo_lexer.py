"""Execute the original firmware's BRF lexer routines in a MIPS CPU emulator."""
import argparse
import hashlib
import json
import struct
from pathlib import Path

from mips_elf import MipsElf
from parse_brf import Reader, parse


TIVOAPP_SHA256 = "4a75a9460de6d37cb0d41a0d30fc16c84250662b24b92f1844418a03c1764482"
READ_INTEGER = 0x027189C4
READ_LONG = 0x02718CC0
MEMORY = 0x10000000
LEXER = MEMORY + 0x100
STOP = MEMORY
DATA = MEMORY + 0x1000


def run(firmware, brf):
    from unicorn import Uc, UC_ARCH_MIPS, UC_MODE_MIPS32, UC_MODE_BIG_ENDIAN
    from unicorn.mips_const import UC_MIPS_REG_A0, UC_MIPS_REG_PC, UC_MIPS_REG_RA
    from unicorn.mips_const import UC_MIPS_REG_SP, UC_MIPS_REG_V0

    if hashlib.sha256(firmware).hexdigest() != TIVOAPP_SHA256:
        raise ValueError("tivoapp SHA-256 differs from the IDA-traced Premiere build")
    elf = MipsElf(firmware)
    document = parse(brf)

    cpu = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_BIG_ENDIAN)
    cpu.mem_map(READ_INTEGER & ~0xFFF, 0x1000)
    cpu.mem_write(READ_INTEGER, elf.at(READ_INTEGER, 164))
    cpu.mem_write(READ_LONG, elf.at(READ_LONG, 80))
    allocation = (len(brf) + 0x3000 + 0xFFF) & ~0xFFF
    cpu.mem_map(MEMORY, allocation)
    cpu.mem_write(DATA, brf)

    def execute(address, offset):
        # Lexer fields at +8 and +12 are end and current pointers. +16 is good.
        cpu.mem_write(LEXER + 8, struct.pack(">IIB", DATA + len(brf), DATA + offset, 1))
        cpu.reg_write(UC_MIPS_REG_A0, LEXER)
        cpu.reg_write(UC_MIPS_REG_SP, MEMORY + allocation - 16)
        cpu.reg_write(UC_MIPS_REG_RA, STOP)
        cpu.emu_start(address, STOP, count=500)
        next_pointer, good = struct.unpack(">IB", cpu.mem_read(LEXER + 12, 5))
        if not good or cpu.reg_read(UC_MIPS_REG_PC) != STOP:
            raise RuntimeError(f"firmware lexer failed at BRF byte {offset:#x}")
        return cpu.reg_read(UC_MIPS_REG_V0) & 0xFFFFFFFF, next_pointer - DATA

    def compare_integer(offset):
        reader = Reader(brf)
        reader.pos = offset
        expected = reader.integer() & 0xFFFFFFFF, reader.pos
        actual = execute(READ_INTEGER, offset)
        if actual != expected:
            raise RuntimeError(f"MIPS lexer at {offset:#x}: expected {expected}, got {actual}")
        return actual[0], actual[1]

    magic, offset = execute(READ_LONG, 0)
    if magic != 0x0ABF0001 or offset != 4:
        raise RuntimeError("firmware lexer returned an unexpected header")
    count, _ = compare_integer(offset)
    if count != len(document["records"]):
        raise RuntimeError("firmware and host parser disagree about the resource count")

    checked = 1
    for record in document["records"]:
        tag, offset = compare_integer(record["offset"])
        checked += 1
        if tag == 2:
            _, offset = compare_integer(offset)
            checked += 1
        _, offset = compare_integer(offset)
        checked += 1
        if record["type_id"] == 2:
            compare_integer(offset)
            checked += 1
    return {"magic": f"{magic:#010x}", "records": count, "integer_reads_verified": checked}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("tivoapp", type=Path)
    cli.add_argument("brf", type=Path)
    args = cli.parse_args()
    print(json.dumps(run(args.tivoapp.read_bytes(), args.brf.read_bytes()), indent=2))


if __name__ == "__main__":
    main()

