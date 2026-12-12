"""Reject an incomplete graphics/transport adapter before release signing."""
import struct
from pathlib import Path
from mips_elf import MipsElf

REQUIRED = frozenset('''
NEXUS_InputBand_GetSettings NEXUS_InputBand_SetSettings
NEXUS_ParserBand_GetSettings NEXUS_ParserBand_SetSettings
NEXUS_Message_Open NEXUS_Message_Close NEXUS_Message_GetDefaultSettings
NEXUS_Message_GetDefaultStartSettings NEXUS_Message_Start NEXUS_Message_Stop
NEXUS_Message_GetBuffer NEXUS_Message_ReadComplete
NEXUS_PidChannel_Open NEXUS_PidChannel_Close NEXUS_PidChannel_CloseAll
NEXUS_PidChannel_GetDefaultSettings NEXUS_PidChannel_GetStatus
NEXUS_Recpump_Open NEXUS_Recpump_Close NEXUS_Recpump_Start NEXUS_Recpump_Stop
NEXUS_Recpump_GetDefaultOpenSettings NEXUS_Recpump_GetSettings NEXUS_Recpump_SetSettings
NEXUS_Recpump_GetDefaultAddPidChannelSettings NEXUS_Recpump_AddPidChannel
NEXUS_Recpump_RemovePidChannel NEXUS_Recpump_RemoveAllPidChannels
NEXUS_Recpump_GetDataBuffer NEXUS_Recpump_DataWriteComplete
NEXUS_Recpump_GetIndexBuffer NEXUS_Recpump_IndexWriteComplete NEXUS_Recpump_GetStatus
NEXUS_Recpump_GetDefaultTpitFilter NEXUS_Recpump_SetTpitFilter
NEXUS_Security_AddPidChannelToKeySlot NEXUS_Security_RemovePidChannelFromKeySlot
NEXUS_Security_ConfigAlgorithm NEXUS_Security_GetDefaultAlgorithmSettings
NEXUS_Security_GetDefaultClearKey NEXUS_Security_LoadClearKey
TvGfxProxy_Render TvGfxProxy_Suspend TvGfxProxy_Resume
'''.split())


def validate(path):
    raw = Path(path).read_bytes()
    elf = MipsElf(raw)
    header = struct.unpack_from('>16sHHIIIIIHHHHHH', raw)
    if header[1] != 3 or header[11] != 40 or not 0 < header[12] < 4096:
        raise ValueError('Nexus adapter is not a supported shared library')
    sections = [struct.unpack('>10I', elf.from_file(header[6] + n*40, 40)) for n in range(header[12])]
    exports, internal_imports = set(), set()
    for section in sections:
        if section[1] != 11:continue
        strings = sections[section[6]]
        strings = elf.from_file(strings[4], strings[5])
        if section[9] != 16 or section[5] % 16:raise ValueError('Invalid Nexus symbol table')
        for at in range(section[4], section[4]+section[5], 16):
            name, _, _, info, visibility, index = struct.unpack('>IIIBBH', elf.from_file(at, 16))
            if not name:continue
            text = strings[name:strings.index(b'\0', name)].decode('ascii')
            if index and info >> 4 in (1,2) and visibility & 3 in (0,3):exports.add(text)
            if not index and info >> 4 == 1 and text.startswith('opente3_'):internal_imports.add(text)
    missing = REQUIRED - exports
    if missing or internal_imports:
        raise ValueError('Incomplete Nexus adapter: missing exports '+', '.join(sorted(missing))+
                         '; unresolved project functions '+', '.join(sorted(internal_imports)))
    needed = set(elf.dynamic().get('needed', []))
    if not {'libdl.so.2', 'libpthread.so.0'} <= needed:
        raise ValueError('Nexus adapter must declare its original firmware loader/thread dependencies')
    return {'required_exports':len(REQUIRED), 'exports':len(exports), 'dependencies':sorted(needed)}
