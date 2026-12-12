"""Only the original Home envelope becomes neutral white in Wine."""
import configparser,io,sys,tempfile,unittest
from pathlib import Path
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from appearance_icons import IMAGE_ROOT,RESOURCE,icon_role,transform_icon,prepare
from central_menu_resources import Value,dump

NAME='minos_hd_icon_mail_messages_sm_any.png'


class WineMailIcon(unittest.TestCase):
    def test_exact_original_resource_name_and_canvas_are_required(self):
        self.assertEqual(icon_role('ENCORE_MESSAGES_MAIL_ICON_SMALL',IMAGE_ROOT+NAME+'@40,40'),'mail')
        self.assertIsNone(icon_role('ENVELOPE_ICON',IMAGE_ROOT+'other_mail.png@40,40'))
        self.assertIsNone(icon_role('ENVELOPE_ICON',IMAGE_ROOT+NAME+'@80,80'))

    def test_original_blue_glyph_becomes_neutral_white_with_exact_alpha_and_nonblue_pixels(self):
        image=Image.new('RGBA',(40,40),(0,166,227,123))
        image.putpixel((0,0),(255,255,255,0));image.putpixel((1,1),(42,42,42,255))
        output=io.BytesIO();image.save(output,format='PNG')
        result=Image.open(io.BytesIO(transform_icon(output.getvalue(),'mail'))).convert('RGBA')
        self.assertEqual(result.size,image.size)
        self.assertEqual(result.getchannel('A').tobytes(),image.getchannel('A').tobytes())
        self.assertEqual(result.getpixel((20,20)),(235,235,235,123))
        self.assertEqual(result.getpixel((0,0)),image.getpixel((0,0)))
        self.assertEqual(result.getpixel((1,1)),image.getpixel((1,1)))

    def test_only_wine_binds_envelope_and_original_blue_file_is_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);firmware=base/'firmware';session=base/'session'
            locale=firmware/'tvlib/locale/en_us_720p_domestic'/RESOURCE
            locale.parent.mkdir(parents=True)
            locale.write_bytes(dump({'ENCORE_MESSAGES_MAIL_ICON_SMALL':Value(1,IMAGE_ROOT+NAME+'@40,40')}))
            asset=Path('tvlib/assets')/IMAGE_ROOT/NAME
            source=firmware/asset;source.parent.mkdir(parents=True)
            Image.new('RGBA',(40,40),(0,166,227,200)).save(source);original=source.read_bytes()
            config=configparser.ConfigParser();config['appearance']={'theme':'blue','layout':'home_live'}
            self.assertEqual(prepare(session,firmware,config=config),[])
            self.assertFalse(session.exists())
            config['appearance']['theme']='wine_red'
            binds=prepare(session,firmware,config=config)
            self.assertEqual(len(binds),1);self.assertEqual(binds[0][1],'/'+asset.as_posix())
            self.assertEqual(source.read_bytes(),original)
            with Image.open(binds[0][0]) as result:self.assertEqual(result.getpixel((20,20)),(235,235,235,200))


if __name__=='__main__':unittest.main(verbosity=2)
