"""Wine Discovery drawers use the original US/CA sprites and clip masks."""
import configparser
import hashlib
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
import appearance_resources as theme
from central_menu_resources import LOCALES,load


class DiscoveryPreviewResources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))

    def locale(self,locale,name):
        return self.firmware/theme.LOCALE_ROOT/locale/name

    def test_both_original_locale_aliases_resolve_the_same_three_drawer_sprites(self):
        keys=('DISCOVERY_BAR_PREVIEW_PANE_LEFT_IMAGE','DISCOVERY_BAR_PREVIEW_PANE_MID_IMAGE',
              'DISCOVERY_BAR_PREVIEW_PANE_RIGHT_IMAGE')
        for locale in LOCALES:
            layers=load(self.locale(locale,'com.tivo.encore.layers.ResLayers.val').read_bytes())
            images=load(self.locale(locale,'com.tivo.encore.ResEncoreImages.val').read_bytes())
            rewritten=load(theme.rewrite_locale(self.locale(locale,'com.tivo.encore.layers.ResLayers.val').read_bytes()))
            for key,(name,size) in zip(keys,theme.DISCOVERY_PREVIEW_TEXTURES.items()):
                expected=theme.ENCORE_ROOT+name+'@'+','.join(map(str,size))
                self.assertEqual(layers[key].value,expected)
                self.assertEqual(images[key].value,expected)
                self.assertEqual(rewritten[key].value,expected)
                self.assertEqual(theme.asset_role(key,expected),'discovery_preview')
                self.assertIsNone(theme.asset_role('POSTER_ART',expected))
            self.assertEqual(layers['DISCOVERY_BAR_PREVIEW_BACKGROUND_TONGUE'].value,'0xFF000D1A')
            self.assertEqual(rewritten['DISCOVERY_BAR_PREVIEW_BACKGROUND_TONGUE'].value,'0xff170a10')
            # Body, artwork/text coordinates and native animation stay authored.
            for key,entry in layers.items():
                if 'DISCOVERY_BAR_PREVIEW' in key and key!='DISCOVERY_BAR_PREVIEW_BACKGROUND_TONGUE':
                    self.assertEqual(rewritten[key].value,entry.value,key)

    def test_original_drawer_sprites_are_flat_wine_with_byte_exact_native_alpha(self):
        for name,size in theme.DISCOVERY_PREVIEW_TEXTURES.items():
            path=self.firmware/theme.ASSET_ROOT/theme.ENCORE_ROOT/name
            original=path.read_bytes()
            image=Image.open(io.BytesIO(original)).convert('RGBA')
            result=Image.open(io.BytesIO(theme.transform_image(original,'discovery_preview'))).convert('RGBA')
            self.assertEqual(image.size,size)
            self.assertEqual(result.size,size)
            self.assertEqual(result.getchannel('A').tobytes(),image.getchannel('A').tobytes())
            self.assertTrue(any(a and max(r,g,b)>100 for r,g,b,a in image.getdata()))
            self.assertEqual({pixel[:3] for pixel in result.getdata() if pixel[3]}, {theme.PANEL})
            self.assertEqual(path.read_bytes(),original)
        with self.assertRaises(ValueError):
            data=io.BytesIO();Image.new('RGBA',(508,40)).save(data,format='PNG')
            theme.transform_image(data.getvalue(),'discovery_preview')

    def test_wine_binds_native_drawer_assets_while_blue_and_original_files_stay_exact(self):
        originals={}
        for locale in LOCALES:
            for name in ('com.tivo.encore.layers.ResLayers.val','com.tivo.encore.ResEncoreImages.val'):
                path=self.locale(locale,name)
                originals[path.relative_to(self.firmware)]=path.read_bytes()
        for name in theme.DISCOVERY_PREVIEW_TEXTURES:
            relative=theme.ASSET_ROOT/theme.ENCORE_ROOT/name
            originals[relative]=(self.firmware/relative).read_bytes()
        with tempfile.TemporaryDirectory(prefix='discovery-preview-') as folder:
            base=Path(folder);firmware=base/'firmware';session=base/'wine';session.mkdir()
            for relative,data in originals.items():
                path=firmware/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
            # A real original PNG under a programme-art resource remains ineligible.
            self.assertIsNone(theme.asset_role('POSTER_ART',theme.ENCORE_ROOT+next(iter(theme.DISCOVERY_PREVIEW_TEXTURES))+'@508,39'))
            config=configparser.ConfigParser();config['appearance']={'theme':'wine_red'}
            with patch('appearance_sd.prepare',return_value=[]),patch('appearance_icons.prepare',return_value=[]),patch('appearance_branding.prepare',return_value=[]):
                binds=dict((guest,path) for path,guest in theme.prepare(session,firmware,config=config))
            for name in theme.DISCOVERY_PREVIEW_TEXTURES:
                relative=theme.ASSET_ROOT/theme.ENCORE_ROOT/name
                target=binds['/'+relative.as_posix()]
                result=Image.open(target).convert('RGBA')
                self.assertEqual({p[:3] for p in result.getdata() if p[3]}, {theme.PANEL})
            config['appearance']['theme']='blue'
            self.assertEqual(theme.prepare(base/'blue',firmware,config=config),[])
            self.assertFalse((base/'blue').exists())
            for relative,data in originals.items():
                self.assertEqual(hashlib.sha256((firmware/relative).read_bytes()).digest(),hashlib.sha256(data).digest())


if __name__=='__main__':unittest.main()
