"""Read-only exploratory MFS inode/directory extraction from a dynamic VHD.
Uses MFS Tools inode layouts and validates each accepted inode CRC.
This is an exploratory scanner, not a complete MFS implementation.
"""
from inspect_vhd import VHD
import struct,mmap,json,pathlib,sys,re,zlib
v=VHD(sys.argv[1]);dest=pathlib.Path(sys.argv[2]);dest.mkdir(parents=True,exist_ok=True)
parts=[p for p in v.partitions() if p['type']=='MFS'];vol=[];base=0
for p in parts:
 n=p['sectors']&~1023;vol.append((base,base+n,p['start']));base+=n
def read(sector,count):
 out=bytearray()
 while count:
  a,b,start=next(x for x in vol if x[0]<=sector<x[1]);n=min(count,b-sector)
  out+=v.read((start+sector-a)*512,n*512);count-=n;sector+=n
 return bytes(out)
nodes={}
with mmap.mmap(v.f.fileno(),0,access=mmap.ACCESS_READ) as m:
 for sig,endian,bits in [(b'\x91\x23\x1e\xbc','>',32),(b'\xd1\x23\x1e\xbc','>',64),(b'\xbc\x1e\x23\x91','<',32),(b'\xbc\x1e\x23\xd1','<',64)]:
  pos=0
  while True:
   pos=m.find(sig,pos)
   if pos<0:break
   off=pos-44;pos+=4
   if off<0 or off%512:continue
   b=m[off:off+512];fsid,ref=struct.unpack_from(endian+'II',b)
   size=struct.unpack_from(endian+'I',b,24)[0];flags,nb=struct.unpack_from(endian+'II',b,52)
   crc=zlib.crc32(b[:48]+bytes.fromhex('deadf00d')+b[52:],0xffffffff)^0xffffffff
   if fsid and ref and b[40] in (1,2,4,8) and nb<57 and crc==struct.unpack_from(endian+'I',b,48)[0]:
    nodes.setdefault(fsid,dict(fsid=fsid,size=size,type=b[40],flags=flags,blocks=nb,bits=bits,endian=endian,offset=off,raw=b))
def data(node):
 b=node['raw'];size=node['size'];e=node['endian']
 if node['flags']&0x40000000:return b[60:60+size]
 out=bytearray()
 for i in range(node['blocks']):
  fmt='QI' if node['bits']==64 else 'II';step=12 if node['bits']==64 else 8
  s,n=struct.unpack_from(e+fmt,b,60+i*step);out+=read(s,min(n,(size-len(out)+511)//512))
  if len(out)>=size:break
 return bytes(out[:size])
rows=[];seen=set()
def walk(fsid,path):
 if fsid not in nodes or fsid in seen:return
 seen.add(fsid);node=nodes[fsid];row={k:x for k,x in node.items() if k!='raw'};row['path']=path;rows.append(row)
 if node['type']==2 or node['size']>100_000_000:return
 try:b=data(node)
 except Exception as exc:row['error']=str(exc);return
 if node['type']==4:
  off=4
  while off+6<=len(b):
   child=struct.unpack_from(node['endian']+'I',b,off)[0];n=b[off+4]
   if n<6 or off+n>len(b):break
   name=b[off+6:off+n].split(b'\0')[0].decode('utf-8','replace');walk(child,path+'/'+name);off+=n
 else:
  name=re.sub(r'[^a-zA-Z0-9._/-]','_',path).lstrip('/');p=dest/'objects'/name
  if '..' in pathlib.PurePosixPath(name).parts:return
  p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b)
walk(1,'')
(dest/'mfs-tree.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
(dest/'inode-candidates.json').write_text(json.dumps([{k:x for k,x in n.items() if k!='raw'} for n in nodes.values()],indent=2),encoding='utf-8')
print('Inode candidates',len(nodes),'reachable objects',len(rows));print(json.dumps(rows[:30],indent=2))
