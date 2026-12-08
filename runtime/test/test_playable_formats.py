"""Only pictures and sound the original player accepts are sent unchanged."""
import http.server,shutil,subprocess,tempfile,threading,types,unittest,unittest.mock
from pathlib import Path
import jellyfin_media as media
import playable_formats as formats

def source(video,*audio,**more):
    rows=[{'Type':'Video','Index':0,'Codec':video,'Height':1080,'Width':1920}]+[{'Type':'Audio','Index':n+1,'Codec':a} for n,a in enumerate(audio)]
    return {'Id':'a'*32,'MediaStreams':rows,**more}

class Rules(unittest.TestCase):
    def test_accepted_pictures_are_not_touched(self):
        for codec in ('h264','mpeg2video','H264',None):self.assertFalse(formats.needs_video(source(codec)),codec)
        for codec in ('mpeg4','msmpeg4v3','hevc','vc1','av1','vp9'):self.assertTrue(formats.needs_video(source(codec)),codec)
    def test_cover_art_is_not_the_film(self):
        item=source('h264');item['MediaStreams'].insert(0,{'Type':'Video','Codec':'mjpeg'});self.assertFalse(formats.needs_video(item))
    def test_only_unsupported_sound_is_converted(self):
        self.assertEqual(formats.audio_options(source('h264','ac3','aac','mp2','mp3')),['-c:a','copy'])
        options=formats.audio_options(source('h264','ac3','dts'));self.assertEqual(options[2:4],['-c:a:1','aac']);self.assertNotIn('-c:a:0',options)
    def test_eac3_is_converted(self):self.assertIn('-c:a:0',formats.audio_options(source('h264','eac3')))
    def test_menu_lists_the_delivered_sound(self):
        original=source('h264','dts','ac3');rows=formats.delivered(original)['MediaStreams']
        self.assertEqual([r['Codec'] for r in rows],['h264','aac','ac3']);self.assertEqual(original['MediaStreams'][1]['Codec'],'dts')
    def languages(self,*names,**more):
        item=source('h264',*['ac3']*len(names),**more)
        for row,name in zip(item['MediaStreams'][1:],names):row['Language'],_,row['Title']=name.partition(' ')
        return formats.prefer_english(item)
    def test_english_sound_is_first(self):
        item=self.languages('cat','ces','eng commentary','eng','fra',DefaultAudioStreamIndex=1)
        self.assertEqual(item['DefaultAudioStreamIndex'],4);self.assertEqual(formats.audio_mapping(item)[:2],['-map','0:4?'])
        self.assertEqual([r['Language'] for r in formats.delivered(item)['MediaStreams'] if r['Type']=='Audio'][0],'eng')
    def test_file_order_is_kept_when_it_is_already_right(self):
        for names in (('eng','fra'),('jpn',),('','')):self.assertEqual(formats.audio_mapping(self.languages(*names)),['-map','0:a?'])
        self.assertEqual(formats.audio_mapping(self.languages('fra','jpn',DefaultAudioStreamIndex=2))[:2],['-map','0:2?'])
    def test_dozens_of_languages_are_not_all_converted(self):
        item=self.languages(*['cat']+['deu']*20+['eng'],DefaultAudioStreamIndex=1)
        self.assertEqual(len(formats.chosen_audio(item,16)[0]),6);self.assertEqual(len(formats.chosen_audio(item,2)[0]),2);self.assertEqual(formats.chosen_audio(item,2)[0][0]['Language'],'eng')
    def test_foreign_subtitles_do_not_start_by_themselves(self):
        for language,expected in (('ces',-1),('eng',9),(None,9)):
            item=source('h264','ac3',DefaultSubtitleStreamIndex=9);item['MediaStreams'].append({'Type':'Subtitle','Index':9,'Language':language})
            self.assertEqual(formats.prefer_english(item)['DefaultSubtitleStreamIndex'],expected)
    def test_conversion_keeps_the_film_rate(self):
        def rate(**values):
            item=source('h264');item['MediaStreams'][0].update(values);return formats.conversion_rate(item)
        self.assertEqual([rate(RealFrameRate=47.95205),rate(AverageFrameRate=23.976025,RealFrameRate=23.976025),rate(RealFrameRate=25),rate(RealFrameRate=50),rate(RealFrameRate=59.94),rate(),rate(RealFrameRate=90000)],
            [23.976,23.976,25,25,29.97,30,30])
    def test_only_a_dvd_is_examined_at_length(self):
        self.assertEqual(formats.converted_input(source('hevc'))[-1],'1500000');self.assertEqual(formats.converted_input(source('mpeg2video',IsoType='Dvd'))[-1],'30000000')
    def test_where_to_convert(self):
        film=source('hevc');self.assertFalse(formats.server_should_convert(film,16));self.assertTrue(formats.server_should_convert(film,2))
        film['MediaStreams'][0]['VideoRange']='HDR';self.assertTrue(formats.server_should_convert(film,16))
        big=source('hevc');big['MediaStreams'][0].update(Height=2160,Width=3840);self.assertTrue(formats.server_should_convert(big,16))
        big['SupportsTranscoding']=False;self.assertFalse(formats.server_should_convert(big,16));self.assertFalse(formats.server_should_convert(source('h264'),2))
    def test_dvd_is_not_cut_at_its_menu_length(self):
        dvd=dict(IsoType='Dvd',Size=4_600_000_000,RunTimeTicks=1_500_000_000);self.assertGreater(formats.dvd_duration_ms(dvd),110*60_000)
        dvd['RunTimeTicks']=72_660_000_000;self.assertEqual(formats.dvd_duration_ms(dvd),7_266_000)
        self.assertEqual(formats.dvd_duration_ms(dict(Size=10**11,RunTimeTicks=600_000_000)),60_000)
    def test_failed_server_conversion_is_tried_here_once(self):
        media._conversion_failures.clear();media._direct_failures.clear()
        stream=types.SimpleNamespace(conversion=('server','item'),converting_disc=False)
        self.assertTrue(media.try_another_way(stream));self.assertIn(('server','item'),media._conversion_failures)
        stream.converting_disc=True;self.assertFalse(media.try_another_way(stream))
        self.assertFalse(media.try_another_way(None));self.assertFalse(media.try_another_way(types.SimpleNamespace()))

