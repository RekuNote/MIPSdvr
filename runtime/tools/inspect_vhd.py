"""Read-only dynamic VHD/APM inspector; never expands the virtual disk."""
import struct, json, pathlib, sys, os
class VHD:
    def __init__(self, path):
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
        self.f.seek(-512,2); footer=self.f.read(512)
        assert footer[:8]==b'conectix'
        self.size=struct.unpack_from('>Q',footer,48)[0]
        self.kind=struct.unpack_from('>I',footer,60)[0]
        self.f.seek(struct.unpack_from('>Q',footer,16)[0]); h=self.f.read(1024)
        assert h[:8]==b'cxsparse'
        tab=struct.unpack_from('>Q',h,16)[0]; n,self.block=struct.unpack_from('>II',h,28)
        self.bitmap=((self.block//512+7)//8+511)//512*512
        self.f.seek(tab); self.bat=struct.unpack('>'+str(n)+'I',self.f.read(n*4));self.checked=set()
    def read(self, off, length):
        out=bytearray()
        while length:
            i,j=divmod(off,self.block); n=min(length,self.block-j); sec=self.bat[i]
            if sec==0xffffffff: out.extend(bytes(n))
            else:
                if sec not in self.checked:
                    self.f.seek(sec*512)
                    assert self.f.read(self.bitmap)==b'\xff'*self.bitmap, 'Partially populated VHD bitmap is not supported'
                    self.checked.add(sec)
                self.f.seek(sec*512+self.bitmap+j); out.extend(self.f.read(n))
            off+=n; length-=n
        return bytes(out)
    def partitions(self):
        out=[]
        for i in range(1,64):
            b=self.read(i*512,512)
            if b[:2]!=b'PM': break
            start,count=struct.unpack_from('>II',b,8)
            out.append(dict(index=i,start=start,sectors=count,name=b[16:48].split(b'\0')[0].decode(),type=b[48:80].split(b'\0')[0].decode(),magic=self.read(start*512,16).hex()))
        return out
if __name__=='__main__':
    v=VHD(sys.argv[1]); parts=v.partitions(); print(json.dumps(dict(size=v.size,block=v.block,partitions=parts),indent=2))
    if len(sys.argv)>2:
        dest=pathlib.Path(sys.argv[2]); dest.mkdir(parents=True,exist_ok=True)
        for p in parts:
            if p['type']!='MFS' and p['sectors']<2000000:
                with open(dest/f"partition-{p['index']}.bin",'wb') as f:
                    for j in range(0,p['sectors']*512,1024*1024): f.write(v.read(p['start']*512+j,min(1024*1024,p['sectors']*512-j)))
