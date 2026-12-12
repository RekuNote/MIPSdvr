"""Original-widget theme contracts, overlay composition and brand preservation."""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
import appearance_sd as sd
from parse_brf import MAGIC,parse
from settings_autoboot import natural


def colour(contract,value):return b'\x02'+natural(contract)+b'\x03'+value.to_bytes(4,'big')
def document(rows):return MAGIC+natural(len(rows))+b''.join(rows)
def png(pixels,size):
    image=Image.new('RGBA',size);image.putdata(pixels);out=io.BytesIO();image.save(out,format='PNG');return out.getvalue()
def pixels(raw):
    with Image.open(io.BytesIO(raw)) as image:return image.convert('RGBA').size,list(image.convert('RGBA').getdata())


class Colours(unittest.TestCase):
    def test_native_hd_badge_uses_dark_inset_and_preserves_white_letters(self):
        raw=png([(0,102,153,210),(255,255,255,255)],(2,1))
        size,result=pixels(sd.playback_texture(raw,'hd_badge'))
        self.assertEqual(size,(2,1));self.assertEqual(result,[(0,0,0,210),(255,255,255,255)])

    def test_only_checked_colour_payload_changes(self):
        raw=document([colour(0,0xff40beff),colour(11,0xff40beff),colour(12,0xffebebeb)])
        out=sd.rewrite_colours(raw,{11:(0xff40beff,0xffad7895)})
        self.assertEqual(len(raw),len(out));rows=parse(raw)['records'];changed=rows[1]
        start,end=changed['offset']+changed['size']-4,changed['offset']+changed['size']
        self.assertEqual(raw[:start],out[:start]);self.assertEqual(raw[end:],out[end:])
        self.assertEqual(parse(out)['records'][0]['value'],'0xff40beff')
        self.assertEqual(parse(out)['records'][1]['value'],'0xffad7895')

    def test_reject_changed_expected_word(self):
        with self.assertRaises(ValueError):sd.rewrite_colours(document([colour(11,0xff40be00)]),{11:(0xff40beff,0xffad7895)})

    def test_reject_missing_contract(self):
        with self.assertRaises(ValueError):sd.rewrite_colours(document([colour(12,0xff40beff)]),{11:(0xff40beff,0xffad7895)})

    def test_focus_text_is_light_for_dark_selected_sprite(self):
        self.assertEqual(sd.COLOURS['silicon/lib/silicon/SiDefaults.brf'][17],(0xff000000,0xffebebeb))

    def test_native_grid_selected_cell_text_is_white(self):
        contract=sd.COLOURS['atlas_video/lib/mwcontrols/TvGuideHdSkinStandard.brf'][14]
        self.assertEqual(contract,(0xff000000,0xffebebeb))
        raw=document([colour(12,0xffebebeb),colour(13,0xff707070),colour(14,0xff000000),colour(21,0xff000000)])
        rows=parse(sd.rewrite_colours(raw,{14:contract}))['records']
        self.assertEqual([r['value'] for r in rows],['0xffebebeb','0xff707070','0xffebebeb','0xff000000'])


