"""Read finished recordings from the TiVo disk without changing it.

Only file contents are read, through the same disk view the firmware uses.
Nothing is locked or written, so recording and playback carry on.
Layouts: tools/mfstools/include (volume_header_64, zone_header_64, mfs_inode).
"""
import os
import struct
import zlib
from pathlib import Path

SECTOR=512
MAGIC=0xEBBAFEED,0x77353136  # Series3 and Premiere
INODE=0xD1231EBC
HASH=0x106d9
CHAINED,INLINE=0x80000000,0x40000000
STREAM=2


class MfsError(OSError):
    pass


class Volume:
    def __init__(self,folder,names=None):
        self.parts=[];self.zones=[];base=0;folder=Path(folder)
        try:
            first=os.open(folder/'sda10',os.O_RDONLY);head=os.pread(first,SECTOR,0);os.close(first)
            if struct.unpack_from('>I',head,4)[0] not in MAGIC:raise MfsError('Unsupported TiVo disk')
            listed=head[36:168].split(b'\0')[0].decode('ascii','replace').split()
            for name in names or [Path(value).name for value in listed]:
                if not name.startswith('sda') or not name[3:].isdigit():raise MfsError('Unexpected TiVo disk part')
                handle=os.open(folder/name,os.O_RDONLY);size=os.fstat(handle).st_size//SECTOR&~1023
                self.parts.append((base,base+size,handle));base+=size
            sector,=struct.unpack_from('>Q',head,208);seen=set()
            while sector and sector not in seen and len(seen)<64:
                seen.add(sector);zone=self.read(sector,1)
                following,=struct.unpack_from('>Q',zone,16);start,_,size=struct.unpack_from('>3Q',zone,40);kind,=struct.unpack_from('>I',zone,92)
                if kind==0:self.zones.append((start,size))
                sector=following if following!=0xdeadbeefdeadbeef else 0
            self.inodes=sum(size for _,size in self.zones)//2
            if not self.inodes:raise MfsError('No file table on the TiVo disk')
        except BaseException:
            self.close();raise

    def close(self):
        for _,_,handle in self.parts:os.close(handle)
        self.parts=[]

    def __enter__(self):return self
    def __exit__(self,*_):self.close()

    def read(self,sector,count):
        result=[]
        while count:
            part=next((row for row in self.parts if row[0]<=sector<row[1]),None)
            if not part:raise MfsError('Outside the TiVo disk')
            size=min(count,part[1]-sector);data=os.pread(part[2],size*SECTOR,(sector-part[0])*SECTOR)
            if len(data)!=size*SECTOR:raise MfsError('Short read from the TiVo disk')
            result.append(data);count-=size;sector+=size
        return b''.join(result)

    def _inode(self,number):
        sector=number*2
        for start,size in self.zones:
            if sector<size:break
            sector-=size
        for copy in (0,1):
            data=self.read(start+sector+copy,1)
            if zlib.crc32(data[:48]+b'\xde\xad\xf0\x0d'+data[52:],0xffffffff)^0xffffffff==struct.unpack_from('>I',data,48)[0]:return data
        raise MfsError('Damaged file entry')

    def open(self,fsid):
        number=first=fsid*HASH&0xffffffff&self.inodes-1
        for _ in range(4096):
            data=self._inode(number);found,references=struct.unpack_from('>2I',data);flags,blocks=struct.unpack_from('>2I',data,52)
            if found==fsid and references:return File(self,data,flags,blocks)
            number=(number+1)%self.inodes
            if not flags&CHAINED or number==first:break
        raise MfsError('The recording is no longer on the disk')


class File:
    def __init__(self,volume,data,flags,blocks):
        self.volume=volume;size,unit,used=struct.unpack_from('>3I',data,24);self.kind=data[40]
        self.size=size*unit if self.kind==STREAM else size;self.used=used*unit if self.kind==STREAM else size
        if struct.unpack_from('>I',data,44)[0]!=INODE or flags&INLINE or blocks>37:raise MfsError('Unsupported recording layout')
        self.runs=[];offset=0
        for n in range(blocks):
            sector,count=struct.unpack_from('>QI',data,60+12*n);self.runs.append((offset,sector,count));offset+=count*SECTOR
        self.space=offset

    def read(self,offset,size):
        size=max(0,min(size,self.space-offset));result=[];wanted=size;skip=offset%SECTOR;offset-=skip;size+=skip
        while size>0:
            start,sector,count=next(row for row in self.runs if row[0]<=offset<row[0]+row[2]*SECTOR)
            inside=(offset-start)//SECTOR;length=min((size+SECTOR-1)//SECTOR,count-inside)
            result.append(self.volume.read(sector+inside,length));offset+=length*SECTOR;size-=length*SECTOR
        return b''.join(result)[skip:skip+wanted]


