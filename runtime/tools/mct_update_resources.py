"""Read signed software resources from an MCT, without loading Windows code.

Only the uncompressed .NET single-file main assembly is supported. Embedded
installer images, factory seeds and user resources are never extracted.
Offsets are untrusted until checked against their containing binary structure.
"""
import hashlib
import mmap
import os
import shutil
import struct
from pathlib import Path

from usb_update_manifest import InvalidRelease, PUBLIC_KEY, RELEASE, SIGNATURE, read_release, version_key

MAX_MCT = 1024**3
BUNDLE_MARKER = bytes.fromhex('8b1202b96a612038727b930214d7a03213f5b9e6efae3318ee3b2dce24b36aae')
PREFIX = 'bundle/payload/'


def require(condition, message='Invalid Media Creation Tool structure'):
    if not condition:
        raise InvalidRelease(message)


def resource_index(data):
    """Return bounded (file offset, length) pairs for embedded CLI resources."""
    length = len(data)
    require(0 < length <= MAX_MCT)

    def unpack(fmt, offset, lower=0, upper=length):
        size = struct.calcsize(fmt)
        require(lower <= offset <= upper-size)
        return struct.unpack_from(fmt, data, offset)

    def string7(offset):
        size = shift = 0
        for _ in range(5):
            byte, = unpack('<B', offset); offset += 1
            size |= (byte & 127) << shift
            if byte < 128:
                require(size <= 4096 and offset+size <= length)
                return data[offset:offset+size].decode('utf-8'), offset+size
            shift += 7
        raise InvalidRelease('Invalid Media Creation Tool bundle string')

    marker = data.find(BUNDLE_MARKER)
    require(marker >= 8, 'Missing Media Creation Tool bundle marker')
    header, = unpack('<Q', marker-8)
    major, minor, count = unpack('<IIi', header)
    require((major, minor) == (6, 0) and 0 < count <= 4096)
    _, cursor = string7(header+12)
    cursor += 40
    entries = {}
    for _ in range(count):
        offset, size, compressed, kind = unpack('<qqqB', cursor); cursor += 25
        name, cursor = string7(cursor)
        require(0 < offset <= length and 0 <= size and 0 <= compressed)
        require(offset+(compressed or size) <= length and name not in entries)
        entries[name] = (offset, size, compressed, kind)
    candidates = [row for name, row in entries.items()
                  if name.casefold() in ('mipsdvr media creation tool.dll', 'mipsdvr.media.creation.tool.dll')]
    require(len(candidates) == 1, 'Missing unique Media Creation Tool assembly')
    base, assembly_size, compressed, _ = candidates[0]
    require(compressed == 0, 'Compressed Media Creation Tool assembly is unsupported')

    def within(offset, size=1):
        require(base <= offset <= base+assembly_size-size)
        return offset

    def pe(fmt, offset):
        return unpack(fmt, offset, base, base+assembly_size)

    require(data[base:base+2] == b'MZ')
    pe_offset, = pe('<I', base+0x3c); coff = base+pe_offset+4
    within(coff-4, 4)
    require(data[coff-4:coff] == b'PE\0\0')
    _, section_count, _, _, _, optional_size, _ = pe('<HHIIIHH', coff)
    require(0 < section_count <= 96)
    optional = coff+20
    magic, = pe('<H', optional)
    require(magic in (0x10b, 0x20b))
    directory = optional+(112 if magic == 0x20b else 96)
    require(directory+15*8 <= optional+optional_size)
    sections = []
    for i in range(section_count):
        row = optional+optional_size+i*40
        virtual_size, rva, raw_size, raw = pe('<IIII', row+8)
        within(base+raw, raw_size)
        sections.append((rva, raw, raw_size))

    def address(rva, size):
        matches = [within(base+raw+rva-start, size) for start, raw, raw_size in sections
                   if start <= rva and rva+size <= start+raw_size]
        require(len(matches) == 1, 'Ambiguous or invalid Media Creation Tool RVA')
        return matches[0]

    cli_rva, cli_size = pe('<II', directory+14*8)
    require(cli_size >= 72)
    cli = address(cli_rva, 72)
    metadata_rva, metadata_size = pe('<II', cli+8)
    resource_rva, resource_size = pe('<II', cli+24)
    resources = address(resource_rva, resource_size)
    metadata = address(metadata_rva, metadata_size)

    def meta(fmt, offset):
        return unpack(fmt, offset, metadata, metadata+metadata_size)

    require(data[metadata:metadata+4] == b'BSJB')
    version_size, = meta('<I', metadata+12)
    cursor = metadata+16+version_size
    _, stream_count = meta('<HH', cursor); cursor += 4
    require(0 < stream_count <= 16)
    heaps = {}
    for _ in range(stream_count):
        offset, size = meta('<II', cursor); cursor += 8
        end = data.find(b'\0', cursor, min(cursor+32, metadata+metadata_size))
        require(end >= cursor)
        name = data[cursor:end].decode('ascii')
        cursor = (end+4) & ~3
        require(offset+size <= metadata_size and name not in heaps)
        heaps[name] = (metadata+offset, size)
    tables, table_size = heaps.get('#~', heaps.get('#-', (0, 0)))
    require(tables and '#Strings' in heaps)

    def table(fmt, offset):
        return unpack(fmt, offset, tables, tables+table_size)

    _, _, _, heap_flags, _, valid, _ = table('<IBBBBQQ', tables)
    cursor = tables+24; rows = {}
    for number in range(64):
        if valid & (1 << number):
            rows[number], = table('<I', cursor); cursor += 4
    s = 4 if heap_flags & 1 else 2
    g = 4 if heap_flags & 2 else 2
    b = 4 if heap_flags & 4 else 2

    def index(number):
        return 4 if rows.get(number, 0) >= 65536 else 2

    def coded(bits, *numbers):
        return 4 if max((rows.get(n, 0) for n in numbers), default=0) >= (1 << (16-bits)) else 2

    tdor = coded(2, 2, 1, 27); implementation = coded(2, 38, 35, 39)
    sizes = [2+s+3*g, coded(2, 0, 26, 35, 1)+2*s,
             4+2*s+tdor+index(4)+index(6), index(4), 2+s+b,
             index(6), 8+s+b+index(8), index(8), 4+s, index(2)+tdor,
             coded(3, 2, 1, 26, 6, 27)+s+b, 2+coded(2, 4, 8, 23)+b,
             coded(5, 6, 4, 1, 2, 8, 9, 10, 0, 14, 23, 20, 17, 26, 27,
                   32, 35, 38, 39, 40, 42, 44, 43)+coded(3, 6, 10)+b,
             coded(1, 4, 8)+b, 2+coded(2, 2, 6, 32)+b, 6+index(2),
             4+index(4), b, index(2)+index(20), index(20), 2+s+tdor,
             index(2)+index(23), index(23), 2+s+b, 2+index(6)+coded(1, 20, 23),
             index(2)+2*coded(1, 6, 10), s, b, 2+coded(1, 4, 6)+s+index(26),
             4+index(4), 8, 4, 16+b+2*s, 4, 12, 12+b+2*s+b,
             4+index(35), 12+index(35), 4+s+b, 8+2*s+implementation, 8+s+implementation]
    for number in range(40):
        cursor += rows.get(number, 0)*sizes[number]
    require(cursor+rows.get(40, 0)*sizes[40] <= tables+table_size)
    require(0 < rows.get(40, 0) <= 16384)
    strings, strings_size = heaps['#Strings']; result = {}; names = set()
    fmt = '<II'+('I' if s == 4 else 'H')+('I' if implementation == 4 else 'H')
    for i in range(rows[40]):
        offset, flags, name_index, impl = table(fmt, cursor+i*sizes[40])
        require(name_index < strings_size)
        end = data.find(b'\0', strings+name_index, min(strings+strings_size, strings+name_index+4097))
        require(end >= strings+name_index)
        name = data[strings+name_index:end].decode('utf-8').replace('\\', '/')
        require(name not in names); names.add(name)
        if impl:
            continue
        require(offset+4 <= resource_size)
        size, = pe('<I', resources+offset)
        require(offset+4+size <= resource_size)
        result[name] = (resources+offset+4, size)
    return result


