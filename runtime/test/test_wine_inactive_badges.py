"""Finite native inactive-row geometry and legible Wine badge recolouring."""
import io
from pathlib import Path
import sys
import unittest
from PIL import Image,ImageDraw

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import appearance_resources as resources
import appearance_icons as icons
from appearance_sd import playback_texture


def png(image):
    output=io.BytesIO();image.save(output,format='PNG');return output.getvalue()


class InactiveRows(unittest.TestCase):
    def original(self,size):
        image=Image.new('RGBA',size)
        image.putdata([(63,63,63,round(50*x/max(1,size[0]-1)))
                       for y in range(size[1]) for x in range(size[0])])
        return png(image)

    def test_native_caps_and_tiled_middle_form_one_complete_row_without_side_fade(self):
        left=Image.open(io.BytesIO(resources.transform_image(self.original((20,50)),'ghost','left')))
        middle=Image.open(io.BytesIO(resources.transform_image(self.original((1000,50)),'ghost')))
        right=Image.open(io.BytesIO(resources.transform_image(self.original((20,50)),'ghost','right')))
        for y in (0,1,10,25,48,49):
            self.assertEqual(left.getpixel((19,y)),middle.getpixel((0,y)))
            self.assertEqual(middle.getpixel((999,y)),right.getpixel((0,y)))
        self.assertEqual(left.getpixel((2,25))[3],255)
        self.assertEqual(middle.getpixel((500,25))[3],255)
        self.assertEqual(right.getpixel((11,25))[3],255)
        self.assertEqual(right.getchannel('A').crop((12,0,20,50)).getextrema(),(0,0))
        self.assertEqual(left.getpixel((0,0))[3],0)
        self.assertEqual(right.getpixel((19,0))[3],0)

    def test_inactive_row_has_warm_thin_outline_and_plum_vertical_shading(self):
        image=Image.open(io.BytesIO(resources.transform_image(self.original((1000,50)),'ghost')))
        outline=image.getpixel((500,0))
        self.assertEqual(outline[3],255)
        self.assertLessEqual(max(abs(a-b) for a,b in zip(outline[:3],resources.BORDER)),8)
        top=image.getpixel((500,12));bottom=image.getpixel((500,38))
        self.assertNotEqual(top,bottom)
        self.assertGreater(top[0],top[1]);self.assertGreater(bottom[0],bottom[1])
        self.assertEqual(image.getpixel((0,25)),image.getpixel((500,25)))

    def test_complete_small_native_buttons_keep_original_canvas_with_rounded_ends(self):
        for size in ((48,40),(74,50),(91,42),(120,42)):
            image=Image.open(io.BytesIO(resources.transform_image(self.original(size),'ghost')))
            self.assertEqual(image.size,size)
            self.assertEqual(image.getpixel((0,0))[3],0)
            self.assertEqual(image.getpixel((size[0]//2,size[1]//2))[3],255)

    def test_sd_and_native_tiled_hd_inactive_caps_join_without_fade(self):
        for width,height in ((24,39),(20,50)):
            left=Image.open(io.BytesIO(resources.transform_image(self.original((width,height)),'ghost','left')))
            middle=Image.open(io.BytesIO(resources.transform_image(self.original((1,height)),'ghost')))
            right=Image.open(io.BytesIO(resources.transform_image(self.original((width,height)),'ghost','right')))
            for y in (0,1,height//2,height-2,height-1):
                self.assertEqual(left.getpixel((width-1,y)),middle.getpixel((0,y)))
                self.assertEqual(right.getpixel((0,y)),middle.getpixel((0,y)))
            self.assertEqual(middle.getpixel((0,height//2))[3],255)

    def test_only_finite_original_ghost_asset_names_are_eligible(self):
        prefix=resources.IMAGE_ROOT
        self.assertEqual(resources.asset_role('ENCORE_BAR_HIGHLIGHTER_GHOST_LEFT_CAP',
            prefix+'minos_hd_image_highlighter_ghost_part_left_any.png@20,50'),'ghost')
        self.assertIsNone(resources.asset_role('UNKNOWN_HIGHLIGHTER_GHOST',prefix+'other_ghost.png@20,50'))
        self.assertIsNone(resources.asset_role('BRANDING_LOGO',prefix+'minos_hd_image_highlighter_ghost_part_left_any.png@20,50'))


class Badges(unittest.TestCase):
    def badge(self,size=(40,40)):
        image=Image.new('RGBA',size)
        ImageDraw.Draw(image).rounded_rectangle((2,5,size[0]-3,size[1]-6),radius=4,fill=(11,69,107,255))
        image.putpixel((10,10),(218,233,242,255))
        image.putpixel((11,10),(166,192,208,255))
        image.putpixel((12,10),(230,230,230,255))
        return image

    def test_native_blue_text_and_blue_body_do_not_flatten_to_identical_grey(self):
        original=self.badge();image=Image.open(io.BytesIO(icons.transform_icon(png(original),'badge')))
        glyph=image.getpixel((10,10));body=image.getpixel((20,20))
        self.assertEqual(glyph,(235,235,235,255))
        self.assertEqual(body,(0,0,0,255))
        self.assertGreater(glyph[0]-body[0],200)
        self.assertEqual(image.getpixel((12,10)),(230,230,230,255))
        self.assertEqual(image.getchannel('A').tobytes(),original.getchannel('A').tobytes())

    def test_hd_badge_has_white_outline_without_expanding_original_silhouette(self):
        original=self.badge();image=Image.open(io.BytesIO(icons.white_badge(png(original))))
        self.assertEqual(image.getpixel((20,5)),(235,235,235,255))
        self.assertEqual(image.getpixel((0,0))[3],0)
        self.assertEqual(image.size,original.size)

    def test_free_badge_is_an_exact_finite_resource_with_the_correct_canvas(self):
        value=icons.IMAGE_ROOT+'tivo_hd_icon_offer_free_en.png@96,40'
        self.assertEqual(icons.icon_role('ENCORE_VOD_FREE_ICON',value),'badge')
        self.assertIsNone(icons.icon_role('ENCORE_VOD_FREE_ICON',value.replace('@96,40','@40,40')))
        original=self.badge((96,40));image=Image.open(io.BytesIO(icons.transform_icon(png(original),'badge')))
        self.assertEqual(image.size,(96,40));self.assertEqual(image.getpixel((10,10)),(235,235,235,255))

    def test_native_sd_and_hd_badges_use_the_same_contrast_preserving_mapping(self):
        raw=png(self.badge())
        self.assertEqual(playback_texture(raw,'hd_badge'),icons.white_badge(raw))

    def test_neutral_white_badge_is_kept_byte_for_byte(self):
        image=Image.new('RGBA',(37,24),(101,101,101,255));image.putpixel((10,10),(235,235,235,255))
        raw=png(image);self.assertEqual(icons.white_badge(raw),raw)


if __name__=='__main__':unittest.main()
