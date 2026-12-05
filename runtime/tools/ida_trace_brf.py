"""Trace the Premiere BRF reader with IDA 9.1's idalib.

Set IDADIR to the IDA installation and add its idalib/python directory to
PYTHONPATH. The database and all exports are written under the output directory.
"""
import argparse
import json
import pathlib
import shutil
import struct
import re


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('binary', type=pathlib.Path)
    args.add_argument('output', type=pathlib.Path)
    args.add_argument('--address', action='append', default=[], type=lambda s: int(s, 0))
    args.add_argument('--span', action='append', default=[], metavar='START:END',
                      help='include an unnamed function range (hex addresses)')
    args.add_argument('--callers-of', action='append', default=[], help='include callers of an imported function (and its GOT slot)')
    args.add_argument('--match', action='append', default=[], help='include defined symbols matching this regular expression')
    args.add_argument('--no-default', action='store_true', help='omit the default BRF reader targets')
    args.add_argument('--database', type=pathlib.Path, help='use an existing analysis copy instead of creating tivoapp.elf')
    args.add_argument('--no-save', action='store_true', help='export results without repacking the analysis database')
    args.add_argument('--refresh-pic', action='store_true', help='rebuild selected MIPS instructions after correcting their local GP')
    options = args.parse_args()
    spans = [tuple(int(part, 16) for part in value.split(':')) for value in options.span]
    if any(start >= end or (start | end) & 3 for start, end in spans):
        args.error('function spans must be increasing and word-aligned')
    import idapro
    options.output.mkdir(parents=True, exist_ok=True)
    binary = options.database if options.database else options.output / 'tivoapp.elf'
    if not binary.exists():
        shutil.copyfile(options.binary, binary)
    if idapro.open_database(str(binary.resolve()), bool(options.callers_of)) != 0:
        raise RuntimeError('IDA could not open tivoapp')
    try:
        analyze(binary, options.output, options.address, spans, options.callers_of, options.match, options.no_default, options.refresh_pic)
    finally:
        idapro.close_database(not options.no_save)


