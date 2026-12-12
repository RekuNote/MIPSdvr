"""Wine semantic icon overlays retain original rendering and status meaning."""
import configparser,io,sys,tempfile,unittest
from pathlib import Path
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from appearance_icons import IMAGE_ROOT,RESOURCE,ICON_ROLES,icon_role,transform_icon,prepare,WARM_WHITE
from central_menu_resources import Value,dump


def png(colour=(0,166,227,255),size=(40,40)):
    image=Image.new('RGBA',size,colour);output=io.BytesIO();image.save(output,format='PNG');return output.getvalue()


class AppearanceIcons(unittest.TestCase):
    def config(self,theme='wine_red'):
        config=configparser.ConfigParser();config['appearance']={'theme':theme,'layout':'home_live'};return config

    def test_finite_resource_names_exclude_branding_fonts_posters_and_unrelated_icons(self):
        for filename,role in ICON_ROLES.items():
            self.assertEqual(icon_role('ENCORE_RECORDING_ICON',IMAGE_ROOT+filename+'@40,40'),role)
        value=IMAGE_ROOT+'minos_hd_icon_folder_sm_any.png@40,40'
        for key in ('CHANNEL_LOGO','FONT','POSTER_ART','PRIMARY_BRANDING_ICON','ARTWORK'):
            self.assertIsNone(icon_role(key,value))
        for value in ('https://remote.invalid/icon.png@40,40',
                      IMAGE_ROOT+'../minos_hd_icon_folder_sm_any.png@40,40',
                      IMAGE_ROOT+'unrelated_folder.png@40,40',IMAGE_ROOT+'minos_hd_icon_folder_sm_any.png@80,80'):
            self.assertIsNone(icon_role('FOLDER_ICON',value))

    def test_folder_recolours_body_and_keeps_record_keep_warning_and_download_badges(self):
        image=Image.new('RGBA',(40,40),(0,102,153,210))
        status=[(235,0,0,255),(58,166,58,255),(240,167,31,255),(0,0,235,255),(255,255,255,0)]
        for x,pixel in enumerate(status):image.putpixel((x,0),pixel)
        stream=io.BytesIO();image.save(stream,format='PNG')
        result=Image.open(io.BytesIO(transform_icon(stream.getvalue(),'folder'))).convert('RGBA')
        self.assertNotEqual(result.getpixel((10,10))[:3],(0,102,153))
        self.assertEqual(result.getchannel('A').tobytes(),image.getchannel('A').tobytes())
        for x,pixel in enumerate(status):self.assertEqual(result.getpixel((x,0)),pixel)

    def test_series_link_and_recording_glyphs_keep_alpha_and_wishlist_star(self):
        image=Image.new('RGBA',(40,40),(0,166,227,155));image.putpixel((0,0),(242,162,0,255))
        stream=io.BytesIO();image.save(stream,format='PNG')
        result=Image.open(io.BytesIO(transform_icon(stream.getvalue(),'glyph'))).convert('RGBA')
        self.assertEqual(result.getpixel((10,10)),(*WARM_WHITE,155))
        self.assertEqual(result.getpixel((0,0)),(242,162,0,255))
        self.assertEqual(result.getchannel('A').tobytes(),image.getchannel('A').tobytes())

    def test_status_only_and_incompatible_resources_are_never_rewritten(self):
        original=png((235,0,0,255));self.assertIs(transform_icon(original,'folder'),original)
        with self.assertRaises(ValueError):transform_icon(png(size=(80,80)),'folder')
        with self.assertRaises(ValueError):transform_icon(original,'logo')

    def test_wine_hd_badge_has_dark_inset_white_letters_and_original_alpha(self):
        image=Image.new('RGBA',(35,36),(0,102,153,217));image.putpixel((10,10),(255,255,255,255))
        stream=io.BytesIO();image.save(stream,format='PNG')
        result=Image.open(io.BytesIO(transform_icon(stream.getvalue(),'badge')))
        self.assertEqual(result.getpixel((0,0)),(0,0,0,217))
        self.assertEqual(result.getpixel((10,10)),(255,255,255,255))
        self.assertEqual(result.getchannel('A').tobytes(),image.getchannel('A').tobytes())
        hint=Image.open(io.BytesIO(transform_icon(png((0,0,0,102),(27,28)),'hint')))
        self.assertEqual(hint.getpixel((4,4)),(223,223,223,102))
        self.assertEqual(icon_role('ENCORE_HD_ICON_SMALL',IMAGE_ROOT+'minos_hd_icon_hd_sm_en.png@35,36'),'badge')

    def test_blue_never_creates_or_binds_overlay(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder)
            self.assertEqual(prepare(base/'session',base/'absent',config=self.config('blue')),[])
            self.assertFalse((base/'session').exists())

    def test_session_composes_staged_asset_without_mutating_source_or_locale(self):
        filename='minos_hd_icon_folder_sm_any.png';value=IMAGE_ROOT+filename+'@40,40'
        locale=Path('tvlib/locale/en_us_720p_domestic')/RESOURCE
        asset=Path('tvlib/assets')/IMAGE_ROOT/filename
        raw_locale=dump({'ENCORE_RECORDING_ICON_FOLDER':Value(1,value),
                         'LOGO':Value(1,'com/tivo/logo.png@40,40')})
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);firmware=base/'firmware';session=base/'session'
            (firmware/locale).parent.mkdir(parents=True);(firmware/locale).write_bytes(raw_locale)
            (firmware/asset).parent.mkdir(parents=True);original=png();(firmware/asset).write_bytes(original)
            staged=base/'staged.png';staged_raw=png((0,102,153,123));staged.write_bytes(staged_raw)
            binds=prepare(session,firmware,[(staged,'/'+asset.as_posix())],config=self.config())
            self.assertEqual(len(binds),1);self.assertEqual(binds[0][1],'/'+asset.as_posix())
            result=Image.open(binds[0][0]);self.assertEqual(result.size,(40,40))
            self.assertEqual(result.getpixel((10,10))[3],123)
            self.assertEqual((firmware/asset).read_bytes(),original)
            self.assertEqual(staged.read_bytes(),staged_raw)
            self.assertEqual((firmware/locale).read_bytes(),raw_locale)


if __name__=='__main__':unittest.main(verbosity=2)
