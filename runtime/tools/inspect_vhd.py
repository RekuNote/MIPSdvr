"""Read-only fixed/dynamic VHD/APM reader; never expands the virtual disk."""
import struct, json, pathlib, sys, os
class VHD:
    def __init__(self, path):
        self.f=None
        try:self._open(path)
        except BaseException:
            if self.f is not None:self.f.close()
            raise
    def _open(self,path):
        self.f=open(path,'rb')
        compressed=self.f.read(2)==b'\x1f\x8b';self.f.seek(0)
        if compressed:
            self.f.close()
            from indexed_gzip import IndexedGzipFile
            options={}
            index=pathlib.Path(str(pathlib.Path(path).resolve())+'.gzidx')
            if index.is_file():options['index_file']=str(index)
            self.f=IndexedGzipFile(str(path),**options)
            if not options:self.f.build_full_index()
        self.f.seek(0,2);self.physical_size=self.f.tell()
        if self.physical_size<512:self.f.close();raise ValueError('Truncated VHD footer')
        self.f.seek(-512,2); footer=self.f.read(512)
        if footer[:8]!=b'conectix' or not self.checksum(footer,64) or struct.unpack_from('>I',footer,12)[0]!=0x10000:
            self.f.close();raise ValueError('Invalid VHD footer')
        self.size=struct.unpack_from('>Q',footer,48)[0]
        self.kind=struct.unpack_from('>I',footer,60)[0]
        self.block=self.bitmap=0;self.bat=();self.bitmaps={}
        if not 0<self.size<=4*1024**4 or self.size%512:self.f.close();raise ValueError('Invalid VHD virtual size')
        if self.kind==2:
            if self.size!=self.physical_size-512:self.f.close();raise ValueError('Inconsistent fixed VHD size')
            return
        if self.kind!=3:self.f.close();raise ValueError('Only fixed/dynamic VHDs are supported; merge differencing images first')
        offset=struct.unpack_from('>Q',footer,16)[0]
        if offset%512:self.f.close();raise ValueError('Invalid dynamic VHD header offset')
        h=self.physical(offset,1024)
        if h[:8]!=b'cxsparse' or not self.checksum(h,36) or struct.unpack_from('>I',h,24)[0]!=0x10000:
            self.f.close();raise ValueError('Invalid dynamic VHD header')
        tab=struct.unpack_from('>Q',h,16)[0]; n,self.block=struct.unpack_from('>II',h,28)
        if (not 512<=self.block<=64*1024**2 or self.block&(self.block-1) or not 1<=n<=1024**2 or
                (self.size+self.block-1)//self.block>n or tab%512):
            self.f.close();raise ValueError('Invalid dynamic VHD block table')
        self.bitmap=((self.block//512+7)//8+511)//512*512
        self.bat=struct.unpack('>'+str(n)+'I',self.physical(tab,n*4))
        for sec in self.bat:
            if sec!=0xffffffff and sec*512+self.bitmap+self.block>self.physical_size-512:
                self.f.close();raise ValueError('VHD block points outside the file')
    @staticmethod
    def checksum(data,offset):
        return struct.unpack_from('>I',data,offset)[0]==(~(sum(data[:offset])+sum(data[offset+4:]))&0xffffffff)
    def physical(self,off,length):
        if off<0 or length<0 or off+length>self.physical_size-512:raise ValueError('VHD read exceeds the physical file')
        self.f.seek(off);data=self.f.read(length)
        if len(data)!=length:raise ValueError('Truncated VHD data')
        return data
    def read(self, off, length):
        if off<0 or length<0 or off+length>self.size:raise ValueError('VHD read exceeds the virtual disk')
        if self.kind==2:return self.physical(off,length)
        out=bytearray()
        while length:
            i,j=divmod(off,self.block); n=min(length,self.block-j); sec=self.bat[i]
            if sec==0xffffffff: out.extend(bytes(n))
            else:
                bitmap=self.bitmaps.get(i)
                if bitmap is None:
                    bitmap=self.physical(sec*512,self.bitmap)
                    if len(self.bitmaps)>=128:self.bitmaps.clear()
                    self.bitmaps[i]=bitmap
                if bitmap==b'\xff'*self.bitmap:
                    out.extend(self.physical(sec*512+self.bitmap+j,n))
                    off+=n;length-=n;continue
                # An absent sector is logically zero even if old physical
                # bytes remain in that allocated block. Honour partial maps.
                within=j;remaining=n
                while remaining:
                    sector=within//512;take=min(remaining,512-within%512)
                    out.extend(self.physical(sec*512+self.bitmap+within,take) if bitmap[sector//8]&(0x80>>(sector%8)) else bytes(take))
                    within+=take;remaining-=take
            off+=n; length-=n
        return bytes(out)
    def partitions(self):
        first=self.read(512,512)
        if first[:2]!=b'PM':raise ValueError('The VHD has no Apple partition map')
        map_count=struct.unpack_from('>I',first,4)[0]
        if not 1<=map_count<=128:raise ValueError('Invalid Apple partition count')
        out=[]
        for i in range(1,map_count+1):
            b=self.read(i*512,512)
            if b[:2]!=b'PM' or struct.unpack_from('>I',b,4)[0]!=map_count:raise ValueError('Invalid Apple partition entry')
            start,count=struct.unpack_from('>II',b,8)
            if (start+count)*512>self.size:raise ValueError('An Apple partition exceeds the virtual disk')
            out.append(dict(index=i,start=start,sectors=count,name=b[16:48].split(b'\0')[0].decode(),type=b[48:80].split(b'\0')[0].decode(),magic=self.read(start*512,min(16,count*512)).hex()))
        return out
if __name__=='__main__':
    v=VHD(sys.argv[1]); parts=v.partitions(); print(json.dumps(dict(size=v.size,block=v.block,partitions=parts),indent=2))
    if len(sys.argv)>2:
        dest=pathlib.Path(sys.argv[2]); dest.mkdir(parents=True,exist_ok=True)
        for p in parts:
            if p['type']!='MFS' and p['sectors']<2000000:
                with open(dest/f"partition-{p['index']}.bin",'wb') as f:
                    for j in range(0,p['sectors']*512,1024*1024): f.write(v.read(p['start']*512+j,min(1024*1024,p['sectors']*512-j)))
