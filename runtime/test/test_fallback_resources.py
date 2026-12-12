"""Wine fallback previews use original filmstrip pixels; Blue has no overlay."""
import configparser
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'tools'))
from central_menu_resources import Value,dump,load
import appearance_resources as appearance


def rgba(raw):return Image.open(io.BytesIO(raw)).convert('RGBA')


class FallbackResources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))

    def test_all_twenty_original_generic_previews_keep_alpha_and_detail(self):
        self.assertEqual(len(appearance.FALLBACK_TEXTURES),20)
        mapping=load((self.firmware/appearance.LOCALE_ROOT/'en_us_720p_domestic/com.tivo.applib.ResAppLibImages.val').read_bytes())
        referenced={Path(entry.value.split('@',1)[0]).name for key,entry in mapping.items()
                    if appearance.asset_role(key,entry.value)=='fallback'}
        self.assertEqual(referenced,set(appearance.FALLBACK_TEXTURES))
        for name,size in appearance.FALLBACK_TEXTURES.items():
            with self.subTest(name=name):
                raw=(self.firmware/appearance.ASSET_ROOT/appearance.IMAGE_ROOT/name).read_bytes()
                before=rgba(raw);after=rgba(appearance.fallback_texture(raw,name))
                self.assertEqual(after.size,size)
                self.assertEqual(after.getchannel('A').tobytes(),before.getchannel('A').tobytes())
                changed=0
                for old,new in zip(before.getdata(),after.getdata()):
                    r,g,b,a=old
                    if a and b>r+4 and b>=g:
                        changed+=1
                        self.assertGreater(new[0],new[1]);self.assertGreater(new[0],new[2])
                        self.assertEqual(new[0],max(old[:3]))
                        self.assertEqual(min(new[:3]),min(old[:3]))
                    else:self.assertEqual(old,new)
                if name=='tivo_hd_image_default_folder_100x150_any.png':
                    # This original fallback is already neutral, not blue.
                    self.assertEqual(changed,0)
                    self.assertEqual(after.tobytes(),before.tobytes())
                else:self.assertGreater(changed,100)
                self.assertGreater(len(set(after.getdata())),15)

    def test_only_exact_native_colour_fallbacks_are_candidates(self):
        for name in appearance.FALLBACK_TEXTURES:
            self.assertEqual(appearance.asset_role('ENCORE_GENERIC_IMAGE',appearance.IMAGE_ROOT+name+'@1,1'),'fallback')
            grey=name.replace('_any.png','_gry_any.png')
            self.assertIsNone(appearance.asset_role('ENCORE_GENERIC_IMAGE',appearance.IMAGE_ROOT+grey+'@1,1'))
        for name in ('provider.png','poster.png','regular_show.png','tivo_logo.png'):
            self.assertIsNone(appearance.asset_role('POSTER_ART',appearance.IMAGE_ROOT+name+'@267,200'))
        with self.assertRaises(ValueError):
            image=Image.new('RGBA',(1,1),(0,50,100,255));out=io.BytesIO();image.save(out,format='PNG')
            appearance.fallback_texture(out.getvalue(),'tivo_hd_image_default_tv_267x200_any.png')

    def test_wine_binds_native_fallback_without_changing_resources_or_locale_title(self):
        name='tivo_hd_image_default_tv_200x150_any.png'
        raw=(self.firmware/appearance.ASSET_ROOT/appearance.IMAGE_ROOT/name).read_bytes()
        relative=appearance.ASSET_ROOT/appearance.IMAGE_ROOT/name
        locale=Path('tvlib/locale/en_us_720p_domestic/com.tivo.applib.ResAppLibImages.val')
        values=dump({'ENCORE_GENERIC_TV_200x150_IMAGE':Value(4,appearance.IMAGE_ROOT+name+'@200,150'),
                     'NATIVE_TITLE':Value(1,'Regular Show')})
        config=configparser.ConfigParser();config['appearance']={'theme':'wine_red'}
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);firmware=base/'firmware';session=base/'session';session.mkdir()
            (firmware/relative).parent.mkdir(parents=True);(firmware/relative).write_bytes(raw)
            (firmware/locale).parent.mkdir(parents=True);(firmware/locale).write_bytes(values)
            with patch('appearance_sd.prepare',return_value=[]),patch('appearance_icons.prepare',return_value=[]),patch('appearance_branding.prepare',return_value=[]):
                binds=appearance.prepare(session,firmware,config=config)
            self.assertEqual(len(binds),1)
            self.assertEqual(binds[0][1],'/'+relative.as_posix())
            self.assertEqual(binds[0][0].read_bytes(),appearance.fallback_texture(raw,name))
            self.assertEqual((firmware/relative).read_bytes(),raw)
            self.assertEqual((firmware/locale).read_bytes(),values)
            self.assertEqual(load((firmware/locale).read_bytes())['NATIVE_TITLE'].value,'Regular Show')
            config['appearance']['theme']='blue'
            blue_session=base/'blue-session'
            self.assertEqual(appearance.prepare(blue_session,firmware,config=config),[])
            self.assertFalse(blue_session.exists())


if __name__=='__main__':unittest.main()
