"""Original VOD action banner follows Wine without changing page geometry."""
import configparser
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import appearance_resources as theme
from central_menu_resources import LOCALES,load
from PIL import Image


class VodBannerTheme(unittest.TestCase):
    def test_original_provider_banner_is_wine_only_with_native_alpha_and_bounds(self):
        original_root=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',
            Path(__file__).resolve().parents[1]/'research/extracted/root'))
        references=(('com.tivo.encore.layers.ResLayers.val','VOD_BANNER_IMAGE'),
                    ('com.tivo.applib.ResAppLibImages.val','ENCORE_VOD_BANNER_IMAGE'))
        relative_image=Path('tvlib/assets')/theme.VOD_BANNER_IMAGE
        raw=(original_root/relative_image).read_bytes()
        with Image.open(io.BytesIO(raw)) as image:
            self.assertEqual(image.size,(1280,150));original=image.convert('RGBA')
        self.assertGreater(original.getpixel((640,75))[2],original.getpixel((640,75))[0])
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);firmware=base/'firmware';session=base/'session';session.mkdir()
            image=firmware/relative_image;image.parent.mkdir(parents=True);image.write_bytes(raw)
            sources={image:raw}
            for locale in LOCALES:
                for name,key in references:
                    relative=Path('tvlib/locale')/locale/name
                    before=(original_root/relative).read_bytes();values=load(before)
                    self.assertEqual((values[key].kind,values[key].value),(4,theme.VOD_BANNER_IMAGE+'@1280,150'))
                    self.assertEqual(theme.asset_role(key,values[key].value),'background')
                    target=firmware/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(before)
                    sources[target]=before
            config=configparser.ConfigParser();config['appearance']={'theme':'blue'}
            self.assertEqual(theme.prepare(session,firmware,config=config),[])
            config['appearance']['theme']='wine_red'
            with patch('appearance_sd.prepare',return_value=[]),patch('appearance_icons.prepare',return_value=[]),patch('appearance_branding.prepare',return_value=[]):
                binds={guest:target for target,guest in theme.prepare(session,firmware,config=config)}
            prepared=Image.open(binds['/'+relative_image.as_posix()]).convert('RGBA')
            self.assertEqual(prepared.size,original.size)
            self.assertEqual(prepared.getchannel('A').tobytes(),original.getchannel('A').tobytes())
            self.assertGreater(prepared.getpixel((640,75))[0],prepared.getpixel((640,75))[2])
            for locale in LOCALES:
                for name,key in references:
                    guest='/tvlib/locale/'+locale+'/'+name
                    before=load((firmware/guest.lstrip('/')).read_bytes())
                    after=load(binds[guest].read_bytes()) if guest in binds else before
                    self.assertEqual((after[key].kind,after[key].value),(before[key].kind,before[key].value))
                    if name.endswith('ResLayers.val'):
                        for field in ('VOD_BANNER_IMAGE_X','VOD_BANNER_IMAGE_Y'):
                            self.assertEqual((after[field].kind,after[field].value),(before[field].kind,before[field].value))
                        self.assertEqual((before['VOD_BANNER_IMAGE_X'].value,before['VOD_BANNER_IMAGE_Y'].value),('0','20'))
            for path,before in sources.items():self.assertEqual(path.read_bytes(),before)
        self.assertIsNone(theme.asset_role('PROGRAMME_ARTWORK',theme.VOD_BANNER_IMAGE+'@1280,150'))
        self.assertIsNone(theme.asset_role('VOD_BANNER_IMAGE',theme.VOD_BANNER_IMAGE+'@1280,151'))
        self.assertIsNone(theme.asset_role('VOD_BANNER_IMAGE',theme.IMAGE_ROOT+'different.png@1280,150'))


if __name__=='__main__':unittest.main()
