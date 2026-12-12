import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image
import appearance_sd as sd
import appearance_resources as resources
from parse_brf import MAGIC,parse
from settings_autoboot import natural
from central_menu_resources import Value,load,dump


def plugin(contract,kind,payload):
    return b'\x02'+natural(contract)+natural(kind)+natural(len(payload))+payload


def image(size=(4,4),colour=(0,13,26,255)):
    out=io.BytesIO();Image.new('RGBA',size,colour).save(out,format='PNG');return out.getvalue()


def decoded(raw):
    return Image.open(io.BytesIO(raw)).convert('RGBA')


class ModalPalette(unittest.TestCase):
    def test_checked_nested_fields_preserve_fonts_actions_and_lengths(self):
        title=b'font-data'+bytes.fromhex('ff40beff')+b'font-tail'
        body=b'png-resource-actions'+bytes.fromhex('ff000d1a')
        raw=MAGIC+natural(2)+plugin(12,91,title)+plugin(1,34,body)
        pins=((12,91,9,0xff40beff,0xffebebeb),(1,34,-4,0xff000d1a,0xff000000))
        actual=sd.rewrite_modal_colours(raw,pins)
        self.assertEqual(len(actual),len(raw));self.assertIn(b'font-data',actual)
        self.assertIn(b'png-resource-actions',actual);self.assertIn(b'font-tail',actual)
        changed={i for i,(a,b) in enumerate(zip(raw,actual)) if a!=b}
        allowed=set()
        for row,offset in zip(parse(raw)['records'],(9,len(body)-4)):
            start=row['value']['payload_offset']+offset;allowed.update(range(start,start+4))
        self.assertLessEqual(changed,allowed)

    def test_unknown_nested_value_is_rejected_without_partial_output(self):
        raw=MAGIC+natural(1)+plugin(1,34,b'wrong-colour')
        with self.assertRaises(ValueError):sd.rewrite_modal_colours(raw,((1,34,-4,0xff000d1a,0xff000000),))

    def test_wrong_plugin_type_is_rejected(self):
        raw=MAGIC+natural(1)+plugin(1,91,bytes.fromhex('ff000d1a'))
        with self.assertRaises(ValueError):sd.rewrite_modal_colours(raw,((1,34,0,0xff000d1a,0xff000000),))

    def test_all_requested_popup_families_have_explicit_contracts(self):
        for name in ('atlas_uicommon/ui/Schedule/TvSchedulerConfirmedHdOverlay.brf',
                     'atlas_video/ui/Guide/TvGuideHdOptionsOverlay.brf',
                     'atlas_video/ui/WatchRecordingHd/TvVideoDeleteRecordingHd.brf',
                     'atlas_video/ui/WatchVod/TvVideoGracefulEndingOverlay.brf'):
            self.assertIn(name,sd.MODAL_COLOURS)
            self.assertTrue(any(pin[-1]==0xff000000 for pin in sd.MODAL_COLOURS[name]))
        self.assertFalse(any('/test/' in name for name in sd.MODAL_COLOURS))

    def test_popup_body_is_opaque_black_with_two_pixel_plum_edge(self):
        actual=decoded(sd.modal_frame_texture(image(),(4,4),('top',)))
        self.assertEqual(actual.getpixel((1,0)),(173,120,149,255))
        self.assertEqual(actual.getpixel((1,1)),(173,120,149,255))
        self.assertEqual(actual.getpixel((0,2)),actual.getpixel((3,2)))
        self.assertEqual(actual.getpixel((1,3)),(0,0,0,255))

    def test_popup_original_cutouts_and_tile_dimensions_are_retained(self):
        raw=decoded(image());raw.putpixel((0,0),(255,255,255,0))
        out=io.BytesIO();raw.save(out,format='PNG')
        actual=decoded(sd.modal_frame_texture(out.getvalue(),(4,4),('top','left')))
        self.assertEqual(actual.size,(4,4));self.assertEqual(actual.getpixel((0,0))[3],0)
        self.assertEqual(actual.getpixel((3,3)),(0,0,0,255))
        with self.assertRaises(ValueError):sd.modal_frame_texture(image(),(40,40),('top',))

    def test_guide_ticks_and_hd_badge_are_finite_original_assets(self):
        self.assertEqual(sd.ASSETS['atlas_video/img/GuideHd/domestic/SeasonPass_icon.png'][0],'warm_glyph')
        self.assertEqual(sd.ASSETS['atlas_video/img/GuideHd/domestic/hd_sm_icon.png'][0],'hd_badge')
        source=Image.new('RGBA',(3,1));source.putdata([(0,102,153,128),(236,28,36,255),(255,255,255,255)])
        raw=io.BytesIO();source.save(raw,format='PNG')
        actual=list(decoded(sd.playback_texture(raw.getvalue(),'warm_glyph')).getdata())
        self.assertEqual(actual,[(235,235,235,128),(236,28,36,255),(255,255,255,255)])

    def test_search_input_allowlist_excludes_art_and_icons(self):
        base=resources.IMAGE_ROOT
        self.assertEqual(resources.asset_role('ENCORE_KEYBOARD_INPUT_BG',base+'argon_image_keyboard_input_bg_225x48_any.png@225,48'),'input')
        self.assertIsNone(resources.asset_role('ENCORE_KEYBOARD_INPUT_BG',base+'unknown_input.png@225,48'))
        self.assertIsNone(resources.asset_role('POSTER_ART',base+'argon_image_keyboard_input_bg_225x48_any.png@225,48'))

    def test_encore_modal_and_input_preserve_alpha_with_black_inset(self):
        for role in ('modal_frame','input'):
            source=Image.new('RGBA',(2,1));source.putdata([(0,0,0,100),(255,255,255,75)])
            raw=io.BytesIO();source.save(raw,format='PNG')
            self.assertEqual(list(decoded(resources.transform_image(raw.getvalue(),role)).getdata()),[(0,0,0,100),(173,120,149,75)])

    def test_popup_fills_are_opaque_while_native_backdrop_dimming_is_exact(self):
        values={'OVERLAY_MIDDLE_COLOR':'0xFF000D1A','ENCORE_COLOR_OVERLAY_CONTENTS_BACKGROUND':'0x1A1C20',
            'COLOR_OVERLAY_BACKGROUND':'0xf0232529','COLOR_OVERLAY_SECONDARY_BACKGROUND':'0x1d1e21',
            'COLOR_OVERLAY_TITLE_BACKGROUND':'0xc337393c','COLOR_OVERLAY_DIMMER':'0xcc1a1b1f',
            'ENCORE_COLOR_OVERLAY_BACKGROUND':'0xBB000000 // backdrop','COLOR_IMAGE_OVERLAY':'0xb3000000',
            'COLOR_INFO_BANNER_BACKGROUND':'0xff000d1a'}
        result=load(resources.rewrite_locale(dump({key:Value(1,value) for key,value in values.items()})))
        for key in resources.OPAQUE_MODAL_COLOURS:
            self.assertEqual(int(result[key].value,16)&0xffffff,0)
            if len(values[key])==10:self.assertEqual(int(result[key].value,16)>>24,255)
        for key in ('COLOR_OVERLAY_DIMMER','ENCORE_COLOR_OVERLAY_BACKGROUND','COLOR_IMAGE_OVERLAY'):
            self.assertEqual(result[key].value,values[key])
        self.assertEqual(result['COLOR_INFO_BANNER_BACKGROUND'].value,'0xff30252f')

    def test_native_new_dark_letters_become_white_and_pale_body_stays_black(self):
        for name,size,body in (
            ('GuideHd/domestic/new_sm_icon.png',(37,30),(202,217,224,255)),
            ('bannerControlHd/domestic/new_icon.png',(40,30),(175,177,179,255))):
            original=decoded(image(size,body))
            original.putpixel((8,9),(41,41,41,255));original.putpixel((0,0),(0,0,0,0))
            raw=io.BytesIO();original.save(raw,format='PNG');actual=decoded(sd.white_new_badge(raw.getvalue()))
            self.assertEqual(actual.getpixel((8,9)),(235,235,235,255))
            self.assertEqual(actual.getpixel((18,15)),(0,0,0,255))
            self.assertEqual(actual.size,original.size)
            self.assertEqual(actual.getchannel('A').tobytes(),original.getchannel('A').tobytes())
            self.assertEqual(sd.ASSETS['atlas_video/img/'+name][0],'new_badge')

    def test_full_original_argon_popup_cap_is_flat_not_glossy(self):
        name='argon_image_panel_overlay_part_edge_top_1046x30_any.png'
        original=image((1046,30),(118,126,133,255))
        actual=decoded(resources.popup_frame_texture(original,name))
        self.assertEqual(actual.getpixel((100,0)),(173,120,149,255))
        self.assertEqual(actual.getpixel((100,1)),(173,120,149,255))
        self.assertEqual(actual.getpixel((100,2)),(0,0,0,255))
        self.assertEqual(actual.getpixel((100,29)),(0,0,0,255))

    def test_miniplayer_inner_boundaries_clear_for_the_larger_square_video(self):
        for name,size in (
            ('tivo_hd_image_video_window_part_edge_top_any.png',(369,1)),
            ('tivo_hd_image_video_window_part_edge_right_any.png',(1,208)),
            ('tivo_hd_image_video_window_part_corner_top_right_any.png',(1,1))):
            actual=decoded(resources.video_frame_texture(image(size,(0,0,0,255)),name))
            self.assertEqual(set(actual.getdata()),{(0,0,0,0)})

    def test_miniplayer_corner_shadow_does_not_become_coloured_tail(self):
        name='tivo_hd_image_video_window_part_corner_bottom_right_any.png'
        actual=decoded(resources.video_frame_texture(image((1,20),(0,0,0,255)),name))
        self.assertEqual(actual.getpixel((0,0)),(0,0,0,0))
        self.assertEqual(actual.getpixel((0,1)),(0,0,0,51))
        self.assertEqual(actual.getpixel((0,2)),(0,0,0,51))
        with self.assertRaises(ValueError):resources.video_frame_texture(image((2,20)),name)

    def test_miniplayer_native_left_bottom_slices_have_outer_line_and_black_inner_bevel(self):
        for name,size,axis,old,new in (
            ('argon_image_video_window_part_edge_left_18x208_any.png',(18,208),0,16,4),
            ('argon_image_video_window_part_edge_bottom_388x20_any.png',(388,20),1,1,13)):
            source=decoded(image(size,(0,0,0,0)))
            for n in range(size[1-axis]):
                point=(old,n) if axis==0 else (n,old)
                source.putpixel(point,(146,151,156,255))
            out=io.BytesIO();source.save(out,format='PNG')
            actual=decoded(resources.video_frame_texture(out.getvalue(),name))
            at=lambda v:(v,50) if axis==0 else (100,v)
            self.assertEqual(actual.size,size)
            # The silver bevel is removed without replacing it with an
            # opaque black band; authored fading shadows are tested apart.
            self.assertEqual(actual.getpixel(at(old)),(0,0,0,0))
            line=actual.getpixel(at(new));halo=actual.getpixel(at(new-2))
            self.assertEqual(line[:3],resources.MINIPLAYER_STROKE)
            # Two pixels from the fine line, the requested short soft glow
            # has 20% Gaussian strength: .20*exp(-4/12.5)*255 rounds to37.
            self.assertGreater(line[3],200);self.assertEqual(halo[3],37)
            self.assertGreater(line[3],halo[3]*5)

    def test_legacy_sd_popup_keeps_magenta_keyed_corner_cutout(self):
        source=decoded(image((8,8),(0,13,26,255)));source.putpixel((0,0),(255,0,255,255))
        out=io.BytesIO();source.save(out,format='PNG')
        result=decoded(sd.modal_frame_texture(out.getvalue(),(8,8),('top','left'),True))
        self.assertEqual(result.getpixel((0,0))[3],0)
        self.assertEqual(result.getpixel((7,7)),(0,0,0,255))
        self.assertEqual(sd.COLOURS['soma_uicommon/lib/somaalpha/TvFrameDialog.brf'][7],(0,0xff000000))


if __name__=='__main__':unittest.main()
