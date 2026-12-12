"""Existing native/saved art reaches both original preview getter paths."""
from collections import Counter
import json,os,re,shutil,struct,subprocess,sys,tempfile,unittest
from pathlib import Path
PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'tools'))
from native_download_inventory import write_bookmark_previews
from mips_elf import MipsElf

class BookmarkPreview(unittest.TestCase):
    def test_receipt_only_contains_saved_collection_and_proxy_art(self):
        identity='tivo:cl.536870913'
        picture=dict(type='image',imageType='tvShowSeriesLogo',imageUrl='http://10.0.2.2:11405/art/123.jpg',width=480,height=360)
        row=dict(myShowsItemId=identity,collectionType='series',collectionForCollectionId=dict(
            type='collection',collectionId=identity,title='Family Guy',image=[picture],secret='excluded'))
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'existing.txt').write_text('native folder metadata')
            write_bookmark_previews({536870913:row},root)
            path=root/'536870913.bookmark.json';saved=json.loads(path.read_text())
            self.assertEqual(saved,dict(type='collection',collectionId=identity,collectionType='series',title='Family Guy',image=[picture]))
            stamp=path.stat().st_mtime_ns;write_bookmark_previews({536870913:row},root)
            self.assertEqual(path.stat().st_mtime_ns,stamp)
            row['collectionForCollectionId']['image']=[dict(picture,imageUrl='https://remote.example/art?token=secret')]
            write_bookmark_previews({536870913:row},root);self.assertFalse(path.exists())
            self.assertTrue((root/'existing.txt').exists())

    def test_original_factory_parser_and_getter_slots(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))
        elf=MipsElf((firmware/'tvbin/haxeapps/tivo_tcdui/tcdui').read_bytes())
        words={0x20f2014:(0x3c1c02a9,0x279cef18,0x0399e021,0x27bdff58),
               0x251ea50:(0x3c1c0263,0x279c2ba0,0x0399e021,0x27bdffc8),
               0x2d6a460:(0x3c1c01d8,0x279c9ea0,0x0399e021,0x27bdffb8),
               0x6a48d4:(0x27bdffe0,0xafbf0018,0xafbc0010,0x8c840000)}
        for address,expected in words.items():self.assertEqual(struct.unpack('>4I',elf.at(address,16)),expected)
        for address in (0x4540ddc,0x4a175c4):
            self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],0x2d6a460)
        for address in (0x4541110,0x4a13eb0,0x4a175c8,0x4a9cd88,0x4aeb3e0,0x4afa884):
            self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],0x2d6d470)
        self.assertEqual(0x4a17448+0x17c,0x4a175c4)
        # The true getter calls image factories directly, bypassing its
        # adjacent exported helper (+0x180) that the initial hook targeted.
        for address,expected in {0x4adcfdc:0x8ac79c,0x4adcfe0:0x8ae900,
                                 0x4adcfe4:0x8b0660,0x4adcfe8:0x8b0058}.items():
            self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],expected)
        # Original PgdImageInfo image array, folder bit, folder type and GC mark.
        for address,expected in {0x8aa8e4:0xae02002c,0x8aa8e8:0xa2130031,
                                 0x8aa8fc:0xae020008,0x3394490:0x2604002c,
                                 0x46cad78:0x33943f4,0x8a9790:0xac80002c}.items():
            self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],expected,hex(address))
        # Pin the original Collection/content image path, independently of
        # the fixture: fetch image key 12, convert that array, then bind it.
        # The MyShowsItem factory's key 265 is a separate category list.
        for address,expected in {0x8ad2c8:0x2406000c,0x8ad308:0x8f997820,
                                 0x4a8ee50:0x20f2014,0x8b0368:0x24060109}.items():
            self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],expected,hex(address))

    def test_original_image_factory_abi_and_dvr_forwarding(self):
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').exists():compiler='C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler)
        env=dict(os.environ,PATH=str(Path(compiler).parent)+os.pathsep+os.environ.get('PATH',''))
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/('test.exe' if os.name=='nt' else 'test')
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror','-Wno-unused-function',
                str(PROJECT/'test/test_bookmark_preview.c'),'-o',str(target)],env=env,check=True,capture_output=True,text=True)
            result=subprocess.run([str(target),folder],env=env,check=True,capture_output=True,text=True)
            self.assertIn('both original getters and DVR forwarding passed',result.stdout)
            paths=re.findall(r'OPENTE3_MYSHOWS_PREVIEW_PATH getter=([01]) stage=([a-z_]+) fields=(\d+)',result.stderr)
            self.assertTrue(paths)
            for path in ('0','1'):
                outcomes={stage for getter,stage,_ in paths if getter==path}
                self.assertTrue({'enter','complete','existing','no_receipt','collection_cast','applied'}<=outcomes)
            self.assertLessEqual(max(Counter((path,stage) for path,stage,_ in paths).values()),8)
            self.assertNotIn('tivo:',result.stderr)
            self.assertNotIn(folder,result.stderr)
            self.assertIn('OPENTE3_NATIVE_FOLDER_PREVIEW_COLLECTION_ART',result.stderr)

if __name__=='__main__':unittest.main()
