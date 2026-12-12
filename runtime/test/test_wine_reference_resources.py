"""Wine reference colours applied to finite original firmware resources."""
import configparser
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'tools'))
import appearance_resources as hd
import appearance_sd as sd
from central_menu_resources import LOCALES,load
from parse_brf import parse


def rgba(raw):return Image.open(io.BytesIO(raw)).convert('RGBA')


class WineReferenceResources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))

    def original(self,name):return (self.firmware/sd.ROOT/name).read_bytes()

    def test_four_original_sihost_tiles_have_smooth_wine_panel_and_original_tivo_shape(self):
        original_tiles=[];results=[]
        for tile in range(1,5):
            name=f'silicon/img/Hd/domestic/standard_background_720p_{tile}.png'
            raw=self.original(name);before=rgba(raw)
            result=rgba(sd.hd_menu_background_texture(raw,tile))
            self.assertEqual(before.size,(320,720));self.assertEqual(result.size,before.size)
            self.assertEqual(result.getchannel('A').tobytes(),before.getchannel('A').tobytes())
            self.assertEqual(self.original(name),raw)
            original_tiles.append(before);results.append(result)
            self.assertEqual(result.getpixel((200,179))[:3],hd.BORDER)
            self.assertEqual(result.getpixel((200,645))[:3],hd.BORDER)
            self.assertEqual(sd.ASSETS[name][0],'hd_menu_background')
        # Tile joins use one full-canvas gradient, so the native four slices
        # cannot acquire separate hotspots or one-pixel checker seams.
        for left,right in zip(results,results[1:]):
            for y in (0,100,200,360,600,700):
                self.assertTrue(all(abs(a-b)<=1 for a,b in zip(left.getpixel((319,y))[:3],right.getpixel((0,y))[:3])))
        # The original TiVo body stays at its authored location, with its
        # separate antenna/empty backdrop preserved rather than a logo box.
        self.assertGreater(min(results[0].getpixel((180,140))[:3]),130)
        self.assertLess(max(results[0].getpixel((160,140))[:3]),60)
        self.assertLess(max(results[0].getpixel((100,100))[:3]),60)
        self.assertLess(max(results[1].getpixel((100,300))[:3]),20)
        with self.assertRaises(ValueError):sd.hd_menu_background_texture(b'',0)

    def test_native_menu_arrows_and_ticks_use_white_without_changing_any_alpha(self):
        names=[name for name,(role,_) in sd.ASSETS.items() if role=='white_menu_glyph']
        self.assertIn('atlas_uicommon/img/Hd/domestic/Arrow_Left_Control.png',names)
        self.assertIn('atlas_uicommon/img/Hd/domestic/Checkmark_icon_sm.png',names)
        self.assertIn('silicon/img/Sd/domestic/SelectIcon_SiList_c.png',names)
        for name in names:
            raw=self.original(name);before=rgba(raw);after=rgba(sd.white_menu_glyph(raw))
            self.assertEqual(after.size,before.size)
            self.assertEqual(after.getchannel('A').tobytes(),before.getchannel('A').tobytes())
            if name.endswith('/CheckMarkWThumbs.png'):
                green=[i for i,(r,g,b,a) in enumerate(before.getdata()) if a and g>r+20 and g>b+20]
                self.assertGreater(len(green),50)
                old=list(before.getdata());new=list(after.getdata())
                for i in green:self.assertEqual(old[i],new[i])
                self.assertIn((255,255,255,255),new)
            else:self.assertEqual({p[:3] for p in after.getdata() if p[3]}, {(255,255,255)})
            self.assertEqual(self.original(name),raw)

    def test_native_signal_osd_has_exact_requested_plum_and_white_text(self):
        name='atlas_video/lib/mwcontrols/OsdMsgHd.brf';raw=self.original(name)
        result=sd.rewrite_modal_colours(raw,sd.MODAL_COLOURS[name])
        rows={q['contract_index']:q for q in parse(result)['records'] if q['contract_index'] is not None}
        self.assertEqual(bytes.fromhex(rows[2]['value']['payload_hex'])[-4:],bytes.fromhex('ff2e232e'))
        self.assertEqual(bytes.fromhex(rows[3]['value']['payload_hex'])[13:17],bytes.fromhex('ffffffff'))
        before={q['contract_index']:q for q in parse(raw)['records'] if q['contract_index'] is not None}
        changed=set()
        for contract,offset in ((2,-4),(3,13)):
            payload=before[contract]['value'];size=len(bytes.fromhex(payload['payload_hex']))
            start=payload['payload_offset']+(offset if offset>=0 else size+offset)
            changed.update(range(start,start+4))
        self.assertEqual(len(raw),len(result))
        self.assertTrue(all(a==b for i,(a,b) in enumerate(zip(raw,result)) if i not in changed))
        native_watch=parse(self.original('atlas_video/ui/WatchLiveHd/TvWatchLiveHd.brf'))['records']
        self.assertIn('Trying again. (V53)',next(q['value'] for q in native_watch if q['contract_index']==68))
        for name,size in sd.SIGNAL_OSD_TEXTURES.items():
            raw=self.original(name);before=rgba(raw);after=rgba(sd.signal_osd_texture(raw,size))
            self.assertEqual(after.size,before.size)
            self.assertEqual(after.getchannel('A').tobytes(),before.getchannel('A').tobytes())
            self.assertEqual({p[:3] for p in after.getdata() if p[3]}, {(46,35,46)})

    def test_discovery_native_cards_and_label_styles_match_neutral_reference(self):
        for locale in LOCALES:
            for name,keys in (
                ('com.tivo.applib.sharedassets.ResColor.val',('ENCORE_COLOR_DISCOVERY_TEXT','ENCORE_COLOR_DISCOVERY_REASON_TEXT')),
                ('com.tivo.applib.util.ResTextFormat.val',('EncoreFontDiscoveryBar_Color','EncoreFontDiscoveryBarReason_Color'))):
                path=self.firmware/hd.LOCALE_ROOT/locale/name;raw=path.read_bytes()
                before=load(raw);after=load(hd.rewrite_locale(raw))
                for key in keys:self.assertEqual(int(after[key].value.split()[0],16)&0xffffff,0xd7d4d7)
                for key,entry in before.items():
                    if key.startswith('EncoreFontDiscoveryBar') and not key.endswith(('Color','FocusedColor')):
                        self.assertEqual(after[key].value,entry.value)
            name='argon_image_discovery_bar_container_middle_180x158_any.png'
            raw=(self.firmware/hd.ASSET_ROOT/hd.ENCORE_ROOT/name).read_bytes()
            before=rgba(raw);after=rgba(hd.transform_image(raw,'discovery_card'))
            self.assertEqual(after.size,before.size)
            self.assertEqual(after.getpixel((80,80)),(15,10,14,255))
            self.assertEqual(after.getchannel('A').tobytes(),before.getchannel('A').tobytes())
        config=configparser.ConfigParser();config['appearance']={'theme':'blue'}
        with tempfile.TemporaryDirectory(prefix='wine-reference-blue-') as folder:
            target=Path(folder)/'blue';self.assertEqual(hd.prepare(target,self.firmware,config=config),[])
            self.assertFalse(target.exists())


if __name__=='__main__':unittest.main()
