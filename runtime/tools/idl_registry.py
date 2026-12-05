"""Read the original self-describing TvBus registry in tvlib/idl/all.tvbin."""
import argparse
import json
from pathlib import Path
import struct


class RegistryError(ValueError):
    pass


class Reader:
    def __init__(self, data, offset=0):
        self.data, self.offset, self.position = data, offset, 0

    def take(self, length):
        if not 0 <= length <= len(self.data) - self.position:
            raise RegistryError(f'Truncated registry at {self.offset + self.position:#x}')
        start = self.position
        self.position += length
        return self.data[start:self.position]

    def number(self, signed=False):
        return struct.unpack('>i' if signed else '>I', self.take(4))[0]

    def string(self):
        data = self.take(self.number())
        if not data or data[-1] or b'\0' in data[:-1]:
            raise RegistryError('Invalid registry string')
        return data[:-1].decode('utf-8')

    def block(self):
        size = self.number()
        return Reader(self.take(size), self.offset + self.position - size)

    def count(self):
        value = self.number()
        if value > (len(self.data) - self.position) // 4:
            raise RegistryError('Invalid registry vector length')
        return value

    def finish(self):
        if self.position != len(self.data):
            raise RegistryError(f'Trailing registry bytes at {self.offset + self.position:#x}')


def load(path):
    data = Path(path).read_bytes()
    stream = Reader(data)
    definitions = {}
    while stream.position < len(data):
        offset = stream.position
        magic, kind, checksum, size = struct.unpack('>4I', stream.take(16))
        if magic != 0x12340003 or kind not in (0x10002, 0x10004, 0x10009):
            raise RegistryError(f'Unknown registry envelope at {offset:#x}')
        body = Reader(stream.take(size), offset + 16)
        number, name, fingerprint = body.number(), body.string(), body.number()
        record = dict(id=number, name=name, checksum=hex(fingerprint), offset=hex(offset))
        if number in definitions:
            raise RegistryError(f'Duplicate IDL definition {number:#x}')
        if kind == 0x10002:
            record['kind'], record['members'] = 'struct', []
            for _ in range(body.count()):
                member = body.block()
                field = dict(name=member.string())
                field['types'] = [member.number() for _ in range(member.count())]
                member.finish()
                record['members'].append(field)
        elif kind == 0x10004:
            record['kind'], record['flags'], record['values'] = 'enum', body.number(), {}
            for _ in range(body.count()):
                item = body.block()
                label = item.string()
                record['values'][label] = item.number(signed=True)
                item.finish()
        else:
            record['kind'], record['states'] = 'protocol', []
            for _ in range(body.count()):
                state = body.block()
                entry = dict(name=state.string(), transitions=[])
                for _ in range(state.count()):
                    transition = state.block()
                    entry['transitions'].append(dict(direction=transition.number(),
                        event=transition.number(), target=transition.number(), bits=transition.number()))
                    transition.finish()
                state.finish()
                record['states'].append(entry)
        body.finish()
        definitions[number] = record
    return definitions


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('names', nargs='*')
    cli.add_argument('--source', type=Path, default=Path('research/extracted/root/tvlib/idl/all.tvbin'))
    cli.add_argument('--output', type=Path)
    args = cli.parse_args()
    definitions = load(args.source)
    selected = [r for r in definitions.values() if not args.names or
                any(n.lower() in r['name'].lower() or n == hex(r['id']) for n in args.names)]
    descriptors = definitions[0x10005]['values']
    type_names = {value: name for name, value in descriptors.items()}
    for record in selected:
        for member in record.get('members', []):
            member['type_names'] = [definitions[v]['name'] if v in definitions else type_names.get(v,str(v))
                                    for v in member['types']]
    output = json.dumps(selected,indent=2)
    if args.output: args.output.write_text(output+'\n')
    else: print(output)
