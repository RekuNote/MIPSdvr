"""Wine inactive-row clearance uses the exact original narrow-left list."""
import configparser
import io
import os
import struct
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from appearance_resources import prepare,rewrite_locale
import appearance_resources as resources
from central_menu_resources import Value,dump,load
from mips_elf import MipsElf
from PIL import Image

RESOURCE='com.tivo.applib.templates.ResLayouts.val'
KEY='NARROW_LEFT_LEFTPANE_LIST_AREA'
ORIGINAL='125; 55; 225; 431'
WINE='125; 55; 212; 431'


class WineNarrowLeft(unittest.TestCase):
    def firmware(self):
        return Path(os.environ.get('OPENTE3_TEST_FIRMWARE',Path(__file__).resolve().parents[1]/'research/extracted/root'))

    def test_only_original_narrow_left_width_changes_fonts_and_labels_remain_exact(self):
        values={KEY:Value(8,ORIGINAL),
                'NARROW_LEFT_3_LEFTPANE_LIST_AREA':Value(8,'125; 55; 216; 436'),
                'WIDE_LEFT_LEFTPANE_LIST_AREA':Value(8,'117; 55; 805; 431'),
                'TITLE_WIDGET_AREA_DEFAULT':Value(8,'19; 171; 1186; 150'),
                'FONT':Value(9,'HelveticaNeueLTPro-Lt-45-1.11.ttf'),
                'LABEL':Value(9,'Partially Watched')}
        result=load(rewrite_locale(dump(values),RESOURCE))
        self.assertEqual(result[KEY].kind,8)
        self.assertEqual(result[KEY].value,WINE)
        before=[int(value) for value in ORIGINAL.split(';')]
        after=[int(value) for value in result[KEY].value.split(';')]
        self.assertEqual(after,[before[0],before[1],before[2]-13,before[3]])
        self.assertEqual(rewrite_locale(dump(result),RESOURCE),dump(result))
        for key,value in values.items():
            if key!=KEY:self.assertEqual((result[key].kind,result[key].value),(value.kind,value.value))

    def test_all_layout_variants_keep_their_own_bounds(self):
        original=dump({KEY:Value(8,ORIGINAL)})
        for name in (None,'com.tivo.encore.myshows.ResMyShows.val','other.val'):
            with self.subTest(name=name):self.assertEqual(rewrite_locale(original,name),original)
        for kind,value in ((8,'125; 55; 217; 431'),(8,'125; 55; 216; 431'),(9,ORIGINAL)):
            raw=dump({KEY:Value(kind,value)})
            with self.subTest(kind=kind,value=value):self.assertEqual(rewrite_locale(raw,RESOURCE),raw)

    def test_prepare_is_wine_only_and_preserves_original_locale_files(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);firmware=base/'firmware';session=base/'session'
            originals={}
            for locale in ('en_us_720p_domestic','en_ca_720p_domestic'):
                relative=Path('tvlib/locale')/locale/RESOURCE
                source=firmware/relative;source.parent.mkdir(parents=True)
                originals[source]=dump({KEY:Value(8,ORIGINAL),
                    'NARROW_LEFT_3_LEFTPANE_LIST_AREA':Value(8,'125; 55; 216; 436'),
                    'OVERLAY_MIDDLE_COLOR':Value(1,'0xBB000D1A')})
                source.write_bytes(originals[source])
            config=configparser.ConfigParser();config['appearance']={'theme':'blue'}
            self.assertEqual(prepare(session,firmware,config=config),[])
            self.assertFalse(session.exists())
            session.mkdir();config['appearance']['theme']='wine_red'
            with patch('appearance_sd.prepare',return_value=[]),patch('appearance_icons.prepare',return_value=[]),patch('appearance_branding.prepare',return_value=[]):
                binds=prepare(session,firmware,config=config)
            self.assertEqual(len(binds),2)
            for target,guest in binds:
                values=load(target.read_bytes())
                self.assertEqual(values[KEY].value,WINE)
                self.assertEqual(values['NARROW_LEFT_3_LEFTPANE_LIST_AREA'].value,'125; 55; 216; 436')
                self.assertEqual(values['OVERLAY_MIDDLE_COLOR'].value,'0xff000000')
                source=firmware/guest.lstrip('/')
                self.assertEqual(source.read_bytes(),originals[source])

    def test_original_factory_right_anchor_and_original_ghost_resources(self):
        firmware=self.firmware();elf=MipsElf((firmware/'tvbin/haxeapps/tivo_tcdui/tcdui').read_bytes())
        # Original BarHighlighter.doLayout: measure right image +0x94, then
        # x=widgetWidth-(rightImageWidth-bleedRight), position that image and
        # subtract the same width from the tiled middle. No layout patch.
        words={0x304c0ec:0x8ee40094,0x304c0f4:0x8c590124,0x304c104:0x00408821,
               0x304c11c:0x8fa40098,0x304c120:0x02221023,0x304c124:0x00822023,
               0x304c12c:0x8ee50094,0x304c13c:0x8c790158,0x304c14c:0x02a2f023}
        for address,word in words.items():self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],word,hex(address))
        mapping=load((firmware/'tvlib/locale/en_us_720p_domestic/com.tivo.applib.widgets.ResHighlighters.val').read_bytes())
        for prefix in ('BAR_HIGHLIGHTER_GHOST_','BAR_HIGHLIGHTER_SKINNY_GHOST_'):
            for side,dimensions in (('LEFT_CAP',(20,50)),('MIDDLE_CAP',(1000,50)),('RIGHT_CAP',(20,50))):
                value=mapping[prefix+side].value;name=value.split('@',1)[0]
                self.assertIn(Path(name).name,resources.MENU_GHOST_TEXTURES)
                with Image.open(firmware/'tvlib/assets'/name) as image:self.assertEqual(image.size,dimensions)

    def test_real_resource_composition_removes_measured_overlap_and_is_translucent(self):
        firmware=self.firmware()
        mapping=load((firmware/'tvlib/locale/en_us_720p_domestic/com.tivo.applib.widgets.ResHighlighters.val').read_bytes())
        for prefix in ('BAR_HIGHLIGHTER_GHOST_','BAR_HIGHLIGHTER_SKINNY_GHOST_'):
            old=[];new=[]
            for side in ('LEFT_CAP','MIDDLE_CAP','RIGHT_CAP'):
                name=mapping[prefix+side].value.split('@',1)[0];raw=(firmware/'tvlib/assets'/name).read_bytes()
                cap=resources.highlighter_cap_side(name)
                old.append(Image.open(io.BytesIO(resources.transform_image(raw,'ghost',cap))).convert('RGBA'))
                new.append(Image.open(io.BytesIO(resources.inactive_menu_texture(raw,name))).convert('RGBA'))
            layouts=load((firmware/'tvlib/locale/en_us_720p_domestic'/RESOURCE).read_bytes())
            wine=load(rewrite_locale(dump(layouts),RESOURCE))
            def edge(values):
                panel=[int(item) for item in values['NARROW_LEFT_LEFTPANE_PANEL_AREA'].value.split(';')]
                row=[int(item) for item in values[KEY].value.split(';')]
                return panel[0]+row[0]+row[2]
            self.assertEqual(edge(layouts),304);self.assertEqual(edge(wine),291)
            def compose(pieces,values):
                # Original doLayout can use bleedRight==rightImageWidth:
                # cap starts at the row's right edge. Changing the row width
                # therefore moves both native bleed branches consistently.
                left,middle,right=pieces;join=edge(values)
                canvas=Image.new('RGBA',(join+right.width,50))
                canvas.paste(left,(0,0))
                canvas.paste(middle.resize((join-left.width,50)),(left.width,0));canvas.paste(right,(join,0))
                return canvas
            before,after=compose(old,layouts),compose(new,wine)
            self.assertEqual(before.getchannel('A').getbbox()[2],316)
            self.assertEqual(after.getchannel('A').getbbox()[2],303)
            self.assertLessEqual(abs(after.getchannel('A').getbbox()[2]*1.5-454),.5)
            self.assertEqual(new[2].size,(20,50))
            for piece in new:self.assertEqual(piece.getchannel('A').getextrema()[1],128)
            for y in (0,1,10,25,48,49):
                self.assertEqual(new[0].getpixel((19,y)),new[1].getpixel((0,y)))
                self.assertEqual(new[1].getpixel((999,y)),new[2].getpixel((0,y)))
            self.assertEqual(new[2].getchannel('A').crop((12,0,20,50)).getextrema(),(0,0))
            # Actual source cap painting keeps its RGB/rounded alpha shape;
            # only its opacity differs; the original canvas size is retained.
            self.assertEqual(new[2].crop((0,0,20,50)).convert('RGB').tobytes(),old[2].convert('RGB').tobytes())
            base=(40,19,28,255);background=Image.new('RGBA',after.size,base)
            flattened=Image.alpha_composite(background,after)
            sample=after.getpixel((100,25));pixel=flattened.getpixel((100,25))
            self.assertTrue(0<sample[3]<255)
            for out,under,over in zip(pixel[:3],base[:3],sample[:3]):
                self.assertLessEqual(abs(out-round(under+(over-under)*128/255)),1)
        # These are the longest original My Shows category labels at the
        # original menu font/size. Their complete text fits the new bound.
        from PIL import ImageFont
        formats=load((firmware/'tvlib/locale/en_us_720p_domestic/com.tivo.applib.util.ResTextFormat.val').read_bytes())
        self.assertEqual(formats['DEFAULT_FONT'].value,'NewHelveticaNeue')
        self.assertEqual(formats['EncoreFontMenuItems_Size'].value,'28')
        font=ImageFont.truetype(str(firmware/'tvlib/font/haxe/HelveticaNeueLTPro-Lt-45-1.11.ttf'),28)
        labels=load((firmware/'tvlib/locale/en_us_720p_domestic/com.tivo.encore.myshows.ResMyShows.val').read_bytes())
        for key in ('MYSHOWS_FILTER_PARTIALLY_VIEWED','MYSHOWS_FILTER_VIDEO_PROVIDERS'):
            self.assertLessEqual(font.getlength(labels[key].value),212)

    def test_prepare_scopes_dimensions_and_alpha_to_hd_inactive_menu_assets_only(self):
        firmware=self.firmware();resource='com.tivo.applib.widgets.ResHighlighters.val'
        original=(firmware/'tvlib/locale/en_us_720p_domestic'/resource).read_bytes();mapping=load(original)
        rewritten=load(rewrite_locale(original,resource))
        changed={key for key in mapping if rewritten[key].value!=mapping[key].value}
        self.assertEqual(changed,set())
        self.assertEqual(rewrite_locale(rewrite_locale(original,resource),resource),rewrite_locale(original,resource))
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'firmware';session=root/'session';session.mkdir()
            for name in (resource,'com.tivo.applib.ResAppLibImages.val'):
                relative=Path('tvlib/locale/en_us_720p_domestic')/name;target=source/relative;target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes((firmware/relative).read_bytes())
            originals={}
            for value in mapping.values():
                name=str(value.value).split('@',1)[0]
                if Path(name).name not in resources.MENU_GHOST_TEXTURES:continue
                relative=Path('tvlib/assets')/name;target=source/relative;target.parent.mkdir(parents=True,exist_ok=True)
                raw=(firmware/relative).read_bytes();target.write_bytes(raw);originals[target]=raw
            config=configparser.ConfigParser();config['appearance']={'theme':'blue'}
            self.assertEqual(prepare(session,source,config=config),[])
            config['appearance']['theme']='wine_red'
            with patch('appearance_sd.prepare',return_value=[]),patch('appearance_icons.prepare',return_value=[]),patch('appearance_branding.prepare',return_value=[]):
                binds=dict((guest,path) for path,guest in prepare(session,source,config=config))
            for path,raw in originals.items():
                self.assertEqual(path.read_bytes(),raw)
                relative=path.relative_to(source);prepared=Image.open(binds['/'+relative.as_posix()])
                self.assertEqual(prepared.getchannel('A').getextrema()[1],128)
                self.assertEqual(prepared.size,Image.open(io.BytesIO(raw)).size)

    def test_real_preload_array_and_later_aliases_share_identical_right_cap_geometry(self):
        firmware=self.firmware();prefix='com/tivo/applib/ResAppLibImages/applib/images/'
        cap=prefix+'minos_hd_image_highlighter_ghost_part_right_any.png'
        # Startup and later aliases must retain identical native dimensions,
        # including when an older already-bound session is updated in place.
        for locale in ('en_us_720p_domestic','en_ca_720p_domestic'):
            root=firmware/'tvlib/locale'/locale
            original=load((root/'com.tivo.encore.ResEncore.val').read_bytes())
            preload=original['PRELOAD_IMAGE_ARRAY'];self.assertEqual(preload.kind,5)
            self.assertIn(cap+'@20,50',preload.value.split(';'))
            rewritten=load(rewrite_locale(dump(original),'com.tivo.encore.ResEncore.val'))
            before=preload.value.split(';');after=rewritten['PRELOAD_IMAGE_ARRAY'].value.split(';')
            self.assertEqual(len(before),len(after));self.assertIn(cap+'@20,50',after)
            changed=[(old,new) for old,new in zip(before,after) if old!=new]
            self.assertEqual(changed,[])
            stale_values={'PRELOAD_IMAGE_ARRAY':Value(5,preload.value.replace(cap+'@20,50',cap+'@33,50'))}
            restored=load(rewrite_locale(dump(stale_values),'com.tivo.encore.ResEncore.val'))
            self.assertEqual(restored['PRELOAD_IMAGE_ARRAY'].value,preload.value)
            for name in ('com.tivo.applib.ResAppLibImages.val','com.tivo.applib.widgets.ResHighlighters.val'):
                aliases=load(rewrite_locale((root/name).read_bytes(),name))
                matching=[entry.value for entry in aliases.values() if str(entry.value).startswith(cap+'@')]
                self.assertTrue(matching);self.assertEqual(set(matching),{cap+'@20,50'})


if __name__=='__main__':unittest.main(verbosity=2)