def analyze(binary, output, extra_addresses, spans, imported_callers=(), patterns=(), no_default=False, refresh_pic=False):
    import ida_auto
    import ida_bytes
    import ida_funcs
    import ida_hexrays
    import ida_lines
    import ida_segment
    import ida_ua
    import idc
    import idautils
    import ida_segregs
    import ida_idp
    import ida_allins

    class LocalGotDecoder(ida_idp.IDP_Hooks):
        def __init__(self):
            super().__init__()
            self.values = {}

        def ev_ana_insn(self, instruction):
            value = self.values.get(instruction.ea)
            if value is None:
                return 0
            register, target = value
            instruction.itype = ida_allins.MIPS_la
            instruction.size = 4
            instruction.Op1.type = ida_ua.o_reg
            instruction.Op1.reg = register
            instruction.Op1.dtype = ida_ua.dt_dword
            instruction.Op2.type = ida_ua.o_mem
            instruction.Op2.addr = target
            instruction.Op2.dtype = ida_ua.dt_dword
            instruction.Op3.type = ida_ua.o_void
            return 4

    local_got = LocalGotDecoder()
    if refresh_pic:
        local_got.hook()

    ida_auto.enable_auto(False)
    decompiler = ida_hexrays.init_hexrays_plugin()
    data = binary.read_bytes()
    header = struct.unpack_from('>HHIIIIIHHHHHH', data, 16)
    if header[0] == 1 and spans:
        # Linux module exports record offsets relative to the relocatable .text section.
        code = ida_segment.get_segm_by_name(".text")
        if not code:
            raise ValueError("IDA did not load the module's .text section")
        spans = [(code.start_ea + start, code.start_ea + end) for start, end in spans]
    sections = [struct.unpack_from('>10I', data, header[5] + i * header[10]) for i in range(header[11])]
    symbols = {}
    for section in sections:
        if section[1] not in (2, 11):
            continue
        names = sections[section[6]]
        for pos in range(section[4], section[4] + section[5], section[9]):
            name, address, size, kind, _, index = struct.unpack_from('>IIIBBH', data, pos)
            if not name or not address or not index:
                continue
            start = names[4] + name
            symbol = data[start:data.index(b'\0', start)].decode('ascii', errors='replace')
            symbols.setdefault(address, (symbol, size, kind & 15))
    for start, end in spans:
        symbols.setdefault(start, (f'unnamed_{start:08x}', end - start, 2))
        extra_addresses.append(start)
    for address in extra_addresses:
        if address not in symbols:
            function = ida_funcs.get_func(address)
            if function and function.start_ea == address:
                symbols[address] = (idc.get_func_name(address), function.end_ea-address, 2)
    for imported in imported_callers:
        address = idc.get_name_ea_simple(imported)
        pending, seen = [(address, 0)], set()
        while pending:
            target, depth = pending.pop()
            if target == idc.BADADDR or target in seen:
                continue
            seen.add(target)
            for reference in idautils.XrefsTo(target):
                function = ida_funcs.get_func(reference.frm)
                if function:
                    start, end = function.start_ea, function.end_ea
                    symbols.setdefault(start, (idc.get_func_name(start), end - start, 2))
                    extra_addresses.append(start)
                elif depth < 2:
                    pending.append((reference.frm, depth + 1))
    candidates = ('TvCylonBinaryLexer', 'TvCylonBuilder', 'TvCylonDocument', 'TvGuideHdDocument',
                  'TvGuideHdTivoGutsDocument', 'TvGuideHdBaseWidgetDocument', 'TvGuideHdSkinBaseDocument',
                  'TvGuideHdArrowControlDocument', 'TvGuideHdPNGDocument', 'TvGuideHdBannerDocument')
    wanted = ('Read', 'Populate', 'Build', 'Configure', 'GetSublexer', 'GetPlugin', 'GetEP', 'CreateDocument', 'C1E')
    results = []
    for address, (name, size, kind) in sorted(symbols.items()):
        owner = name.split('Document')[0] + 'Document' if 'Document' in name else name.split('E')[0]
        if kind != 2 or not size or (address not in extra_addresses and not any(re.search(pattern, name) for pattern in patterns) and not (not no_default and
                any(f'{len(cls)}{cls}' in owner for cls in candidates) and any(word in name for word in wanted))):
            continue
        end = address + size
        for offset in range(address, end, 4):
            ida_ua.create_insn(offset)
        if not ida_funcs.get_func(address):
            ida_funcs.add_func(address, end)
        # Resolve PIC references directly when IDA hasn't relocated this GOT.
        first, second = ida_bytes.get_dword(address), ida_bytes.get_dword(address + 4)
        gp = None
        if first >> 16 == 0x3c1c and second >> 16 == 0x279c:
            delta = struct.unpack('>h', struct.pack('>H', second & 0xffff))[0]
            gp = (address + ((first & 0xffff) << 16) + delta) & 0xffffffff
            ida_segregs.split_sreg_range(address, ida_idp.str2reg('gp'), gp, ida_segregs.SR_user)
            if refresh_pic:
                # MIPS $gp is also tracked by the processor's canonical-GP
                # option. Merely assigning a normal register's sreg range
                # leaves macro operands tied to the previous GOT bank.
                idc.process_config_line(f'MIPS_GP={gp:#x}')
                for offset in range(address, end, 4):
                    instruction = ida_bytes.get_dword(offset)
                    if instruction >> 26 == 0x23 and (instruction >> 21) & 31 == 28:
                        displacement = struct.unpack('>h', struct.pack('>H', instruction & 0xffff))[0]
                        local_got.values[offset] = ((instruction >> 16) & 31,
                            ida_bytes.get_dword(gp + displacement))
                # Earlier exploratory ranges can leave a function starting in
                # the middle of this ELF symbol. Remove those analysis-only
                # fragments before rebuilding the symbol's complete CFG.
                for fragment in list(idautils.Functions(address, end)):
                    ida_funcs.del_func(fragment)
                ida_funcs.del_func(address)
                ida_bytes.del_items(address, ida_bytes.DELIT_SIMPLE, size)
                for offset in range(address, end, 4):
                    ida_ua.create_insn(offset)
                ida_funcs.add_func(address, end)
        lines = []
        for offset in range(address, end, 4):
            instr = ida_bytes.get_dword(offset)
            decoded = ida_lines.tag_remove(idc.generate_disasm_line(offset, 0) or '')
            if gp is not None and instr >> 26 == 0x23 and (instr >> 21) & 31 == 28:
                displacement = struct.unpack('>h', struct.pack('>H', instr & 0xffff))[0]
                target = ida_bytes.get_dword(gp + displacement)
                # IDA assigns imported functions addresses in its synthetic
                # extern segment; those addresses are absent from the ELF.
                label = symbols[target][0] if target in symbols else (idc.get_name(target) or f'{target:#010x}')
                decoded += f'  [GOT: {target:#010x} {label}]'
            lines.append(f'{offset:08x}  {decoded}')
        path = output / f'{address:08x}'
        path.with_suffix('.asm.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        item = dict(address=hex(address), size=size, name=name, decompiled=False)
        if path.with_suffix('.cpp.txt').exists():
            path.with_suffix('.cpp.txt').unlink()
        if decompiler:
            try:
                ida_hexrays.mark_cfunc_dirty(address)
                code = ida_hexrays.decompile(address)
                if code:
                    path.with_suffix('.cpp.txt').write_text(str(code), encoding='utf-8')
                    item['decompiled'] = True
            except ida_hexrays.DecompilationFailure as exc:
                item['error'] = str(exc)
        results.append(item)
    (output / 'target-index.json').write_text(json.dumps(results, indent=2) + '\n', encoding='utf-8')
    print(f'IDA traced {len(results)} methods, decompiled {sum(x["decompiled"] for x in results)}')


if __name__ == '__main__':
    main()
