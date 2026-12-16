"""Read owner-created fixed/dynamic disks, including absent bitmap sectors."""
import gzip,hashlib,importlib.util,pathlib,struct,sys,tempfile,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'tools'))
from inspect_vhd import VHD

BLOCK=65536
def put32(data,at,value):struct.pack_into('>I',data,at,value)
def put64(data,at,value):struct.pack_into('>Q',data,at,value)
def checksum(data,at):
 put32(data,at,0);put32(data,at,~sum(data)&0xffffffff)
def disk():
 raw=bytearray(BLOCK*4)
 for number in range(1,5):
  at=number*512;raw[at:at+2]=b'PM';put32(raw,at+4,4)
  put32(raw,at+8,128 if number==4 else number);put32(raw,at+12,16 if number==4 else 1)
  name=b'Root 1' if number==4 else b'Map';raw[at+16:at+16+len(name)]=name
  kind=b'Ext2' if number==4 else b'Image';raw[at+48:at+48+len(kind)]=kind
 raw[BLOCK:2*BLOCK]=b'M'*BLOCK;raw[BLOCK:BLOCK+4]=b'sqsh'
 return raw
def footer(kind):
 data=bytearray(512);data[:8]=b'conectix';put32(data,8,2);put32(data,12,0x10000)
 put64(data,16,512 if kind==3 else 0xffffffffffffffff)
 put64(data,40,BLOCK*4);put64(data,48,BLOCK*4);put32(data,60,kind)
 data[68:84]=bytes(range(16));checksum(data,64);return data
def image(kind=3,partial=False):
 raw=disk()
 if kind==2:return raw+footer(2)
 data=bytearray(2048);data[:512]=footer(3)
 header=bytearray(1024);header[:8]=b'cxsparse';put64(header,8,0xffffffffffffffff)
 put64(header,16,1536);put32(header,24,0x10000);put32(header,28,4);put32(header,32,BLOCK);checksum(header,36)
 data[512:1536]=header
 for index in range(4):put32(data,1536+4*index,(2048+index*(BLOCK+512))//512 if index<2 else 0xffffffff)
 for index in range(2):
  bitmap=bytearray(b'\xff'*512)
  if partial and index==1:bitmap[0]&=0xbf
  data+=bitmap+raw[index*BLOCK:(index+1)*BLOCK]
 return data+footer(3)

class UserVhd(unittest.TestCase):
 def read(self,data,check):
  with tempfile.TemporaryDirectory() as directory:
   path=pathlib.Path(directory)/'owner.vhd';path.write_bytes(data)
   before=hashlib.sha256(path.read_bytes()).hexdigest();source=VHD(path)
   try:check(source)
   finally:source.f.close()
   self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),before)
 def test_fixed_and_dynamic_have_identical_disk_coordinates(self):
  for kind in (2,3):
   def check(source):
    self.assertEqual(source.read(0,BLOCK*4),disk())
    self.assertEqual(source.partitions()[-1]['name'],'Root 1')
    self.assertEqual(source.partitions()[-1]['start'],128)
    self.assertEqual(source.read(source.size,0),b'')
    for off,size in ((-1,1),(source.size,1),(0,-1)):
     with self.assertRaises(ValueError):source.read(off,size)
   self.read(image(kind),check)
 def test_unset_bitmap_sector_hides_residual_physical_data(self):
  def check(source):
   self.assertEqual(source.read(BLOCK+500,540),b'M'*12+b'\0'*512+b'M'*16)
   self.assertEqual(source.read(2*BLOCK-4,12),b'M'*4+b'\0'*8)
  self.read(image(partial=True),check)
 @unittest.skipUnless(importlib.util.find_spec('indexed_gzip'),'indexed_gzip is required for the live USB transport')
 def test_live_gzip_transport_and_saved_index_accept_both_kinds(self):
  for kind in (2,3):
   with tempfile.TemporaryDirectory() as directory:
    path=pathlib.Path(directory)/'owner.vhd.gz'
    with gzip.open(path,'wb') as stream:stream.write(image(kind))
    source=VHD(path)
    try:
     self.assertEqual(source.read(0,BLOCK*4),disk())
     source.f.export_index(str(path)+'.gzidx')
    finally:source.f.close()
    source=VHD(path)
    try:self.assertEqual(source.partitions()[-1]['name'],'Root 1')
    finally:source.f.close()
 def test_invalid_footer_header_and_bat_are_rejected(self):
  samples=[]
  bad=image();bad[-512]^=1;samples.append(bad)
  bad=image();bad[512+100]^=1;samples.append(bad)
  bad=image();put32(bad,1536,0xfffffffe);samples.append(bad)
  bad=image(2);put32(bad,len(bad)-512+60,4);end=bad[-512:];checksum(end,64);bad[-512:]=end;samples.append(bad)
  for data in samples:
   with tempfile.TemporaryDirectory() as directory:
    path=pathlib.Path(directory)/'bad.vhd';path.write_bytes(data)
    with self.assertRaises(ValueError):VHD(path)
 def test_partition_bounds_and_map_count_are_enforced(self):
  data=image(2);put32(data,4*512+12,0xffffffff)
  self.read(data,lambda source:self.assertRaises(ValueError,source.partitions))
  data=image(2);put32(data,2*512+4,5)
  self.read(data,lambda source:self.assertRaises(ValueError,source.partitions))

if __name__=='__main__':unittest.main()
