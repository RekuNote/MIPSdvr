import io,math,unittest
from PIL import Image
from appearance_sd import guide_header_texture,playback_texture,ASSETS,COLOURS
from appearance_resources import CENTRE,EDGE

def encoded(image):
    output=io.BytesIO();image.save(output,format='PNG');return output.getvalue()

class GuideWineReference(unittest.TestCase):
    def test_programme_titles_in_guide_header_are_white(self):
        for path in ('atlas_video/lib/mwcontrols/TvHdGridGuideGutsBase.brf',
                     'atlas_video/ui/Guide/TvGuideHdTivoGuts.brf',
                     'atlas_video/lib/mwcontrols/TvGuideHdSkinStandard.brf'):
            self.assertEqual(COLOURS[path][25],(0xff40beff,0xffebebeb))

    def test_header_samples_full_hd_gradient_and_preserves_video_cutout(self):
        source=Image.new('RGBA',(1280,270),(17,39,59,255))
        source.putpixel((1000,20),(101,107,112,0));source.putpixel((100,20),(235,235,235,255))
        result=Image.open(io.BytesIO(guide_header_texture(encoded(source))))
        self.assertEqual(result.size,source.size)
        self.assertEqual(result.getchannel('A').tobytes(),source.getchannel('A').tobytes())
        self.assertEqual(result.getpixel((1000,20)),source.getpixel((1000,20)))
        self.assertEqual(result.getpixel((100,20)),source.getpixel((100,20)))
        for x,y in ((0,0),(640,0),(640,269),(1279,269)):
            amount=max(0,min(1,(math.hypot(x-639.5,y-359.5)/math.hypot(640,360)-.30)/.40))
            self.assertEqual(result.getpixel((x,y)),(*tuple(round(a+(b-a)*amount) for a,b in zip(CENTRE,EDGE)),255))
        self.assertNotEqual(result.getpixel((640,0)),result.getpixel((640,269)))

    def test_footer_and_channel_strip_black_programme_cells_remain_purple(self):
        source=Image.new('RGBA',(1,97),(13,27,42,191))
        result=Image.open(io.BytesIO(playback_texture(encoded(source),'guide_black')))
        self.assertEqual(result.getpixel((0,30)),(0,0,0,191))
        prefix='atlas_video/img/GuideHd/domestic/'
        self.assertEqual(ASSETS[prefix+'GridGuide_Header.png'][0],'guide_header')
        self.assertEqual(ASSETS[prefix+'GridGuide_Footer.png'][0],'guide_black')
        self.assertEqual(ASSETS[prefix+'Grid_Available.png'][0],'info')
        self.assertEqual(COLOURS['atlas_video/lib/mwcontrols/TvGuideHdSkinStandard.brf'][15][1],0xff000000)

    def test_video_frame_has_finite_plum_stroke_soft_halo_and_removed_black_rim(self):
        source=Image.new('RGBA',(1280,270),(17,39,59,191))
        for x,y in ((909,50),(1000,210)):source.putpixel((x,y),(240,245,250,191))
        source.putpixel((1000,20),(101,107,112,73))
        source.putpixel((910,50),(0,0,0,255))
        result=Image.open(io.BytesIO(guide_header_texture(encoded(source))))
        self.assertEqual(result.getpixel((1000,20)),source.getpixel((1000,20)))
        self.assertEqual(result.getpixel((910,50)),(0,0,0,0))
        expected_alpha=source.getchannel('A');expected_alpha.putpixel((910,50),0)
        self.assertEqual(result.getchannel('A').tobytes(),expected_alpha.tobytes())
        line=result.getpixel((898,50));halo=result.getpixel((896,50));far=result.getpixel((890,50))
        self.assertEqual(line[3],191)
        self.assertGreaterEqual(min(line[:3]),80);self.assertLessEqual(max(line[:3]),100)
        self.assertGreater(line[0],line[2]);self.assertGreater(line[2],line[1])
        self.assertGreater(line[1],halo[1]);self.assertGreater(halo[1],far[1])
        # The original bright bevel beside the video must disappear; the
        # new line sits twelve pixels away, beyond a visibly dark gap.
        self.assertLess(max(result.getpixel((909,50))[:3]),40)
        self.assertLess(max(result.getpixel((1000,210))[:3]),40)
        # The 16px exterior arc is tangent to the bottom at y221. y222 is
        # already its soft halo, not another full-strength stroke row.
        bottom=result.getpixel((1000,221));below=result.getpixel((1000,222))
        distant=result.getpixel((1000,226))
        self.assertGreaterEqual(min(bottom[:3]),80)
        self.assertLess(max(bottom[:3]),100)
        for channel in range(3):
            self.assertGreater(bottom[channel],below[channel])
            self.assertGreater(below[channel],distant[channel])
        self.assertGreater(max(below[:3]),30)
        self.assertLess(max(below[:3]),60)

if __name__=='__main__':unittest.main()
