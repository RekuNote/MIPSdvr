"""Reference replay caps stay small and smooth without moving authored content."""
import io,sys,unittest
from pathlib import Path
from PIL import Image,ImageDraw
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import appearance_sd as sd


def png(image):
    output=io.BytesIO();image.save(output,format='PNG');return output.getvalue()


class ReplayReference(unittest.TestCase):
    def source(self,width):
        image=Image.new('RGBA',(width,39))
        ImageDraw.Draw(image).rounded_rectangle((0,0,width-1,38),radius=19,fill=(*sd.PLAYBACK_PLUM,255))
        # Original track starts beyond the cap family, with authored alpha.
        ImageDraw.Draw(image).rectangle((88,12,width-89,23),fill=(0,0,0,123))
        image.putpixel((width//2,11),(0,0,0,157))
        return image

    def test_small_reference_corners_have_straight_sides_and_smooth_coverage(self):
        self.assertEqual(sd.REPLAY_BASE_RADIUS,8)
        for width in (1166,578):
            image=Image.open(io.BytesIO(sd.replay_base_geometry(png(self.source(width))))).convert('RGBA')
            self.assertEqual(image.size,(width,39));self.assertEqual(image.getchannel('A').getbbox(),(0,0,width,36))
            self.assertEqual(image.getpixel((0,10)),(*sd.PLAYBACK_PLUM,255))
            self.assertEqual(image.getpixel((0,25)),(*sd.PLAYBACK_PLUM,255))
            self.assertEqual(image.getpixel((0,0))[3],0)
            self.assertEqual(image.getpixel((width-1,35))[3],0)
            self.assertTrue(any(0<image.getpixel((x,y))[3]<255 for x in range(8) for y in range(8)))

    def test_original_inset_rgb_alpha_and_coordinates_are_identical(self):
        for width in (1166,578):
            source=self.source(width)
            actual=Image.open(io.BytesIO(sd.replay_base_geometry(png(source)))).convert('RGBA')
            box=(39,0,width-39,36)
            self.assertEqual(actual.crop(box).tobytes(),source.crop(box).tobytes())
            self.assertEqual(actual.getpixel((width//2,11)),(0,0,0,157))
            self.assertEqual(actual.getchannel('A').crop((0,36,width,39)).getextrema(),(0,0))

    def test_timebox_top_meets_solid_surround_without_a_gap_or_shift(self):
        bar=Image.open(io.BytesIO(sd.replay_base_geometry(png(self.source(1166))))).convert('RGBA')
        timebox=Image.open(io.BytesIO(sd.timebox_geometry(png(Image.new('RGBA',sd.TIMEBOX_SIZE,(14,14,14,255))))))
        self.assertEqual(sd.REPLAY_BASE_HEIGHT,36)
        self.assertEqual(bar.getpixel((500,35))[3],255)
        self.assertEqual(timebox.getpixel((115,0))[3],255)
        self.assertEqual(timebox.size,(231,38));self.assertEqual(sd.TIMEBOX_RADIUS,8)

    def test_unrecognized_sprite_canvas_is_rejected(self):
        with self.assertRaises(ValueError):sd.replay_base_geometry(png(Image.new('RGBA',(100,39))))


if __name__=='__main__':unittest.main(verbosity=2)
