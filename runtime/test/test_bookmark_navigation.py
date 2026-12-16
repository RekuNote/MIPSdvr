"""Saved series follow original programme actions; recordings stay folders."""
import hashlib,os,struct,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from native_download_inventory import bookmark_projection
from mips_elf import MipsElf

class BookmarkNavigation(unittest.TestCase):
    def test_bookmark_retains_series_identity_and_episode_count_without_recording_folder(self):
        row=bookmark_projection(0x20000001,{'Type':'Series','Name':'Example','RecursiveItemCount':12},
            {'collectionId':'tivo:cl.536870913','createDate':'2026-12-16'},'tsn:test')
        self.assertFalse(row['isFolder']);self.assertEqual(row['count'],12)
        self.assertEqual(row['collectionType'],'series');self.assertEqual(row['attribute'],['tvSeries'])
        for field in ('recordingId','recordingFolderItemId','contentId'):self.assertNotIn(field,row)
    def test_supported_firmware_flag_routes_to_programme_actions(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',ROOT/'research/extracted/root'))
        path=firmware/'tvbin/haxeapps/tivo_tcdui/tcdui'
        if not path.is_file():self.skipTest('original tcdui fixture not supplied')
        elf=MipsElf(path.read_bytes())
        # MdoUtil.getFolderType reads MyShowsItem.isFolder (1422), casts its
        # boolean, and returns null for false. onExamineItem then selects its
        # existing goGroupActions slot540 instead of goGroupScreen slot536.
        expected={0x20e1898:0x2406058e,0x20e18a4:0x0320f809,0x20e18ac:0x10400070,
            0x1a3b16c:0x8f996794,0x1a3b184:0x10400018,0x1a3b1bc:0x8c590218,
            0x1a3b1f0:0x8c59021c}
        for address,word in expected.items():self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],word,hex(address))

if __name__=='__main__':unittest.main()