class Images(unittest.TestCase):
    def test_guide_miniplayer_keeps_original_square_aperture_and_round_outline(self):
        source=Image.new('RGBA',(1280,270),(12,29,46,255))
        source.paste((12,29,46,0),(912,0,1280,207))
        source.putpixel((100,80),(100,100,100,255))
        raw=io.BytesIO();source.save(raw,format='PNG')
        result=Image.open(io.BytesIO(sd.guide_header_texture(raw.getvalue()))).convert('RGBA')
        self.assertEqual(result.size,source.size)
        changed=[(x,y) for y in range(270) for x in range(1280)
                 if result.getpixel((x,y))[3]!=source.getpixel((x,y))[3]]
        self.assertEqual(changed,[])
        self.assertEqual(result.getpixel((912,206))[3],0)
        self.assertEqual(result.getpixel((920,205)),source.getpixel((920,205)))
        self.assertEqual(result.getpixel((100,80)),source.getpixel((100,80)))
        self.assertGreater(result.getpixel((900,213))[0],80)
        self.assertLess(result.getpixel((898,221))[0],60)

    def test_guide_channel_footer_clears_only_its_black_top_separator(self):
        original=png([(2,2,2,200)]*368+[(1,1,1,200)]*(368*35),(368,36))
        result=Image.open(io.BytesIO(sd.guide_video_footer_texture(original))).convert('RGBA')
        self.assertEqual(result.size,(368,36))
        self.assertEqual(result.getpixel((0,35)),(1,1,1,200))
        self.assertEqual(result.getpixel((4,35)),(1,1,1,200))
        self.assertEqual(result.getpixel((0,31)),(1,1,1,200))
        self.assertEqual(result.getchannel('A').getextrema(),(0,200))
        self.assertEqual(result.getpixel((0,0)),(0,0,0,0))

    def test_sd_settings_native_background_has_wine_gradient_thin_frame_and_warm_original_logo(self):
        source=Image.new('RGBA',(720,480),(12,29,46,255))
        source.putpixel((100,80),(100,100,100,255))
        source.putpixel((600,400),(12,29,46,73))
        out=io.BytesIO();source.save(out,format='PNG')
        actual=Image.open(io.BytesIO(sd.sd_background_texture(out.getvalue()))).convert('RGBA')
        self.assertEqual(actual.size,source.size)
        self.assertEqual(actual.getchannel('A').tobytes(),source.getchannel('A').tobytes())
        self.assertEqual(actual.getpixel((100,80)),(104,99,94,255))
        self.assertEqual(actual.getpixel((87,200)),(173,120,149,255))
        self.assertEqual(actual.getpixel((300,124)),(173,120,149,255))
        self.assertEqual(actual.getpixel((300,436)),(173,120,149,255))
        self.assertLess(max(actual.getpixel((100,200))[:3]),20)
        self.assertLess(max(actual.getpixel((89,200))[:3]),30)
        self.assertNotEqual(actual.getpixel((40,20)),actual.getpixel((360,20)))
        self.assertEqual(sd.ASSETS['silicon/img/Sd/domestic/standard_background_480p.png'][0],'sd_background')
        with self.assertRaises(ValueError):sd.sd_background_texture(png([(0,0,0,255)],(1,1)))

    def test_alpha_neutral_pixels_and_branding_unchanged(self):
        original=[(40,100,200,255),(17,17,17,129),(255,255,255,255),(30,70,130,23)]
        out=sd.recolour_blue(png(original,(2,2)),((0,0,1,1),))
        size,actual=pixels(out);self.assertEqual(size,(2,2))
        self.assertEqual(actual[:3],original[:3]);self.assertEqual(actual[3][3],23)
        self.assertNotEqual(actual[3][:3],original[3][:3])

    def test_cross_tile_map_is_pointwise(self):
        original=[(20,40,70,255),(22,40,75,255),(22,40,75,255),(28,40,80,255)]
        whole=pixels(sd.recolour_blue(png(original,(4,1))))[1]
        left=pixels(sd.recolour_blue(png(original[:2],(2,1))))[1]
        right=pixels(sd.recolour_blue(png(original[2:],(2,1))))[1]
        self.assertEqual(whole,left+right);self.assertEqual(left[-1],right[0])

    def test_logo_assets_icons_fonts_never_in_allowlist(self):
        for name in sd.ASSETS:
            self.assertNotIn('Logo',name);self.assertNotIn('/font/',name)
            self.assertNotIn('recording_now',name);self.assertNotIn('thumb',name)

    def test_all_five_backgrounds_and_banner_have_brand_guards(self):
        self.assertTrue(sd.ASSETS['silicon/img/Sd/domestic/standard_background_480p.png'][1])
        # Grey HD silhouettes are inherently exempt from the blue-only map;
        # a rectangular copy would leave a blue patch behind the actual logo.
        self.assertFalse(sd.ASSETS['silicon/img/Hd/domestic/standard_background_720p_1.png'][1])
        self.assertFalse(sd.ASSETS['atlas_video/img/bannerControlHd/domestic/Header.png'][1])
        self.assertEqual(len([n for n in sd.ASSETS if 'standard_background_' in n]),5)

    def test_blue_background_in_brand_region_is_themed(self):
        original=[(20,40,60,255),(30,120,200,255)]
        actual=pixels(sd.recolour_blue(png(original,(2,1)),((0,0,2,1),)))[1]
        self.assertNotEqual(actual[0],original[0]);self.assertEqual(actual[1],original[1])

    def test_near_black_dithering_does_not_become_bright_panel(self):
        actual=pixels(sd.recolour_blue(png([(0,1,5,255)],(1,1))))[1][0]
        self.assertLess(max(actual[:3]),5)

    def test_playback_surround_changes_but_empty_track_stays_black(self):
        original=[(14,14,14,255),(0,0,0,255),(39,39,39,127),(0,0,0,96)]
        size,actual=pixels(sd.playback_texture(png(original,(4,1)),'replay_base'))
        self.assertEqual(size,(4,1));self.assertEqual(actual[0],(*sd.PLAYBACK_PLUM,255))
        self.assertEqual(actual[1],(0,0,0,255));self.assertEqual(actual[2],(*sd.PLAYBACK_PLUM,127))
        self.assertEqual(actual[3],original[3])

    def test_native_green_progress_and_glyph_become_red_without_changing_alpha(self):
        original=[(0,133,24,255),(80,180,60,91),(235,235,235,255),(0,0,0,0)]
        actual=pixels(sd.playback_texture(png(original,(4,1)),'play_red'))[1]
        self.assertGreater(actual[0][0],actual[0][1]);self.assertGreater(actual[1][0],actual[1][2])
        self.assertEqual([p[3] for p in actual],[p[3] for p in original])
        self.assertEqual(actual[2:],original[2:])

    def test_timebox_is_black_with_warm_outline_and_no_middle_join_seam(self):
        raw=png([(14,14,14,255)]*25,(5,5))
        left=pixels(sd.playback_texture(raw,'timebox','left'))[1]
        middle=pixels(sd.playback_texture(raw,'timebox'))[1]
        self.assertEqual(left[2*5],(173,120,149,255))
        self.assertEqual(left[2*5+4],(0,0,0,255))
        self.assertEqual(middle[2*5],(0,0,0,255))
        self.assertEqual(middle[4*5],(173,120,149,255))

    def test_info_purple_background_preserves_original_logo_and_blue_icon_becomes_white(self):
        original=[(12,29,46,255),(135,144,153,255),(0,0,0,0)]
        actual=pixels(sd.playback_texture(png(original,(3,1)),'info'))[1]
        self.assertEqual(actual[0],(*sd.INFO_PURPLE,255));self.assertEqual(actual[1:],original[1:])
        icon=[(0,153,204,91),(255,0,0,255),(80,80,80,255)]
        actual=pixels(sd.playback_texture(png(icon,(3,1)),'warm_glyph'))[1]
        self.assertEqual(actual[0],(235,235,235,91));self.assertEqual(actual[1:],icon[1:])

    def test_original_white_playhead_is_not_a_theme_overlay(self):
        self.assertFalse(any(name.endswith('/PlayHead.png') for name in sd.ASSETS))
        self.assertEqual(sd.COLOURS['atlas_video/lib/mwcontrols/TvReplayHd.brf'][40],(0xff008518,0xffec1c24))
        self.assertNotIn(12,sd.COLOURS['atlas_video/lib/mwcontrols/TvBannerHdSkinStandard.brf'])

    def test_shared_mini_guide_program_cells_are_reference_purple(self):
        for contract in (36,37,38):
            self.assertEqual(sd.COLOURS['atlas_video/lib/mwcontrols/TvGuideHdSkinStandard.brf'][contract][1],0xff30252f)
        for name in ('Grid_Available','Grid_Past'):
            self.assertEqual(sd.ASSETS['atlas_video/img/GuideHd/domestic/'+name+'.png'][0],'info')
        original=[(23,50,78,255),(0,0,0,128),(235,235,235,255)]
        actual=pixels(sd.playback_texture(png(original,(3,1)),'info'))[1]
        self.assertEqual(actual[0],(*sd.INFO_PURPLE,255));self.assertEqual(actual[1:],original[1:])
        line=pixels(sd.playback_texture(png([(0,0,0,255),(39,56,76,255)],(1,2)),'guide_line'))[1]
        self.assertEqual(line,[(0,0,0,255),(159,123,147,255)])

    def test_info_selection_has_both_vertical_edges_with_exact_native_cutout(self):
        original=[(12,29,46,255)]*100;original[0]=(0,0,0,0)
        actual=pixels(sd.playback_texture(png(original,(10,10)),'info_selection'))[1]
        self.assertEqual(actual[50],(*sd.PLAYBACK_RED,255));self.assertEqual(actual[59],(*sd.PLAYBACK_RED,255))
        self.assertEqual(actual[55],(103,13,14,255));self.assertEqual(actual[0][3],0)

    def test_requested_timebox_radius_has_straight_sides_until_last_eight_pixels(self):
        raw=png([(14,14,14,0)]*(231*38),(231,38))
        image=Image.open(io.BytesIO(sd.timebox_geometry(raw))).convert('RGBA')
        self.assertEqual(image.size,(231,38))
        edge=image.getpixel((0,20));self.assertEqual(edge,image.getpixel((230,20)))
        self.assertEqual(edge[3],255);self.assertGreater(edge[0],edge[2]);self.assertGreater(edge[2],edge[1])
        self.assertLess(image.getpixel((0,37))[3],10)
        self.assertEqual(image.getpixel((115,37)),edge)
        self.assertEqual(image.getpixel((115,20)),(0,0,0,255))

    def test_full_state_and_native_caps_have_identical_boundary_pixels(self):
        raw=png([(14,14,14,255)]*(231*38),(231,38))
        full=Image.open(io.BytesIO(sd.timebox_geometry(raw))).convert('RGBA')
        left=Image.open(io.BytesIO(sd.timebox_geometry(png([(14,14,14,255)]*(27*38),(27,38)),'left')))
        right=Image.open(io.BytesIO(sd.timebox_geometry(png([(14,14,14,255)]*(27*38),(27,38)),'right')))
        middle=Image.open(io.BytesIO(sd.timebox_geometry(png([(14,14,14,255)]*38,(1,38)),'middle')))
        composed=Image.new('RGBA',(231,38));composed.paste(left,(0,0));composed.paste(right,(204,0))
        for x in range(27,204):composed.paste(middle,(x,0))
        self.assertEqual(composed.tobytes(),full.tobytes())

    def test_transport_siblings_share_mask_and_keep_state_glyph_coordinates(self):
        base=Image.new('RGBA',(231,38),(14,14,14,255));base.putpixel((190,12),(236,28,36,255))
        raw=io.BytesIO();base.save(raw,format='PNG');a=Image.open(io.BytesIO(sd.timebox_geometry(raw.getvalue())))
        base.putpixel((190,12),(235,235,235,255));raw=io.BytesIO();base.save(raw,format='PNG')
        b=Image.open(io.BytesIO(sd.timebox_geometry(raw.getvalue())))
        self.assertEqual(a.getchannel('A').tobytes(),b.getchannel('A').tobytes())
        self.assertEqual(a.getpixel((190,12)),(236,28,36,255));self.assertEqual(b.getpixel((190,12)),(235,235,235,255))
        with self.assertRaises(ValueError):sd.timebox_geometry(png([(14,14,14,255)]*38,(1,38)))
        self.assertFalse(any(name.endswith(('TrickPlay_Fill.png','PlayHead.png','ReplayBase.png')) for name in sd.TIMEBOX_ASSETS))

    def test_control_outline_hollows_only_inside_native_red_silhouette(self):
        image=Image.new('RGBA',sd.TIMEBOX_SIZE,(0,0,0,255))
        for y in range(10,28):
            for x in range(188,202):image.putpixel((x,y),(*sd.PLAYBACK_RED,255))
        image.putpixel((170,18),(235,235,235,127))
        raw=io.BytesIO();image.save(raw,format='PNG')
        actual=Image.open(io.BytesIO(sd.outline_transport_glyph(raw.getvalue()))).convert('RGBA')
        self.assertEqual(actual.getpixel((195,18)),(0,0,0,255))
        self.assertEqual(actual.getpixel((188,18)),image.getpixel((188,18)))
        self.assertEqual(actual.getpixel((189,18)),image.getpixel((189,18)))
        self.assertEqual(actual.getpixel((170,18)),image.getpixel((170,18)))
        self.assertEqual(actual.getchannel('A').tobytes(),image.getchannel('A').tobytes())
        red=lambda im:[(x,y) for y in range(im.height) for x in range(im.width)
                       if im.getpixel((x,y))[0]>im.getpixel((x,y))[1]+14]
        before,after=red(image),red(actual)
        self.assertEqual(tuple(min(p[i] for p in before) for i in (0,1)),tuple(min(p[i] for p in after) for i in (0,1)))
        self.assertEqual(tuple(max(p[i] for p in before) for i in (0,1)),tuple(max(p[i] for p in after) for i in (0,1)))
        self.assertTrue(set(after)<set(before))

    def test_outline_scope_excludes_progress_and_native_timebox_caps(self):
        self.assertEqual(len(sd.CONTROL_GLYPH_ASSETS),60)
        self.assertTrue(sd.CONTROL_GLYPH_ASSETS<sd.TIMEBOX_ASSETS)
        self.assertFalse(any(name.endswith(('TrickPlay_Fill.png','PlayHead.png','ReplayBase.png')) or
                             'trickplay_bottom_' in name for name in sd.CONTROL_GLYPH_ASSETS))
        with self.assertRaises(ValueError):sd.outline_transport_glyph(png([(236,28,36,255)],(1,1)))

    def test_replay_surround_ends_at_timebox_top_without_moving_track_pixels(self):
        from PIL import ImageDraw
        for width in (1166,578):
            image=Image.new('RGBA',(width,39))
            ImageDraw.Draw(image).rounded_rectangle((0,0,width-1,38),radius=19,fill=(*sd.PLAYBACK_PLUM,255))
            ImageDraw.Draw(image).rectangle((178,11,width-178,24),fill=(0,0,0,91))
            raw=io.BytesIO();image.save(raw,format='PNG')
            actual=Image.open(io.BytesIO(sd.replay_base_geometry(raw.getvalue()))).convert('RGBA')
            self.assertEqual(actual.size,image.size)
            # Newly visible smaller corners may acquire surround RGB; the
            # entire authored inset/track remains at its original coordinates.
            interior=(39,0,width-39,sd.REPLAY_BASE_HEIGHT)
            self.assertEqual(actual.crop(interior).tobytes(),image.crop(interior).tobytes())
            self.assertEqual(actual.getchannel('A').getbbox(),(0,0,width,36))
            self.assertEqual(actual.getpixel((width//2,35))[3],255)
            self.assertEqual(actual.getpixel((width//2,36))[3],0)
            self.assertEqual(actual.getpixel((width//2,11)),(0,0,0,91))
            self.assertLess(actual.getpixel((0,35))[3],10)
            self.assertLess(actual.getpixel((0,0))[3],10)
        with self.assertRaises(ValueError):sd.replay_base_geometry(png([(0,0,0,255)]*39,(1,39)))


class Preparation(unittest.TestCase):
    def test_prior_overlay_composed_and_original_read_only(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);firmware=root/'firmware';session=root/'session';session.mkdir()
            name='silicon/lib/silicon/SiDefaults.brf';source=firmware/sd.ROOT/name;source.parent.mkdir(parents=True)
            words=sd.COLOURS[name]
            raw=document([colour(c,a) for c,(a,b) in words.items()]+[colour(99,0xff40beff)])
            source.write_bytes(raw);overlay=root/'earlier.brf';prior=document([colour(c,a) for c,(a,b) in words.items()]+[colour(99,0xff123456)])
            overlay.write_bytes(prior)
            binds=sd.prepare(session,firmware,[(overlay,'/'+(sd.ROOT/name).as_posix())])
            self.assertEqual(len(binds),1);out=parse(binds[0][0].read_bytes())['records']
            self.assertEqual(out[-1]['value'],'0xff123456');self.assertEqual(source.read_bytes(),raw)
            self.assertEqual(overlay.read_bytes(),prior);self.assertTrue(binds[0][0].is_relative_to(session))

    def test_unknown_firmware_colour_keeps_original(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);firmware=root/'firmware';session=root/'session';session.mkdir()
            source=firmware/sd.ROOT/'silicon/lib/silicon/SiDefaults.brf';source.parent.mkdir(parents=True)
            source.write_bytes(document([colour(10,0xff000000)]))
            with patch('builtins.print'):
                self.assertEqual(sd.prepare(session,firmware),[])
            self.assertEqual(parse(source.read_bytes())['records'][0]['value'],'0xff000000')

    def test_theme_scope_does_not_write_absent_resources(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);session=root/'session';session.mkdir();firmware=root/'firmware';firmware.mkdir()
            self.assertEqual(sd.prepare(session,firmware),[])


if __name__=='__main__':unittest.main()
