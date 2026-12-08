"""Regional defaults must not alter track choice, timing or authored captions."""
from pathlib import Path
import io
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import jellyfin_tracks
import subtitle_style
import setup_linux_translation


ASS = '''[Script Info]
ScriptType: v4.00+
PlayResX: 384
PlayResY: 288
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,16,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,A UK subtitle has {\\c&H00FFFF&}yellow{\\c} text\\NSecond line.
'''


class RegionalSubtitles(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.country = self.root / 'country'
        self.country.write_text('United Kingdom\n')
        self.ass = self.root / 'caption.ass'
        self.ass.write_text(ASS)
        self.region = patch.object(subtitle_style, 'COUNTRY', self.country)
        self.region.start()
        self.addCleanup(self.region.stop)

    def style(self, codec='subrip', **stream):
        return subtitle_style.force_style(self.ass, {'Codec': codec, **stream})

    def tracks(self, stream):
        tracks = jellyfin_tracks.Tracks.__new__(jellyfin_tracks.Tracks)
        tracks.choice = True, 3
        tracks.subtitles = [dict(Index=3, Type='Subtitle', **stream)]
        tracks.media_source = {'MediaStreams': [dict(Type='Video', Width=1920, Height=1080)]}
        tracks.subtitle_path = lambda index: (self.ass, tracks.subtitles[0])
        return tracks

    def test_only_actual_saved_uk_region(self):
        for region in ('United States', 'Canada', 'Australia', '', 'GB', 'en-GB'):
            with self.subTest(region=region):
                self.country.write_text(region)
                self.assertIsNone(self.style(Language='eng'))
        self.country.unlink()
        self.assertIsNone(self.style(Language='eng'))
        self.country.write_text('  UNITED KINGDOM\n')
        self.assertIsNotNone(self.style(Language='fra'))

    def test_plain_text_codecs_receive_defaults(self):
        for codec in subtitle_style.PLAIN_CODECS:
            with self.subTest(codec=codec):
                style = self.style(codec)
                self.assertIn('PrimaryColour=&H00FFFFFF', style)
                self.assertIn('BackColour=&H00000000', style)
                self.assertIn('BorderStyle=3', style)
                self.assertIn('Bold=1', style)
                self.assertIn('MarginL=61,MarginR=61,MarginV=46', style)

    def test_authored_and_bitmap_subtitles_unchanged(self):
        for codec in ('ass', 'ssa', 'ttml', 'dfxp', 'dvb_subtitle', 'hdmv_pgs_subtitle', 'dvd_subtitle', ''):
            with self.subTest(codec=codec):
                self.assertIsNone(self.style(codec))
        self.assertIsNone(self.style('subrip', IsTextSubtitleStream=False))

    def test_source_cues_and_inline_colours_are_read_only(self):
        before = self.ass.read_bytes()
        style = self.style()
        self.assertNotIn('yellow', style)
        self.assertEqual(self.ass.read_bytes(), before)

    def test_uses_ass_coordinate_system(self):
        self.ass.write_text(ASS.replace('384', '1920').replace('288', '1080'))
        self.assertIn('Fontsize=81.000', self.style())
        self.assertIn('MarginL=307,MarginR=307,MarginV=173', self.style())

    def test_invalid_dimensions_fall_back_safely(self):
        self.ass.write_text(ASS.replace('384', '9999999').replace('288', '0'))
        self.assertIn('MarginL=61,MarginR=61,MarginV=46', self.style())

    def test_four_three_allows_wider_safe_area(self):
        style = subtitle_style.force_style(self.ass, {'Codec': 'srt'}, {'MediaStreams': [
            {'Type': 'Video', 'Width': 1440, 'Height': 1080}]})
        self.assertIn('MarginL=23,MarginR=23', style)

    def test_portrait_uses_smaller_relative_text(self):
        style = subtitle_style.force_style(self.ass, {'Codec': 'srt'}, {'MediaStreams': [
            {'Type': 'Video', 'Width': 1080, 'Height': 1920}]})
        self.assertIn('Fontsize=12.096', style)
        self.assertIn('MarginL=23,MarginR=23', style)

    def test_broken_video_metadata_uses_landscape_defaults(self):
        for width, height in ((0, 0), ('bad', None), (9999999, 1)):
            style = subtitle_style.force_style(self.ass, {'Codec': 'srt'}, {'MediaStreams': [
                {'Type': 'Video', 'Width': width, 'Height': height}]})
            self.assertIn('MarginL=61,MarginR=61', style)

    def test_active_uk_filter_preserves_start_offset_and_choice(self):
        tracks = self.tracks({'Codec': 'subrip', 'IsTextSubtitleStream': True})
        options = tracks.video_options(12345)
        self.assertEqual(options[0], '-vf')
        self.assertTrue(options[1].startswith("scale=w='min(1280,iw)':h=-2,setpts=PTS+12.345/TB,subtitles=filename="))
        self.assertIn(':force_style=', options[1])
        self.assertTrue(options[1].endswith(',setpts=PTS-12.345/TB'))
        self.assertEqual(tracks.choice, (True, 3))

    def test_disabled_or_missing_track_keeps_video_copy(self):
        tracks = self.tracks({'Codec': 'subrip'})
        for choice in ((False, 3), (True, -1), (True, 40)):
            tracks.choice = choice
            tracks.subtitle_path = lambda index: self.fail('disabled captions must not be downloaded')
            self.assertEqual(tracks.video_options(0), ['-c:v', 'copy'])

    def test_non_uk_filter_is_unchanged(self):
        self.country.write_text('United States')
        tracks = self.tracks({'Codec': 'subrip'})
        graph = tracks.video_options(2500)[1]
        self.assertEqual(graph, f"scale=w='min(1280,iw)':h=-2,setpts=PTS+2.500/TB,subtitles=filename={self.ass},setpts=PTS-2.500/TB")

    def test_authored_ass_filter_is_unchanged(self):
        tracks = self.tracks({'Codec': 'ass'})
        self.assertNotIn('force_style', tracks.video_options(0)[1])

    def test_embedded_bitmap_keeps_original_overlay(self):
        tracks = self.tracks({'Codec': 'hdmv_pgs_subtitle', 'IsTextSubtitleStream': False})
        tracks.subtitle_path = lambda index: (None, tracks.subtitles[0])
        self.assertEqual(tracks.video_options(0)[:4], [
            '-filter_complex', "[0:v:0][0:3]overlay=eof_action=pass,scale=w='min(1280,iw)':h=-2[v]", '-map', '[v]'])

    def test_external_bitmap_keeps_server_overlay(self):
        tracks = self.tracks({'Codec': 'hdmv_pgs_subtitle', 'IsTextSubtitleStream': False, 'IsExternal': True})
        self.assertEqual(tracks.video_options(0), ['-c:v', 'copy'])

    def test_screenfont_family_and_bold_are_requested_for_uk_plain_text(self):
        style = self.style()
        self.assertIn('Fontname=TiresiasScreenfont,', style)
        self.assertIn('Bold=1,', style)

    def test_font_directory_is_only_the_existing_original_vhd_font(self):
        with patch.object(setup_linux_translation, 'data_root', return_value=self.root):
            self.assertIsNone(subtitle_style.font_directory())
            folder = self.root / 'linuxfs/firmware/tvlib/font/dtvcc'
            folder.mkdir(parents=True)
            font = folder / 'TiresiasScreenfont.ttf'
            font.mkdir()
            self.assertIsNone(subtitle_style.font_directory())
            font.rmdir()
            font.write_bytes(b'private fixture font path')
            self.assertEqual(subtitle_style.font_directory(), folder)

    def test_uk_filter_adds_original_font_directory_without_copying_it(self):
        folder = self.root / 'original-fonts'
        folder.mkdir()
        with patch.object(subtitle_style, 'font_directory', return_value=folder):
            graph = self.tracks({'Codec': 'subrip'}).video_options(0)[1]
        self.assertIn(f':fontsdir={folder}:force_style=', graph)
        self.assertIn('Fontname=TiresiasScreenfont', graph)
        self.assertEqual(list(folder.iterdir()), [])

    def test_unsafe_font_filter_paths_are_rejected(self):
        for name in ("font'quote", 'font:option', 'font,filter', 'font;filter',
                     'font[output]', 'font\\escape'):
            with self.subTest(name=name), patch.object(subtitle_style, 'font_directory', return_value=Path(name)):
                with self.assertRaisesRegex(ValueError, 'Unsafe subtitle font path'):
                    self.tracks({'Codec': 'subrip'}).video_options(0)

    def test_non_uk_and_authored_subtitles_do_not_resolve_vhd_fonts(self):
        with patch.object(subtitle_style, 'font_directory', side_effect=AssertionError('Font lookup out of scope')):
            for codec in ('ass', 'ttml', 'hdmv_pgs_subtitle'):
                self.tracks({'Codec': codec}).video_options(0)
            self.country.write_text('United States')
            self.assertNotIn('fontsdir=', self.tracks({'Codec': 'subrip'}).video_options(0)[1])

    def converted_ass(self, columns, body):
        values = {'Layer': '0', 'Marked': 'Marked=0', 'Start': '0:00:00.00',
                  'End': '0:00:02.00', 'Style': 'Default', 'Name': '',
                  'MarginL': '0', 'MarginR': '0', 'MarginV': '0', 'Effect': ''}
        row = [values.get(name, '') for name in columns]
        row[-1] = body
        return ('\ufeff[Script Info]\r\nScriptType: v4.00+\r\n'
                '; untouched header\r\\Nmarker\r\n[Events]\r\nFormat: ' + ', '.join(columns) +
                '\r\nDialogue: ' + ','.join(row) + '\r\n').encode()

    def test_plain_source_repair_uses_actual_five_nine_and_ten_field_formats(self):
        for columns in (['Layer', 'Start', 'End', 'Style', 'Text'],
                        ['Layer', 'Start', 'End', 'Style', 'MarginL', 'MarginR', 'MarginV', 'Effect', 'Text'],
                        ['Layer', 'Start', 'End', 'Style', 'Name', 'MarginL', 'MarginR', 'MarginV', 'Effect', 'Text']):
            with self.subTest(columns=len(columns)):
                body = 'café á ♪ {\\c&H00FFFF&}yellow, text\r\\Nsecond line{\\c}'
                data = self.converted_ass(columns, body)
                expected = self.converted_ass(columns, body.replace('\r\\N', '\\N'))
                clean = subtitle_style.clean_plain_ass(data, {'Codec': 'subrip'})
                self.assertEqual(clean, expected)
                self.assertEqual(subtitle_style.clean_plain_ass(clean, {'Codec': 'subrip'}), clean)
                self.assertTrue(clean.startswith(b'\xef\xbb\xbf'))

    def test_repair_does_not_strip_other_unicode_or_noncaption_separators(self):
        body = 'plain\rX\t\ufeff\u200b\u200c\u200d\u200f\u266a\\nsoft\r\\nsoft-CR\r\\Nhard'
        data = self.converted_ass(['Layer', 'Start', 'End', 'Style', 'Text'], body)
        expected = self.converted_ass(['Layer', 'Start', 'End', 'Style', 'Text'], body.replace('\r\\N', '\\N').replace('\r\\n', '\\n'))
        self.assertEqual(subtitle_style.clean_plain_ass(data, {'Codec': 'srt'}), expected)

    def test_authored_and_bitmap_sources_preserve_every_original_byte(self):
        data = self.converted_ass(['Layer', 'Start', 'End', 'Style', 'Text'], 'text\r\\Nline')
        for codec in ('ass', 'ssa', 'ttml', 'dfxp', 'hdmv_pgs_subtitle', 'dvb_subtitle', ''):
            with self.subTest(codec=codec):
                self.assertEqual(subtitle_style.clean_plain_ass(data, {'Codec': codec}), data)
        self.assertEqual(subtitle_style.clean_plain_ass(data, {'Codec': 'subrip', 'IsTextSubtitleStream': False}), data)

    def test_actual_server_time_and_lowercase_softbreak_shape_preserves_unicode_and_break_case(self):
        body = 'synthetic á é ♪ first\r\\nsecond'
        data = self.converted_ass(['Layer', 'Start', 'End', 'Style', 'Text'], body)
        data = data.replace(b'0:00:00.00', b'00:00:00.00').replace(b'0:00:02.00', b'00:00:02.00')
        clean = subtitle_style.clean_plain_ass(data, {'Codec': 'subrip'})
        self.assertEqual(clean, data.replace(b'\r\\n', b'\\n'))
        self.assertIn(b'\\n', clean)
        self.assertNotIn(b'\\N', clean.split(b'Dialogue: ', 1)[1])
        self.assertEqual(subtitle_style.clean_plain_ass(clean, {'Codec': 'subrip'}), clean)

    def test_invalid_event_format_or_timing_is_never_rewritten(self):
        for columns in (['Layer', 'Start', 'End', 'Style', 'Unknown'],
                        ['Layer', 'Start', 'End', 'Text', 'Style'],
                        ['Layer', 'Start', 'End', 'Text', 'Text']):
            data = self.converted_ass(columns, 'text\r\\Nline')
            self.assertEqual(subtitle_style.clean_plain_ass(data, {'Codec': 'subrip'}), data)
        valid = self.converted_ass(['Layer', 'Start', 'End', 'Style', 'Text'], 'text\r\\Nline')
        for data in (valid.replace(b'0:00:00.00', b'not-a-time'),
                     valid.replace(b'Format:', b'; Format:'),
                     valid.replace(b'Dialogue: 0,', b'Dialogue: ')):
            self.assertEqual(subtitle_style.clean_plain_ass(data, {'Codec': 'subrip'}), data)

    def test_download_and_existing_plain_cache_are_repaired_once_without_redownload(self):
        data = self.converted_ass(['Layer', 'Start', 'End', 'Style', 'Text'], 'text\r\\Nline')
        expected = subtitle_style.clean_plain_ass(data, {'Codec': 'subrip'})
        tracks = self.tracks({'Codec': 'subrip', 'IsTextSubtitleStream': True})
        tracks.identity = 'a' * 32
        tracks.client = SimpleNamespace(url='https://fixture.invalid', authorization='fixture')
        tracks.media_source['Id'] = 'fixture'
        with patch.object(jellyfin_tracks, 'data_root', return_value=self.root):
            with patch.object(jellyfin_tracks, 'urlopen', return_value=io.BytesIO(data)):
                target, _ = jellyfin_tracks.Tracks.subtitle_path(tracks, 3)
            self.assertEqual(target.read_bytes(), expected)
            target.write_bytes(data)
            with patch.object(jellyfin_tracks, 'urlopen', side_effect=AssertionError('No redownload')):
                self.assertEqual(jellyfin_tracks.Tracks.subtitle_path(tracks, 3)[0], target)
                self.assertEqual(target.read_bytes(), expected)
                stamp = target.stat().st_mtime_ns
                jellyfin_tracks.Tracks.subtitle_path(tracks, 3)
                self.assertEqual(target.stat().st_mtime_ns, stamp)
            self.assertEqual(list(target.parent.glob('*.pending')), [])

    def test_local_plain_subtitle_extraction_is_repaired(self):
        data = self.converted_ass(['Layer', 'Start', 'End', 'Style', 'Text'], 'text\r\\Nline')
        tracks = self.tracks({'Codec': 'subrip', 'IsTextSubtitleStream': True})
        tracks.identity = 'b' * 32
        tracks.client = SimpleNamespace(url='https://fixture.invalid')
        tracks.media_source['_local_path'] = '/private/fixture.mkv'
        def extract(command, **kwargs):
            Path(command[-1]).write_bytes(data)
            return SimpleNamespace(returncode=0)
        with patch.object(jellyfin_tracks, 'data_root', return_value=self.root), patch('subprocess.run', side_effect=extract):
            target, _ = jellyfin_tracks.Tracks.subtitle_path(tracks, 3)
        self.assertEqual(target.read_bytes(), subtitle_style.clean_plain_ass(data, {'Codec': 'subrip'}))


if __name__ == '__main__':
    unittest.main()