CHUNK,PACKET=131072,188
ROOM=(CHUNK-16)//PACKET*PACKET
NULL=bytes((0x47,0x1f,0xff,0x10))+bytes((0xff,))*184


def _section(pid,body):
    value=0xffffffff;body=bytes((body[0],0xb0|len(body)+3>>8,len(body)+3&255))+body[1:]
    for byte in body:
        value^=byte<<24
        for _ in range(8):value=(value<<1^0x04c11db7 if value&0x80000000 else value<<1)&0xffffffff
    return (bytes((0x47,0x40|pid>>8,pid&255,0x10,0))+body+struct.pack('>I',value)).ljust(PACKET,bytes((0xff,)))


def _kind(payload):
    """MPEG-TS stream type of an elementary stream, from its first bytes."""
    if payload[:3]!=bytes((0,0,1)):return None
    stream=payload[3];data=payload[9+payload[8]:] if len(payload)>9 else b''
    if 0xe0<=stream<=0xef:
        at=data.find(bytes((0,0,1)))
        if at<0 or at+3>=len(data):return None
        return 2 if data[at+3] in (0xb3,0,0xb8) else 0x1b
    if len(data)<2:return None
    if data[:2]==bytes((0x0b,0x77)):return 0x81
    if data[0]==0xff and data[1]&0xe0==0xe0:return 0x0f if data[1]&0x06==0 else 4
    return None


class Recording:
    """A recording's parts as one plain MPEG-TS file with random access.

    The disk keeps the stream in 128 KB chunks of about 694 packets between a
    short header and an index. Null packets fill each chunk to the same length,
    so any position can be found without reading what is before it.
    """
    def __init__(self,files):
        self.files=[(file,file.used//CHUNK-1) for file in files if file.kind==STREAM and file.used>CHUNK]
        self.chunks=sum(count for _,count in self.files);self.size=self.chunks*ROOM
        if not self.chunks:raise MfsError('The recording is empty')
        self.tables=b'';self.tables=self._tables()

    def _tables(self):
        """The programme tables, which the disk does not keep in the stream."""
        found={}
        for number in range(min(24,self.chunks)):
            data=self.chunk(number)
            for at in range(0,len(data),PACKET):
                pid=(data[at+1]&31)<<8|data[at+2]
                if pid in (0,0x1fff) or pid in found or not data[at+1]&0x40:continue
                start=at+4+(data[at+4]+1 if data[at+3]&0x20 else 0);kind=_kind(data[start:at+PACKET])
                if kind:found[pid]=kind
            if any(kind in (2,0x1b) for kind in found.values()) and len(found)>1:break
        video=[row for row in found.items() if row[1] in (2,0x1b)];sound=[row for row in found.items() if row[1] not in (2,0x1b)]
        if not video:return b''
        table=next(pid for pid in range(0x1000,0x1fff) if pid not in found)
        rows=b''.join(struct.pack('>BHH',kind,0xe000|pid,0xf000) for pid,kind in video[:1]+sound)
        return (_section(0,struct.pack('>BHBBBHH',0,1,0xc1,0,0,1,0xe000|table))+
                _section(table,struct.pack('>BHBBBHH',2,1,0xc1,0,0,0xe000|video[0][0],0xf000)+rows))

    def chunk(self,number):
        for file,count in self.files:
            # Chunk 0 of each file is its index.
            if number<count:data=file.read((number+1)*CHUNK,CHUNK);break
            number-=count
        version,kind,start,length=struct.unpack_from('>xxH3I',data);body=b''
        if version==kind==1 and 16<=start<=256 and start+length<=CHUNK and length and not length%PACKET and data[start]==0x47:
            body=data[start:start+length]
        if len(body)+len(self.tables)<=ROOM:body=self.tables+body
        return body+NULL*((ROOM-len(body))//PACKET)

    def read(self,offset,size):
        result=[];size=max(0,min(size,self.size-offset))
        while size:
            data=self.chunk(offset//ROOM)[offset%ROOM:][:size];result.append(data);offset+=len(data);size-=len(data)
        return b''.join(result)
