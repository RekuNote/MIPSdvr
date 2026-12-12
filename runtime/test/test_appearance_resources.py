import configparser
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from central_menu_resources import Value,load,dump
from appearance_resources import transform_image,rewrite_locale,prepare,asset_role,embedded_alternates,highlighter_cap_side,ENCORE_ROOT


def png(size,colour):
    image=Image.new('RGBA',size,colour);stream=io.BytesIO();image.save(stream,format='PNG');return stream.getvalue()


class AppearanceResourcesTests(unittest.TestCase):
    def test_palette_preserves_unrelated_data_fonts_and_status_colours(self):
        values={'ENCORE_COLOR_TITLE_TEXT':'0x40BEFF','ENCORE_COLOR_FOCUSED_TEXT':'0x000000',
            'ENCORE_COLOR_HIGHLIGHTED_ITEM':'0x40BEFF','ENCORE_FONT':'HelveticaNeueLTPro-Lt-45-1.11.ttf',
            'VIDEO_RESOLUTION_TEST_OVERLAY_PROGRESS_BAR_COLOR':'0x00FF00',
            'ENCORE_COLOR_WARNING_TEXT':'0x7D9CB3','ACTION':'TvSettings:OpenTE3',
            'ICON':'com/tivo/tivo-logo.png@42,42'}
        original=dump({k:Value(1,v) for k,v in values.items()});result=load(rewrite_locale(original))
        self.assertEqual(result['ENCORE_COLOR_TITLE_TEXT'].value,'0xffffff')
        self.assertEqual(result['ENCORE_COLOR_FOCUSED_TEXT'].value,'0xffffff')
        self.assertEqual(result['ENCORE_COLOR_HIGHLIGHTED_ITEM'].value,'0xec1c24')
        for key in ('ENCORE_FONT','ACTION','ICON','VIDEO_RESOLUTION_TEST_OVERLAY_PROGRESS_BAR_COLOR','ENCORE_COLOR_WARNING_TEXT'):
            self.assertEqual(result[key].value,values[key])

    def test_popup_middle_is_opaque_black_and_comments_retained(self):
        raw=dump({'OVERLAY_MIDDLE_COLOR':Value(1,'0xBB000D1A // UI')})
        self.assertEqual(load(rewrite_locale(raw))['OVERLAY_MIDDLE_COLOR'].value,'0xff000000 // UI')

    def test_non_discovery_thumbnail_frame_uses_reference_wine_colour(self):
        values={'COLOR_IMAGE_PREVIEW_BACKGROUND':'0x24272a',
                'ENCORE_COLOR_PREVIEW_PANE_HEADER_BACKGROUND':'0xFF0B1826',
                'PREVIEW_BACKGROUND_COLOR_STORE_FRONT_DEFAULT':'0x12355c',
                'PREVIEW_BACKGROUND_COLOR_STORE_FRONT_A':'0x12355c',
                'DISCOVERY_BAR_PREVIEW_BACKGROUND':'0xBB000000 // discovery',
                'PREVIEW_PANE_HEADER_BACKGROUND_CORNER_RADIUS':'20'}
        result=load(rewrite_locale(dump({key:Value(1,value) for key,value in values.items()})))
        for key in tuple(values)[:4]:
            self.assertEqual(int(result[key].value,16)&0xffffff,0x452533)
        self.assertEqual(result['ENCORE_COLOR_PREVIEW_PANE_HEADER_BACKGROUND'].value,'0xff452533')
        for key in tuple(values)[4:]:self.assertEqual(result[key].value,values[key])

    def test_shared_delete_and_recording_exit_dialog_frame_is_wine_with_native_alpha(self):
        name='com/tivo/applib/ResAppLibImages/applib/images/argon_image_panel_overlay_part_top_left_30x30_any.png@30,30'
        self.assertEqual(asset_role('ENCORE_OVERLAY_PART_TOP_LEFT',name),'modal_frame')
        image=Image.new('RGBA',(3,1),(12,29,46,127))
        image.putpixel((1,0),(0,0,0,50));image.putpixel((2,0),(180,205,220,191))
        stream=io.BytesIO();image.save(stream,format='PNG')
        result=Image.open(io.BytesIO(transform_image(stream.getvalue(),'modal_frame')))
        self.assertEqual(result.getchannel('A').tobytes(),image.getchannel('A').tobytes())
        self.assertEqual(result.getpixel((1,0)),(0,0,0,50))
        for x in (0,2):
            r,g,b,a=result.getpixel((x,0));self.assertGreater(r,b);self.assertGreater(b,g)

    def test_selected_style_uses_readable_foreground(self):
        raw=dump({'EncoreFontDiscoveryBarReason_FocusedColor':Value(1,'0x000000')})
        self.assertEqual(load(rewrite_locale(raw))['EncoreFontDiscoveryBarReason_FocusedColor'].value,'0xffffff')

    def test_search_matched_prefix_stays_visible_on_selected_title(self):
        # These are the original Search match colours. The hover colour used
        # to take the general blue-to-red mapping, matching the row's fill.
        raw=dump({'KEYWORD_HIGHLIGHT_COLOR_HOVER':Value(1,'0x006699'),
                  'KEYWORD_HIGHLIGHT_COLOR':Value(1,'0x40BEFF'),
                  'UNRELATED_COLOR':Value(1,'0x006699')})
        result=load(rewrite_locale(raw,'com.tivo.encore.search.ResSearch.val'))
        for key in ('KEYWORD_HIGHLIGHT_COLOR_HOVER','KEYWORD_HIGHLIGHT_COLOR'):
            self.assertEqual(result[key].value,'0xffffff')
        self.assertEqual(result['UNRELATED_COLOR'].value,'0x670d0e')

    def test_browse_default_storefront_selected_foreground_matches_wine_highlighter(self):
        values={'COLOR_FOCUSED_TEXT_STORE_FRONT_DEFAULT':'0x000000',
                'COLOR_FOCUSED_TEXT_STORE_FRONT_A':'0x0c1019',
                'COLOR_UNFOCUSED_TEXT_STORE_FRONT_DEFAULT':'0xebebeb',
                'COLOR_DISABLED_TEXT_STORE_FRONT_DEFAULT':'0x707070',
                'UNRELATED_BACKGROUND_COLOR':'0x000000'}
        original=dump({key:Value(1,value) for key,value in values.items()})
        result=load(rewrite_locale(original))
        for key in ('COLOR_FOCUSED_TEXT_STORE_FRONT_DEFAULT','COLOR_FOCUSED_TEXT_STORE_FRONT_A'):
            self.assertEqual(result[key].value,'0xffffff')
        for key in ('COLOR_UNFOCUSED_TEXT_STORE_FRONT_DEFAULT','COLOR_DISABLED_TEXT_STORE_FRONT_DEFAULT',
                    'UNRELATED_BACKGROUND_COLOR'):
            self.assertEqual(result[key].value,values[key])

    def test_non_palette_resources_exact(self):
        raw=dump({'count':Value(2,7),'data':Value(1,'Some title'),'enabled':Value(3,True)})
        self.assertEqual(rewrite_locale(raw),raw)

    def test_background_gradient_has_reference_centre_and_edge(self):
        raw=png((80,46),(0,24,60,255));result=Image.open(io.BytesIO(transform_image(raw,'background')))
        self.assertEqual(result.size,(80,46));self.assertEqual(result.getpixel((40,23)),(54,25,37,255))
        self.assertEqual(result.getpixel((0,0)),(28,13,19,255))

    def test_panel_keeps_alpha_silhouette(self):
        image=Image.new('RGBA',(8,8),(12,12,12,102));image.putpixel((0,0),(235,235,235,0))
        stream=io.BytesIO();image.save(stream,format='PNG')
        result=Image.open(io.BytesIO(transform_image(stream.getvalue(),'panel')))
        self.assertEqual(image.getchannel('A').tobytes(),result.getchannel('A').tobytes())
        self.assertEqual(result.getpixel((4,4)),(23,10,16,102))

    def test_selected_flat_middle_has_no_vertical_cap_seams(self):
        result=Image.open(io.BytesIO(transform_image(png((60,20),(220,220,220,255)),'selected')))
        self.assertEqual(result.getpixel((30,10)),(103,13,14,255))
        self.assertEqual(result.getpixel((0,10)),result.getpixel((30,10)))
        self.assertEqual(result.getpixel((30,0)),(236,28,36,255))

    def test_native_opaque_cap_outer_edge_has_continuous_outline(self):
        raw=png((33,50),(235,235,235,255))
        left=Image.open(io.BytesIO(transform_image(raw,'selected','left')))
        right=Image.open(io.BytesIO(transform_image(raw,'selected','right')))
        self.assertEqual(left.getpixel((0,25)),(236,28,36,255))
        self.assertEqual(left.getpixel((32,25)),(103,13,14,255))
        self.assertEqual(right.getpixel((32,25)),(236,28,36,255))
        self.assertEqual(right.getpixel((0,25)),(103,13,14,255))
        self.assertEqual(highlighter_cap_side('minos_hd_image_highlighter_part_left_any.png'),'left')
        self.assertEqual(highlighter_cap_side('minos_hd_image_highlighter_part_middle_any.png'),None)

    def test_cap_corner_transparency_does_not_expand_native_geometry(self):
        image=Image.new('RGBA',(33,50),(235,235,235,255));image.putpixel((0,0),(0,0,0,0))
        stream=io.BytesIO();image.save(stream,format='PNG')
        result=Image.open(io.BytesIO(transform_image(stream.getvalue(),'selected','left')))
        self.assertEqual(result.getchannel('A').tobytes(),image.getchannel('A').tobytes())

    def test_standalone_search_keyboard_key_has_complete_red_side_strokes(self):
        name='minos_hd_image_keyboard_highlighter_any.png'
        self.assertEqual(highlighter_cap_side(name),'both')
        image=Image.new('RGBA',(49,42),(235,235,235,255))
        image.putpixel((0,0),(0,0,0,0));image.putpixel((48,0),(0,0,0,0))
        stream=io.BytesIO();image.save(stream,format='PNG')
        result=Image.open(io.BytesIO(transform_image(stream.getvalue(),'selected',highlighter_cap_side(name))))
        self.assertEqual(result.size,image.size)
        self.assertEqual(result.getchannel('A').tobytes(),image.getchannel('A').tobytes())
        self.assertEqual(result.getpixel((24,21)),(103,13,14,255))
        for x in (0,1,47,48):
            self.assertEqual(result.getpixel((x,21)),(236,28,36,255))
        self.assertIsNone(highlighter_cap_side('minos_hd_image_highlighter_part_middle_any.png'))

    def test_discovery_line_is_hidden_and_video_outline_keeps_original_alpha(self):
        original=png((7,3),(63,183,252,67))
        beam=Image.open(io.BytesIO(transform_image(original,'beam')))
        self.assertEqual(beam.size,(7,3))
        self.assertEqual(beam.getchannel('A').getextrema(),(0,0))
        frame=Image.open(io.BytesIO(transform_image(original,'video_frame')))
        r,g,b,a=frame.getpixel((3,1));self.assertGreaterEqual(r,b);self.assertEqual(a,67)
        black=Image.open(io.BytesIO(transform_image(png((1,1),(0,0,0,42)),'video_frame')))
        self.assertEqual(black.getpixel((0,0)),(173,120,149,15))

    def test_video_outline_is_distinct_from_soft_glow_and_inner_black_edge(self):
        source=Image.new('RGBA',(3,1));source.putdata([(41,41,41,166),(109,116,123,255),(0,0,0,255)])
        raw=io.BytesIO();source.save(raw,format='PNG')
        result=Image.open(io.BytesIO(transform_image(raw.getvalue(),'video_frame')))
        halo,line,inner=list(result.getdata())
        self.assertEqual(line,(173,120,149,255));self.assertEqual(inner,(0,0,0,255))
        self.assertGreater(halo[3],0);self.assertLess(halo[3],line[3]//3)
        self.assertEqual(result.size,source.size)

    def test_native_miniplayer_outline_rounds_corner_and_meets_straight_slices(self):
        from appearance_resources import video_frame_texture
        names=('argon_image_video_window_part_edge_left_18x208_any.png',
               'argon_image_video_window_part_edge_bottom_388x20_any.png',
               'argon_image_video_window_part_corner_bottom_left_18x20_any.png')
        sizes=((18,208),(388,20),(18,20))
        left,bottom,corner=[Image.open(io.BytesIO(video_frame_texture(png(size,(0,0,0,255)),name)))
                            for size,name in zip(sizes,names)]
        self.assertEqual([image.size for image in (left,bottom,corner)],list(sizes))
        self.assertLess(abs(max(corner.getpixel((x,0))[0] for x in range(18))-
                            max(left.getpixel((x,207))[0] for x in range(18))),25)
        self.assertLess(abs(max(corner.getpixel((17,y))[0] for y in range(20))-
                            max(bottom.getpixel((0,y))[0] for y in range(20))),25)
        # The rounded exterior arc remains independent of the firmware's
        # square video aperture and crosses both neighbouring slices.
        self.assertGreater(corner.getpixel((6,5))[0],70)
        far=corner.getpixel((4,13))
        self.assertLess(far[0]*far[3]/255,1)
        from appearance_resources import MINIPLAYER_OUTLINE_RADIUS
        self.assertEqual(MINIPLAYER_OUTLINE_RADIUS,16)
        source=(Path(__file__).resolve().parents[1]/'tools/build_linux_user_adapter.sh').read_text()
        self.assertNotIn('native/miniplayer_mask.c',source)
        # A short, dim halo remains visible three pixels off the thin line.
        halo=left.getpixel((1,100))
        self.assertGreater(halo[0]*halo[3]/255,6)
        self.assertLess(halo[0]*halo[3]/255,12)
        self.assertGreater(left.getpixel((4,100))[0],90)

    def test_native_miniplayer_clears_inner_rim_and_keeps_faint_corner_shadow(self):
        from appearance_resources import video_frame_texture
        for name,size in (
                ('tivo_hd_image_video_window_part_edge_top_any.png',(369,1)),
                ('tivo_hd_image_video_window_part_edge_right_any.png',(1,208)),
                ('tivo_hd_image_video_window_part_corner_top_right_any.png',(1,1)),
                ('tivo_hd_image_video_window_part_corner_top_left_any.png',(18,1)),
                ('tivo_hd_image_video_window_part_corner_bottom_right_any.png',(1,20))):
            raw=png(size,(0,0,0,255))
            result=Image.open(io.BytesIO(video_frame_texture(raw,name))).convert('RGBA')
            self.assertEqual(result.size,size)
            if 'top_left' in name:
                self.assertEqual(result.getpixel((17,0)),(0,0,0,0))
                self.assertEqual(result.getpixel((0,0)),(0,0,0,51))
            elif 'bottom_right' in name:
                self.assertEqual(result.getpixel((0,0)),(0,0,0,0))
                self.assertEqual(result.getpixel((0,1)),(0,0,0,51))
            else:self.assertEqual(set(result.getdata()),{(0,0,0,0)})

    def test_wine_preserves_native_card_frames_and_disables_separate_shadow(self):
        original=dump({'DISCOVERY_BAR_FORMAT':Value(1,'DiscoveryBarBackgroundImagesHorizontalLine'),
                       'DISCOVERY_BAR_SHADOW_EFFECT':Value(1,'TRUE')})
        result=load(rewrite_locale(original))
        self.assertEqual(result['DISCOVERY_BAR_FORMAT'].value,'DiscoveryBarBackgroundImagesHorizontalLine')
        self.assertEqual(result['DISCOVERY_BAR_SHADOW_EFFECT'].value,'FALSE')

    def test_active_native_panel_keeps_matching_native_fill_and_wine_border(self):
        image=Image.new('RGBA',(3,1),(12,12,12,102));image.putpixel((1,0),(235,235,235,91));image.putpixel((2,0),(0,0,0,0))
        stream=io.BytesIO();image.save(stream,format='PNG')
        result=Image.open(io.BytesIO(transform_image(stream.getvalue(),'active_panel')))
        self.assertEqual(result.getpixel((0,0)),(12,12,12,102))
        self.assertEqual(result.getpixel((1,0)),(173,120,149,255))
        self.assertEqual(result.getpixel((2,0))[3],0)

    def test_inactive_selection_uses_reference_white_with_native_alpha(self):
        image=Image.open(io.BytesIO(transform_image(png((3,2),(100,100,100,41)),'ghost')))
        self.assertEqual(image.getpixel((1,1)),(255,255,255,41))

    def test_inactive_right_cap_ends_at_adjacent_active_bar_without_layout_change(self):
        raw=png((20,50),(255,255,255,63))
        right=Image.open(io.BytesIO(transform_image(raw,'ghost','right')))
        left=Image.open(io.BytesIO(transform_image(raw,'ghost','left')))
        self.assertEqual(right.size,(20,50))
        self.assertEqual(right.getchannel('A').getbbox(),(0,0,12,50))
        self.assertEqual(right.getchannel('A').crop((12,0,20,50)).getextrema(),(0,0))
        edge=right.getpixel((11,25))
        self.assertEqual(edge[3],255)
        self.assertLessEqual(max(abs(a-b) for a,b in zip(edge[:3],(173,120,149))),10)
        self.assertEqual(right.getpixel((0,25)),left.getpixel((19,25)))
        self.assertEqual(left.getchannel('A').getbbox(),(0,0,20,50))
        layout=dump({'NARROW_LEFT_LEFTPANE_LIST_AREA':Value(8,'125; 55; 225; 431')})
        self.assertEqual(rewrite_locale(layout,'com.tivo.applib.templates.ResLayouts.val'),layout)

    def test_adjacent_native_panel_cap_fill_samples_have_continuous_coverage(self):
        image=Image.new('RGBA',(4,1),(12,12,12,102))
        image.putpixel((0,0),(12,12,12,101));image.putpixel((2,0),(13,13,13,102));image.putpixel((3,0),(0,0,0,50))
        stream=io.BytesIO();image.save(stream,format='PNG')
        result=Image.open(io.BytesIO(transform_image(stream.getvalue(),'active_panel')))
        first=[result.getpixel((x,0)) for x in range(3)]
        self.assertLessEqual(max(p[3] for p in first)-min(p[3] for p in first),3)
        self.assertLessEqual(max(p[0] for p in first)-min(p[0] for p in first),1)
        self.assertEqual(result.getpixel((3,0)),(0,0,0,50))

    def test_only_named_encore_decorations_are_theme_candidates(self):
        self.assertEqual(asset_role('DISCOVERY_BAR_LINE_IMAGE',ENCORE_ROOT+'beam.png@76,7'),'beam')
        self.assertEqual(asset_role('VIDEO_WINDOW_LEFT_EDGE',ENCORE_ROOT+'left.png@18,208'),'video_frame')
        self.assertIsNone(asset_role('VIDEO_WINDOW_ERROR_ICON',ENCORE_ROOT+'error.png@368,50'))
        self.assertIsNone(asset_role('POSTER_ART',ENCORE_ROOT+'poster.png@180,158'))

    def test_reference_white_text_does_not_brighten_disabled_or_recording_text(self):
        values={'EncoreFontListItems_Color':'0xebebeb','COLOR_PRIMARY_TEXT':'0xebebeb',
                'EncoreFontListItemsDimmed_Color':'0x707070','RECORD_WARNING_COLOR':'0xebebeb'}
        result=load(rewrite_locale(dump({key:Value(1,value) for key,value in values.items()})))
        self.assertEqual(result['EncoreFontListItems_Color'].value,'0xffffff')
        self.assertEqual(result['COLOR_PRIMARY_TEXT'].value,'0xffffff')
        self.assertEqual(result['EncoreFontListItemsDimmed_Color'].value,'0x707070')
        self.assertEqual(result['RECORD_WARNING_COLOR'].value,'0xebebeb')

    def test_remote_icons_branding_and_art_not_candidates(self):
        path='com/tivo/applib/ResAppLibImages/applib/images/tivo_logo.png@80,80'
        for key in ('PRIMARY_BRANDING_ICON','CHANNEL_LOGO','POSTER_ART','ENCORE_BUTTON_COLOR3_ICON_HIGHLIGHTED'):
            self.assertIsNone(asset_role(key,path))
        self.assertIsNone(asset_role('BACKGROUND_IMAGE','https://example.invalid/poster.png@80,80'))

    def test_blue_does_not_bind_or_rewrite_any_firmware_resource(self):
        config=configparser.ConfigParser();config['appearance']={'theme':'blue','layout':'home_live'}
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(prepare(Path(folder)/'absent-session',Path(folder)/'absent-image',config=config),[])
            self.assertFalse((Path(folder)/'absent-session').exists())

    def test_existing_locale_overlay_composes_without_changing_original(self):
        config=configparser.ConfigParser();config['appearance']={'theme':'wine_red','layout':'tivo_central'}
        relative=Path('tvlib/locale/en_us_720p_domestic/com.tivo.encore.central.ResCentral.val')
        original=dump({'CENTRAL_TITLE':Value(1,'TiVo Central'),'PANEL_BACKGROUND_COLOR':Value(1,'0xFF0B1826')})
        staged=dump({'CENTRAL_TITLE':Value(1,'Home'),'PANEL_BACKGROUND_COLOR':Value(1,'0xFF0B1826')})
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);firmware=base/'firmware';source=firmware/relative;source.parent.mkdir(parents=True);source.write_bytes(original)
            session=base/'session';session.mkdir();overlay=session/'central.val';overlay.write_bytes(staged)
            with patch('appearance_sd.prepare',return_value=[]):
                binds=prepare(session,firmware,[(overlay,'/'+relative.as_posix())],config=config)
            result=load(binds[0][0].read_bytes())
            self.assertEqual(result['CENTRAL_TITLE'].value,'Home')
            self.assertEqual(result['PANEL_BACKGROUND_COLOR'].value,'0xff170a10')
            self.assertEqual(source.read_bytes(),original);self.assertEqual(overlay.read_bytes(),staged)

    def test_only_matching_native_virgin_shape_roles_are_selected(self):
        prefix='com/tivo/applib/'
        values={'BAR_HIGHLIGHTER_LEFT_CAP_STORE_FRONT_DEFAULT':Value(1,prefix+'ResAppLibImages/applib/images/left.png@33,50'),
            'BAR_HIGHLIGHTER_LEFT_CAP_STORE_FRONT_A':Value(1,prefix+'screenthemes/ResScreenThemes/images/virgin_sky_left.png@33,50'),
            'LOGO_STORE_FRONT_DEFAULT':Value(1,prefix+'ResAppLibImages/applib/images/tivo.png@80,80'),
            'LOGO_STORE_FRONT_A':Value(1,prefix+'screenthemes/ResScreenThemes/images/virgin_sky_logo.png@80,80')}
        self.assertEqual(len(embedded_alternates(values)),1)

    def test_embedded_palette_cannot_replace_original_native_alpha(self):
        config=configparser.ConfigParser();config['appearance']={'theme':'wine_red'}
        normal='com/tivo/applib/ResAppLibImages/applib/images/native_panel.png'
        alternate='com/tivo/applib/screenthemes/ResScreenThemes/images/virgin_sky_panel.png'
        locale=Path('tvlib/locale/en_us_720p_domestic/com.tivo.applib.screenthemes.ResScreenThemes.val')
        mapping={'PANEL_PART_STORE_FRONT_DEFAULT':Value(1,normal+'@4,4'),
                 'PANEL_PART_STORE_FRONT_A':Value(1,alternate+'@4,4')}
        image=Image.new('RGBA',(4,4),(12,12,12,102));image.putpixel((0,0),(0,0,0,0));stream=io.BytesIO();image.save(stream,format='PNG')
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);firmware=base/'firmware';session=base/'session';session.mkdir()
            (firmware/locale).parent.mkdir(parents=True);(firmware/locale).write_bytes(dump(mapping))
            for name,data in ((normal,stream.getvalue()),(alternate,png((4,4),(235,235,235,255)))):
                target=firmware/'tvlib/assets'/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
            with patch('appearance_sd.prepare',return_value=[]),patch('appearance_icons.prepare',return_value=[]),patch('appearance_branding.prepare',return_value=[]):
                binds=prepare(session,firmware,config=config)
            result=Image.open(dict((guest,path) for path,guest in binds)['/tvlib/assets/'+normal])
            self.assertEqual(result.getchannel('A').tobytes(),image.getchannel('A').tobytes())


if __name__=='__main__':unittest.main()
