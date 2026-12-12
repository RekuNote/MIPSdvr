"""Composition checks against the real firmware sprites, not sample colours."""
import configparser
import io
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'tools'))
import appearance_resources as hd
import appearance_sd as sd


def rgba(raw):
    return Image.open(io.BytesIO(raw)).convert('RGBA')


class NativeMiniplayerResources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))

    def original(self,name,root=hd.ASSET_ROOT):
        return (self.firmware/root/name).read_bytes()

    def test_original_hd_frame_has_one_continuous_round_line_and_no_silver_bevel(self):
        names=('argon_image_video_window_part_edge_left_18x208_any.png',
               'argon_image_video_window_part_edge_bottom_388x20_any.png',
               'argon_image_video_window_part_corner_bottom_left_18x20_any.png')
        originals=[self.original(hd.ENCORE_ROOT+name) for name in names]
        left,bottom,corner=[rgba(hd.video_frame_texture(raw,name))
                            for raw,name in zip(originals,names)]
        old_left=rgba(originals[0]);old_bottom=rgba(originals[1])
        self.assertGreater(min(old_left.getpixel((16,100))[:3]),100)
        self.assertGreater(min(old_bottom.getpixel((100,1))[:3]),50)
        self.assertLess(max(left.getpixel((16,100))[:3]),1)
        self.assertLess(max(bottom.getpixel((100,1))[:3]),1)
        # Original black shadow alpha differs between these resources. The
        # composited warm glow must nevertheless agree at the same distance.
        visible=lambda pixel:pixel[0]*pixel[3]/255
        for a,b in (((2,100),(100,11)),((1,100),(100,10))):
            self.assertAlmostEqual(visible(left.getpixel(a)),visible(bottom.getpixel(b)),delta=.25)
        self.assertGreater(visible(left.getpixel((2,100))),13)
        self.assertLess(visible(left.getpixel((2,100))),15)
        self.assertGreater(visible(left.getpixel((4,100))),90)
        # Stitch the actual pieces in their firmware coordinates. The lower
        # left arc crosses BOTH joins; no invented end cap can hide a seam.
        stitched=Image.new('RGBA',(50,48))
        stitched.paste(left.crop((0,180,18,208)),(0,0))
        stitched.paste(corner,(0,28))
        stitched.paste(bottom.crop((0,0,32,20)),(18,28))
        for y in range(48):
            for x in range(50):
                r,g,b,a=stitched.getpixel((x,y))
                # Independent circle/straight distance in the common canvas.
                distance=math.hypot(x-20,y-25)-16 if x<20 and y>25 else 4-x if x<20 else y-41
                if abs(distance)<.25:self.assertGreater(r*a/255,70,(x,y))
                if abs(distance)>7:self.assertLess(r*a/255,1,(x,y))
        for raw,new in zip(originals,(left,bottom,corner)):
            self.assertEqual(rgba(raw).size,new.size)
        # The native aperture now fills the removed top/right black rim.
        for name in ('tivo_hd_image_video_window_part_edge_top_any.png',
                     'tivo_hd_image_video_window_part_edge_right_any.png'):
            raw=self.original(hd.ENCORE_ROOT+name)
            result=rgba(hd.video_frame_texture(raw,name))
            self.assertEqual(result.getchannel('A').getextrema(),(0,0))

    def test_original_hd_shadow_is_retained_at_one_fifth_opacity_behind_line_and_glow(self):
        names=('argon_image_video_window_part_edge_left_18x208_any.png',
               'argon_image_video_window_part_edge_bottom_388x20_any.png',
               'argon_image_video_window_part_corner_bottom_left_18x20_any.png')
        originals={name:self.original(hd.ENCORE_ROOT+name) for name in names}
        softened_shadow=0
        for index,name in enumerate(names):
            original=rgba(originals[name]);result=rgba(hd.video_frame_texture(originals[name],name))
            self.assertEqual(result.size,original.size)
            # A varying Wine background measures the retained fading shadow
            # separately from the outer line/glow and removed inner rim.
            backdrop=Image.new('RGBA',original.size)
            backdrop.putdata([(54+x%9,25+y%11,37+(x+y)%7,255)
                              for y in range(original.height) for x in range(original.width)])
            composed=Image.alpha_composite(backdrop,result)
            for y in range(original.height):
                for x in range(original.width):
                    native_boundary=(index==0 and x==17 or index==1 and y==0 or index==2 and (x,y)==(17,0))
                    if native_boundary:
                        self.assertEqual(original.getpixel((x,y)),(0,0,0,255))
                        self.assertEqual(result.getpixel((x,y)),(0,0,0,0))
                    else:
                        self.assertTrue(all(a>=b*.8-.6 for a,b in zip(composed.getpixel((x,y))[:3],
                                                                    backdrop.getpixel((x,y))[:3])),(name,x,y))
                        before=original.getpixel((x,y));after=result.getpixel((x,y))
                        if before[3] and max(before[:3])<70 and max(after[:3])==0:
                            self.assertEqual(after[3],round(before[3]*.2));softened_shadow+=1
            self.assertEqual(self.original(hd.ENCORE_ROOT+name),originals[name])
        self.assertGreater(softened_shadow,1500)
        left=rgba(hd.video_frame_texture(originals[names[0]],names[0]))
        # Authored x15 shadow is much fainter; the x16 silver bevel disappears.
        self.assertGreater(left.getpixel((15,100))[3],0)
        self.assertLessEqual(left.getpixel((15,100))[3],51)
        self.assertEqual(left.getpixel((16,100))[3],0)
        self.assertGreater(left.getpixel((4,100))[3],230)
        self.assertGreater(left.getpixel((1,100))[3],15)
        self.assertLess(left.getpixel((1,100))[3],40)
        config=configparser.ConfigParser();config['appearance']={'theme':'blue'}
        with tempfile.TemporaryDirectory(prefix='miniplayer-blue-') as folder:
            session=Path(folder)/'absent'
            self.assertEqual(hd.prepare(session,self.firmware,config=config),[])
            self.assertFalse(session.exists())
        for name,raw in originals.items():self.assertEqual(self.original(hd.ENCORE_ROOT+name),raw)

    def test_original_guide_header_footer_clear_only_the_black_video_rim(self):
        raw=self.original('atlas_video/img/GuideHd/domestic/GridGuide_Header.png',sd.ROOT)
        original=rgba(raw);header=rgba(sd.guide_header_texture(raw))
        footer_raw=self.original('atlas_video/img/GuideHd/domestic/GridGuide_VideoWindow_Footer.png',sd.ROOT)
        footer=rgba(sd.guide_video_footer_texture(footer_raw))
        before_footer=rgba(sd.playback_texture(footer_raw,'info'))
        video=Image.new('RGBA',(368,207))
        video.putdata([((x*17)%256,(y*29)%256,((x+y)*7)%256,255)
                       for y in range(207) for x in range(368)])
        clipped=Image.alpha_composite(video,header.crop((912,0,1280,207)))
        # Every decoded video pixel, including the lower-left corner, passes
        # through the exact original rectangular alpha aperture unchanged.
        for y in range(207):
            for x in range(368):
                self.assertEqual(clipped.getpixel((x,y)),video.getpixel((x,y)))
        self.assertEqual(footer.crop((0,1,368,36)).tobytes(),before_footer.crop((0,1,368,36)).tobytes())
        self.assertEqual(footer.getchannel('A').crop((0,0,368,1)).getextrema(),(0,0))
        for y in range(270):
            for x in range(1280):
                native=original.getpixel((x,y))
                rim=910<=x<1280 and y<209 and not (912<=x<1280 and y<207) and native==(0,0,0,255)
                self.assertEqual(header.getpixel((x,y))[3],0 if rim else native[3])
        self.assertEqual(header.getchannel('A').point(lambda value:255 if value<8 else 0).getbbox(),(910,0,1280,209))
        # Existing silver bevels are replaced, leaving the thin outer line.
        self.assertLess(max(header.getpixel((909,100))[:3]),40)
        self.assertLess(max(header.getpixel((1000,209))[:3]),60)
        self.assertGreater(min(header.getpixel((898,100))[:3]),85)
        self.assertGreater(min(header.getpixel((1000,221))[:3]),85)
        # Actual original Guide resource proves the bottom stroke is y221;
        # y222 carries a dimmer halo and y226 has almost reached background.
        line,halo,far=[header.getpixel((1000,y)) for y in (221,222,226)]
        for channel in range(3):
            self.assertGreater(line[channel],halo[channel])
            self.assertGreater(halo[channel],far[channel])

    def test_original_search_key_has_complete_red_sides_with_exact_native_alpha(self):
        name='minos_hd_image_keyboard_highlighter_any.png'
        raw=self.original(hd.IMAGE_ROOT+name)
        original=rgba(raw);result=rgba(hd.transform_image(raw,'selected',hd.highlighter_cap_side(name)))
        self.assertEqual(original.size,(49,42))
        self.assertEqual(result.getchannel('A').tobytes(),original.getchannel('A').tobytes())
        for y in range(10,32):
            for x in (0,1,47,48):self.assertEqual(result.getpixel((x,y)),(*hd.SELECTED_BORDER,255))
        self.assertEqual(result.getpixel((24,21)),(*hd.SELECTION,255))


if __name__=='__main__':unittest.main()
