"""Channel marks use the native box without padding, distortion or clipping."""
import sys,tempfile,unittest
from pathlib import Path
from PIL import Image,ImageDraw
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from channel_logos import fit_image,fit,GUIDE_BOX


class ChannelLogoFit(unittest.TestCase):
    def test_wide_transparent_padded_wordmark_fills_width_and_keeps_complete_mark(self):
        image=Image.new('RGBA',(400,200))
        ImageDraw.Draw(image).rectangle((40,80,359,119),fill=(200,25,35,255))
        result=fit_image(image)
        self.assertEqual(result.size,(120,15))
        self.assertEqual(result.getchannel('A').getbbox(),(0,0,120,15))
        self.assertEqual(result.getpixel((0,7)),(200,25,35,255))
        self.assertEqual(result.getpixel((119,7)),(200,25,35,255))

    def test_tall_logo_fits_height_with_original_aspect_in_guide_and_partner_boxes(self):
        image=Image.new('RGBA',(200,300))
        ImageDraw.Draw(image).rectangle((80,50,119,249),fill=(20,80,190,255))
        self.assertEqual(fit_image(image).size,(6,30))
        self.assertEqual(fit_image(image,(32,32)).size,(6,32))

    def test_opaque_uniform_outer_matte_is_trimmed_without_removing_wordmark(self):
        image=Image.new('RGBA',(400,200),'white')
        ImageDraw.Draw(image).rectangle((100,80,299,119),fill='black')
        result=fit_image(image)
        self.assertLess(result.height,30);self.assertEqual(result.width,120)
        box=result.convert('RGB').point(lambda value:255-value).getbbox()
        self.assertIsNotNone(box);self.assertLessEqual(box[0],1)
        self.assertGreaterEqual(box[2],result.width-1)

    def test_already_tight_logo_retains_every_pixel_and_translucent_edge(self):
        image=Image.new('RGBA',GUIDE_BOX,(200,25,35,255))
        image.putpixel((0,0),(255,255,255,30));image.putpixel((119,29),(0,0,0,128))
        result=fit_image(image)
        self.assertEqual(result.size,image.size);self.assertEqual(result.tobytes(),image.tobytes())

    def test_nonuniform_outer_art_and_blank_images_are_not_cropped(self):
        image=Image.new('RGBA',(120,30),'white')
        ImageDraw.Draw(image).line((0,0,119,29),fill='black',width=2)
        self.assertEqual(fit_image(image).tobytes(),image.tobytes())
        blank=Image.new('RGBA',(120,30))
        self.assertEqual(fit_image(blank).tobytes(),blank.tobytes())

    def test_prepared_file_keeps_original_download_and_writes_bounded_png(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'original.png';target=Path(folder)/'prepared.png'
            image=Image.new('RGBA',(200,100));ImageDraw.Draw(image).rectangle((50,40,149,59),fill='red')
            image.save(source);original=source.read_bytes();fit(source,target)
            self.assertEqual(source.read_bytes(),original)
            with Image.open(target) as result:
                self.assertEqual(result.format,'PNG');self.assertEqual(result.size,(120,24))
        with self.assertRaises(ValueError):fit_image(Image.new('RGBA',(4097,1)))


if __name__=='__main__':unittest.main(verbosity=2)
