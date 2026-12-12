"""Native Wine loading palettes keep every authored animation/bitmap pixel position."""
import configparser,io,sys,tempfile,unittest
from pathlib import Path
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from appearance_icons import LOADING_ASSETS,loading_texture,prepare
import appearance_sd


def raw(image):
    output=io.BytesIO();image.save(output,format='PNG');return output.getvalue()


class WineLoading(unittest.TestCase):
    def config(self,theme):
        value=configparser.ConfigParser();value['appearance']={'theme':theme,'layout':'home_live'};return value

    def test_all_eight_states_in_each_original_loading_family_are_finite(self):
        self.assertEqual(len(LOADING_ASSETS),24)
        self.assertEqual(sum(size==(80,80) for size in LOADING_ASSETS.values()),16)
        for frame in range(1,9):
            self.assertEqual(sum(f'{frame:02d}' in Path(name).name for name in LOADING_ASSETS),3)
        self.assertFalse(any('hydra' in name or 'logo' in name for name in LOADING_ASSETS))

    def test_palette_preserves_alpha_motion_positions_and_bright_head_dim_tail(self):
        for size in ((40,40),(80,80)):
            image=Image.new('RGBA',size);image.putpixel((4,7),(18,164,219,200))
            image.putpixel((10,12),(12,35,56,100));image.putpixel((2,2),(235,235,235,255))
            image.putpixel((1,1),(18,164,219,0))
            result=Image.open(io.BytesIO(loading_texture(raw(image),size))).convert('RGBA')
            self.assertEqual(result.size,size)
            self.assertEqual(result.getchannel('A').tobytes(),image.getchannel('A').tobytes())
            self.assertEqual(result.getpixel((2,2)),image.getpixel((2,2)))
            self.assertEqual(result.getpixel((1,1)),image.getpixel((1,1)))
            self.assertGreater(result.getpixel((4,7))[0],result.getpixel((10,12))[0]*3)
            self.assertGreaterEqual(result.getpixel((4,7))[0],result.getpixel((4,7))[2])
        with self.assertRaises(ValueError):loading_texture(raw(Image.new('RGBA',(20,20))),(20,20))

    def test_wine_overlays_all_original_states_but_blue_creates_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);firmware=base/'firmware';originals={}
            for n,(name,size) in enumerate(LOADING_ASSETS.items()):
                image=Image.new('RGBA',size);image.putpixel((n%20+2,5),(18,164,219,180))
                source=firmware/name;source.parent.mkdir(parents=True,exist_ok=True)
                originals[name]=raw(image);source.write_bytes(originals[name])
            self.assertEqual(prepare(base/'blue',firmware,config=self.config('blue')),[])
            self.assertFalse((base/'blue').exists())
            binds=prepare(base/'wine',firmware,config=self.config('wine_red'))
            self.assertEqual(len(binds),24)
            for target,guest in binds:
                name=guest.lstrip('/');source=Image.open(io.BytesIO(originals[name])).convert('RGBA')
                result=Image.open(target).convert('RGBA')
                self.assertEqual(result.getchannel('A').tobytes(),source.getchannel('A').tobytes())
                self.assertEqual((firmware/name).read_bytes(),originals[name])

    def test_please_wait_palette_is_limited_to_original_named_backdrops_and_preserves_text_alpha(self):
        names=('atlas_uicommon/img/Hd/domestic/PleaseWait.png',
            'atlas_uicommon/img/Hd/domestic/loading_indicator_background.png',
            'atlas_video/img/Interstitial_PleaseWait_02.png',
            'soma_uicommon/img/Sd/domestic/PleaseWait.png',
            'sw_hostlib/images/domestic/enUS/PleaseWait.png',
            'sw_hostlib/images/domestic/enUS/PleaseWaitTransparent.png',
            'sw_myworld/img/pleasewait_v2026_c.png')
        for name in names:self.assertEqual(appearance_sd.ASSETS[name],('blue',()))
        image=Image.new('RGBA',(3,1));image.putdata([(8,38,70,255),(235,235,235,255),(174,179,139,127)])
        result=Image.open(io.BytesIO(appearance_sd.recolour_blue(raw(image)))).convert('RGBA')
        self.assertNotEqual(result.getpixel((0,0)),image.getpixel((0,0)))
        self.assertEqual(result.getpixel((1,0)),image.getpixel((1,0)))
        self.assertEqual(result.getpixel((2,0)),image.getpixel((2,0)))
        self.assertEqual(result.getchannel('A').tobytes(),image.getchannel('A').tobytes())


if __name__=='__main__':unittest.main(verbosity=2)