def extract_software(exe, target, current, firmware, *, expected=None, public_key=PUBLIC_KEY, progress=None):
    """Authenticate the manifest before extracting its allowlisted software."""
    target = Path(target)
    require(0 < Path(exe).stat().st_size <= MAX_MCT)
    target.mkdir(mode=0o700)
    try:
        with Path(exe).open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            rows = resource_index(data)

            def copy(name, limit, digest=None):
                offset, size = rows.get(PREFIX+name, (-1, -1))
                require(0 <= size <= limit and offset >= 0, 'Missing or oversized signed software resource')
                destination = target/name; destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                checksum = hashlib.sha256()
                with destination.open('xb') as output:
                    for start in range(offset, offset+size, 1024*1024):
                        block = data[start:min(start+1024*1024, offset+size)]
                        output.write(block); checksum.update(block)
                        if progress:progress(len(block))
                    output.flush(); os.fsync(output.fileno())
                destination.chmod(0o600)
                require(digest is None or checksum.hexdigest() == digest, 'Downloaded software checksum mismatch')
                return size

            copy(RELEASE, 512*1024); copy(SIGNATURE, 4096)
            release = read_release(target, current, firmware=firmware, public_key=public_key, verify_files=False)
            require(expected is None or version_key(release) == version_key(expected),
                    'Signed software version differs from the confirmed release')
            require(shutil.disk_usage(target).free >= release['bytes']+512*1024**2,
                    'Insufficient space for the downloaded update')
            for row in release['files']:
                require(copy(row['path'], row['size'], row['sha256']) == row['size'],
                        'Downloaded software resource size differs')
            return read_release(target, current, firmware=firmware, public_key=public_key)
    except (UnicodeError, KeyError, struct.error, OverflowError) as error:
        raise InvalidRelease('Invalid Media Creation Tool metadata') from error