@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg')
class RealFiles(unittest.TestCase):
    """Real small files through the production LibraryStream."""
    def play(self,name,codec,sound,arguments):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/name
            self.enterContext(unittest.mock.patch.dict(formats.os.environ,OPENTE3_TRANSPORT_STATUS_DIR=folder))
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc=s=640x360:r=25:d=3','-f','lavfi','-i','sine=d=3:r=48000',*arguments,'-y',str(path)],check=True)
            item=source(codec,sound,Container=path.suffix[1:],Size=path.stat().st_size,RunTimeTicks=30_000_000)
            data=path.read_bytes()
            class Handler(http.server.BaseHTTPRequestHandler):
                def log_message(self,*_):pass
                def do_GET(self):
                    first=int((self.headers.get('Range') or 'bytes=0-').split('=')[1].split('-')[0]);part=data[first:]
                    self.send_response(206 if self.headers.get('Range') else 200);self.send_header('Content-Length',str(len(part)));self.send_header('Accept-Ranges','bytes')
                    self.send_header('Content-Range',f'bytes {first}-{len(data)-1}/{len(data)}');self.end_headers()
                    try:self.wfile.write(part)
                    except OSError:pass
            server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
            client=types.SimpleNamespace(url=f'http://127.0.0.1:{server.server_port}',authorization='test',user_id='u',get=lambda *a,**k:{'MediaSources':[item]})
            with unittest.mock.patch.object(formats.os,'cpu_count',return_value=8):stream=media.LibraryStream(client,'b'*32,shutil.which('ffmpeg'),native_controls=False)
            output=b''
            try:
                while block:=stream.read():output+=block
            finally:stream.close();server.shutdown();server.server_close()
            result=subprocess.run(['ffprobe','-v','error','-f','mpegts','-show_entries','stream=codec_name','-of','csv=p=0','-'],input=output,capture_output=True).stdout.decode().split()
            return list(dict.fromkeys(result))
    def test_divx_avi(self):self.assertEqual(self.play('a.avi','mpeg4','mp3',['-c:v','mpeg4','-c:a','libmp3lame']),['h264','mp3'])
    def test_hevc_flac_mkv(self):self.assertEqual(self.play('a.mkv','hevc','flac',['-c:v','libx265','-x265-params','log-level=none','-c:a','flac']),['h264','aac'])
    def test_h264_ac3_is_unchanged(self):self.assertEqual(self.play('a.mkv','h264','ac3',['-c:v','libx264','-c:a','ac3']),['h264','ac3'])
    def test_vorbis_sound(self):self.assertEqual(self.play('b.mkv','h264','vorbis',['-c:v','libx264','-c:a','libvorbis']),['h264','aac'])

if __name__=='__main__':
    unittest.main()
