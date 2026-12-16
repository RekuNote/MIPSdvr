"""A large mostly empty personal VHD must not allocate its full disk size."""
import gzip,hashlib,importlib.util,pathlib,tempfile,unittest
path=pathlib.Path(__file__).resolve().parents[1]/'packaging/debian/deploy.py'
spec=importlib.util.spec_from_file_location('image_deploy',path)
deploy=importlib.util.module_from_spec(spec);spec.loader.exec_module(deploy)

class UserImageDeploy(unittest.TestCase):
 def test_sparse_verified_copy_preserves_bytes_and_never_overwrites(self):
  data=b'\0'*(16*1024**2)+b'owner footer'+b'\0'*512
  record={'source_bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
  with tempfile.TemporaryDirectory() as directory:
   root=pathlib.Path(directory);source=root/'owner.gz';target=root/'owner.vhd'
   with gzip.open(source,'wb') as output:output.write(data)
   deploy.expand_image(source,target,record)
   self.assertEqual(target.read_bytes(),data)
   if hasattr(target.stat(),'st_blocks'):self.assertLess(target.stat().st_blocks*512,len(data)//2)
   with self.assertRaises(FileExistsError):deploy.expand_image(source,target,record)
   self.assertEqual(target.read_bytes(),data)
 def test_bad_hash_and_size_remove_only_new_partial_output(self):
  data=b'personal image';digest=hashlib.sha256(data).hexdigest()
  with tempfile.TemporaryDirectory() as directory:
   root=pathlib.Path(directory);source=root/'owner.gz';target=root/'owner.vhd'
   with gzip.open(source,'wb') as output:output.write(data)
   for record in ({'source_bytes':len(data),'sha256':'0'*64},
                  {'source_bytes':len(data)-1,'sha256':digest},
                  {'source_bytes':len(data)+1,'sha256':digest}):
    with self.assertRaises(RuntimeError):deploy.expand_image(source,target,record)
    self.assertFalse(target.exists())
   self.assertTrue(source.exists())

if __name__=='__main__':unittest.main()
