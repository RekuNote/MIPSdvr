"""Read the load map of the Premiere's 32-bit big-endian MIPS ELF files."""
import struct


class MipsElf:
    def __init__(self, data):
        self.data = data
        if len(data) < 52 or data[:7] != b"\x7fELF\x01\x02\x01":
            raise ValueError("expected big-endian ELF32")
        fields = struct.unpack_from(">HHIIIIIHHHHHH", data, 16)
        if fields[1] != 8:
            raise ValueError("expected MIPS ELF")
        self.entry, self.flags = fields[3], fields[6]
        ph_offset, ph_size, ph_count = fields[4], fields[8], fields[9]
        if ph_size != 32 or ph_offset + ph_size * ph_count > len(data):
            raise ValueError("invalid ELF program header table")
        self.headers = [
            struct.unpack_from(">8I", data, ph_offset + index * ph_size)
            for index in range(ph_count)
        ]

    def from_file(self, offset, length):
        if not 0 <= offset <= offset + length <= len(self.data):
            raise ValueError("ELF range extends past the file")
        return self.data[offset:offset + length]

    def at(self, address, length):
        for kind, offset, base, _, size, _, _, _ in self.headers:
            if kind == 1 and base <= address <= address + length <= base + size:
                return self.from_file(offset + address - base, length)
        raise ValueError(f"no file-backed load segment for {address:#x}+{length:#x}")

    @property
    def interpreter(self):
        for kind, offset, _, _, size, _, _, _ in self.headers:
            if kind == 3:
                return self.from_file(offset, size).split(b"\0", 1)[0].decode("ascii")
        return None

    def dynamic(self):
        for kind, offset, _, _, size, _, _, _ in self.headers:
            if kind == 2:
                contents = self.from_file(offset, size - size % 8)
                break
        else:
            return {}
        tags = {}
        for tag, value in struct.iter_unpack(">II", contents):
            if tag == 0:
                break
            tags.setdefault(tag, []).append(value)
        if 5 not in tags or 10 not in tags:
            return {}

        strings = self.at(tags[5][0], tags[10][0])

        def lookup(index):
            end = strings.index(0, index)
            return strings[index:end].decode("ascii")

        return {
            name: [lookup(index) for index in tags.get(tag, [])]
            for name, tag in (("needed", 1), ("rpath", 15), ("runpath", 29))
        }

