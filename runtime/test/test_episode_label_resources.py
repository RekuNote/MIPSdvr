"""Original OnePass date-row label uses its free column without changing text."""
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import ImageFont

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'tools'))
from central_menu_resources import LOCALES,load,dump
from episode_display import prepare_resources,ONEPASS_DATE_SEASON_KEY
from mips_elf import MipsElf


def rectangle(value):return tuple(int(part.strip()) for part in value.split(';'))


class EpisodeLabelResources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))

    def test_only_original_date_row_season_bounds_change_in_both_locales_and_themes(self):
        for theme in ('blue','wine_red'):
            with self.subTest(theme=theme),patch.dict(os.environ,OPENTE3_UI_THEME=theme),tempfile.TemporaryDirectory(prefix='episode-labels-') as folder:
                session=Path(folder)/'session'
                bindings=prepare_resources(session,self.firmware)
                self.assertEqual(len(bindings),2)
                for target,guest in bindings:
                    source=self.firmware/guest.lstrip('/');original=source.read_bytes()
                    before=load(original);after=load(target.read_bytes())
                    self.assertEqual(before[ONEPASS_DATE_SEASON_KEY].value,'660; 6; 10; 40')
                    self.assertEqual(after[ONEPASS_DATE_SEASON_KEY].value,'560; 6; 108; 40')
                    self.assertEqual(set(before),set(after))
                    self.assertEqual({key for key in before if (before[key].kind,before[key].value)!=(after[key].kind,after[key].value)}, {ONEPASS_DATE_SEASON_KEY})
                    self.assertEqual(source.read_bytes(),original)

    def test_native_font_fits_real_episode_numbers_without_title_or_date_collisions(self):
        font_path=self.firmware/'tvres/common/font/HelveticaNeueLTCom-Th.ttf'
        for locale in LOCALES:
            root=self.firmware/'tvlib/locale'/locale
            buttons=load((root/'com.tivo.applib.widgets.ResButtons.val').read_bytes())
            styles=load((root/'com.tivo.applib.util.ResTextFormat.val').read_bytes())
            self.assertEqual(styles['EncoreFontPreviewBody_Size'].value,'24')
            self.assertEqual(styles['EncoreFontPreviewBody_Bold'].value,'false')
            font=ImageFont.truetype(str(font_path),24)
            with tempfile.TemporaryDirectory(prefix='episode-font-') as folder:
                target=next(path for path,guest in prepare_resources(Path(folder),self.firmware) if '/'+locale+'/' in guest)
                after=load(target.read_bytes());x,y,width,height=rectangle(after[ONEPASS_DATE_SEASON_KEY].value)
            title=rectangle(buttons['MYSHOWS_ONEPASS_DATE_BIG_LEFT_TEXT_BOUNDS'].value)
            day=rectangle(buttons['MYSHOWS_ONEPASS_DATE_DAY_BOUNDS'].value)
            date=rectangle(buttons['MYSHOWS_ONEPASS_DATE_DATE_BOUNDS'].value)
            self.assertGreaterEqual(x,title[0]+title[2]+5)
            self.assertLessEqual(x+width,day[0]-4)
            self.assertLess(x+width,date[0])
            for label in ('E1','E99','E1000','S1 E1','S24 E100','S99 E999'):
                measured=font.getlength(label)
                self.assertGreater(measured,10)
                self.assertLessEqual(measured,width,label)
            self.assertEqual((y,height),(6,40))

    def test_original_native_factory_passes_the_season_rect_to_unchanged_text_component(self):
        elf=MipsElf((self.firmware/'tvbin/haxeapps/tivo_tcdui/tcdui').read_bytes())
        # Factory's own large-GOT gp and the season Rectangle global. These
        # prove the parameter is season/episode, rather than title/day/date.
        hi,lo=struct.unpack('>II',elf.at(0x28d0550,8))
        self.assertEqual((hi,lo),(0x3c1c0224,0x279c2da8))
        gp=0x28d0550+0x2240000+0x2da8
        self.assertEqual(struct.unpack('>I',elf.at(gp-0x7734,4))[0],0x4d65184)
        pins={0x28d062c:0x8f8a88cc,0x28d065c:0x8d4a0000,0x28d06c4:0xafaa0048,
              0x28d067c:0x27a20048,0x28d0680:0xafa20018,
              0x28656bc:0x8fa200f8,0x28656cc:0x8c510000,
              0x2865710:0xafb10054,0x2865730:0xae8200ac,
              0x28659ac:0x8cb000ac,0x28659d4:0x8c5901f4,
              0x28659e8:0x8c590204}
        for address,word in pins.items():self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],word,hex(address))
        # The original key remains an authored locale value, not a patched
        # instruction or replacement font. Keep its original string table.
        self.assertEqual(elf.at(0x3825618,35),b'MYSHOWS_ONEPASS_DATE_SEASON_BOUNDS\0')

    def test_overlay_composition_is_preserved_and_unknown_firmware_fails_closed(self):
        with tempfile.TemporaryDirectory(prefix='episode-overlay-') as folder:
            base=Path(folder);relative=Path('tvlib/locale')/LOCALES[0]/'com.tivo.applib.widgets.ResButtons.val'
            original=(self.firmware/relative).read_bytes();mapping=load(original)
            mapping['MYSHOWS_BIG_LEFT_TEXT_BOUNDS'].value='45; 0; 562; 40'
            overlay=base/'composed.val';overlay.write_bytes(dump(mapping));guest='/'+relative.as_posix()
            bindings=prepare_resources(base/'session',self.firmware,[(overlay,guest)])
            after=load(next(path for path,bound in bindings if bound==guest).read_bytes())
            self.assertEqual(after['MYSHOWS_BIG_LEFT_TEXT_BOUNDS'].value,'45; 0; 562; 40')
            mapping[ONEPASS_DATE_SEASON_KEY].value='660; 6; 11; 40';overlay.write_bytes(dump(mapping))
            with self.assertRaises(ValueError):prepare_resources(base/'unknown',self.firmware,[(overlay,guest)])
            self.assertEqual((self.firmware/relative).read_bytes(),original)
        with tempfile.TemporaryDirectory(prefix='episode-no-firmware-') as folder:
            self.assertEqual(prepare_resources(Path(folder)/'session',Path(folder)/'absent'),[])
            self.assertFalse((Path(folder)/'session').exists())


if __name__=='__main__':unittest.main()
