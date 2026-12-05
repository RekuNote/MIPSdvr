"""Bounded codec for the firmware's self-describing TvBus IDL v1 wire format.

The original tvidl serializer supplies the regression fixtures. Known nested
structs have a length prefix; ANYSTRUCT embeds a complete typed envelope.
"""
import struct
from idl_registry import load


class WireError(ValueError):
    pass


class Reader:
    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, count):
        if count < 0 or self.at+count > len(self.data):
            raise WireError('Truncated IDL value')
        value=self.data[self.at:self.at+count];self.at+=count
        return value

    def number(self, code):
        return struct.unpack('>'+code,self.take(struct.calcsize(code)))[0]

    def block(self):
        return Reader(self.take(self.number('I')))

    def finish(self):
        if self.at != len(self.data):raise WireError('Trailing IDL bytes')


class Codec:
    def __init__(self, path='research/extracted/root/tvlib/idl/all.tvbin'):
        self.types=load(path)
        self.names={value['name']:key for key,value in self.types.items()}

    def decode(self, data):
        if len(data)>65536:raise WireError('IDL record exceeds transport bound')
        reader=Reader(data);result=self.envelope(reader,0);reader.finish()
        return result

    def envelope(self, reader, depth):
        magic,kind,checksum,size=struct.unpack('>4I',reader.take(16))
        definition=self.types.get(kind,{})
        if magic!=0x12340003 or definition.get('kind')!='struct' or checksum!=int(definition['checksum'],16):
            raise WireError('Unrecognized IDL envelope')
        payload=Reader(reader.take(size));result=self.read_struct(kind,payload,depth+1);payload.finish()
        return result

    def read_struct(self, kind, reader, depth):
        if depth>24:raise WireError('IDL nesting exceeds bound')
        definition=self.types[kind];result={'.type':definition['name']}
        for member in definition['members']:
            value=self.read_value(member['types'],reader,depth)
            if value is not None:result[member['name']]=value
        return result

    def read_value(self, types, reader, depth):
        kind=types[0]
        if kind==9:
            present=reader.number('B')
            if present not in (0,1):raise WireError('Invalid optional presence flag')
            return self.read_value(types[1:],reader,depth) if present else None
        if kind==8:
            count=reader.number('I')
            if count>4096:raise WireError('IDL sequence exceeds bound')
            return [self.read_value(types[1:],reader,depth) for _ in range(count)]
        if kind==10:
            block=reader.block();result=self.read_struct(types[1],block,depth+1);block.finish();return result
        if kind==14:return self.envelope(reader,depth+1)
        if kind==7:
            size=reader.number('I')
            if size>32768:raise WireError('IDL string exceeds bound')
            value=reader.take(size)
            if not value.endswith(b'\0') or b'\0' in value[:-1]:raise WireError('Invalid IDL string')
            return value[:-1].decode('utf-8')
        if kind==13:
            value=reader.number('B')
            if value not in (0,1):raise WireError('Invalid IDL boolean')
            return bool(value)
        codes={1:'h',2:'H',3:'i',4:'I',5:'q',6:'Q',11:'i',12:'B'}
        if kind not in codes:raise WireError('Unsupported IDL scalar')
        return reader.number(codes[kind])

    def encode(self, value):
        return self.write_envelope(value,0)

    def write_envelope(self,value,depth):
        kind=self.names[value['.type']];definition=self.types[kind]
        payload=self.write_struct(kind,value,depth+1)
        result=struct.pack('>4I',0x12340003,kind,int(definition['checksum'],16),len(payload))+payload
        if len(result)>65536:raise WireError('IDL record exceeds transport bound')
        return result

    def write_struct(self, kind, value, depth):
        if depth>24:raise WireError('IDL nesting exceeds bound')
        result=[]
        for member in self.types[kind]['members']:
            name,types=member['name'],member['types']
            if name not in value and types[0]!=9:raise WireError('Missing required IDL field '+name)
            result.append(self.write_value(types,value.get(name),depth))
        return b''.join(result)

    def write_value(self, types, value, depth):
        kind=types[0]
        if kind==9:return b'\0' if value is None else b'\1'+self.write_value(types[1:],value,depth)
        if kind==8:
            if len(value)>4096:raise WireError('IDL sequence exceeds bound')
            return struct.pack('>I',len(value))+b''.join(self.write_value(types[1:],v,depth) for v in value)
        if kind==10:
            body=self.write_struct(types[1],value,depth+1)
            return struct.pack('>I',len(body))+body
        if kind==14:return self.write_envelope(value,depth+1)
        if kind==7:
            body=value.encode('utf-8')+b'\0'
            if len(body)>32768 or b'\0' in body[:-1]:raise WireError('Invalid IDL string')
            return struct.pack('>I',len(body))+body
        if kind==11 and isinstance(value,str):value=self.types[types[1]]['values'][value]
        codes={1:'h',2:'H',3:'i',4:'I',5:'q',6:'Q',11:'i',12:'B',13:'B'}
        if kind not in codes:raise WireError('Unsupported IDL scalar')
        return struct.pack('>'+codes[kind],value)
