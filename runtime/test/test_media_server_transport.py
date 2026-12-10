"""Real synthetic MPEG-TS through the Plex/Emby library playback adapters.

Only loopback fixtures, private temporary state, and this test's FFmpeg children
are used. No firmware, real media server, mounts, or device playback is touched.
"""
import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
from http.server import ThreadingHTTPServer

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from plex_client import PlexClient
from test_plex_client import Handler as PlexHandler,MOVIE,TOKEN


EMBY_TOKEN='fixture-emby-transport-token'


class MediaHandler(PlexHandler):
    def do_HEAD(self):self.serve_media(head=True)

    def do_GET(self):
        parsed=urlsplit(self.path)
        if parsed.path in ('/library/parts/9/1/file.mkv','/emby/Videos/42/stream'):
            return self.serve_media()
        if parsed.path=='/emby/Items/42/PlaybackInfo':
            self.server.calls.append((parsed.path,parse_qs(parsed.query),dict(self.headers)))
            if EMBY_TOKEN not in self.headers.get('Authorization','') and self.headers.get('X-Emby-Token')!=EMBY_TOKEN:
                self.send_error(401);return
            return self.reply(dict(MediaSources=[dict(Id='9',Path='fixture.ts',Container='ts',RunTimeTicks=30000000,
                Size=len(self.server.media),Bitrate=500000,SupportsTranscoding=False,
                MediaStreams=[dict(Type='Video',Index=0,Codec='mpeg2video',Width=160,Height=90),
                              dict(Type='Audio',Index=1,Codec='aac',Language='eng',Channels=1,IsDefault=True)])]))
        return super().do_GET()

    def serve_media(self,head=False):
        parsed=urlsplit(self.path);query=parse_qs(parsed.query);self.server.calls.append((parsed.path,query,dict(self.headers)))
        plex=parsed.path=='/library/parts/9/1/file.mkv';emby=parsed.path=='/emby/Videos/42/stream'
        if not plex and not emby:self.send_error(404);return
        if plex and self.headers.get('X-Plex-Token')!=TOKEN and query.get('X-Plex-Token')!=[TOKEN]:self.send_error(401);return
        if emby and EMBY_TOKEN not in self.headers.get('Authorization','') and self.headers.get('X-Emby-Token')!=EMBY_TOKEN:self.send_error(401);return
        data=self.server.media;first=0;last=len(data)-1;range_header=self.headers.get('Range');status=200
        if range_header:
            match=re.fullmatch(r'bytes=([0-9]+)-([0-9]*)',range_header)
            if not match:self.send_error(416);return
            first=int(match[1]);last=min(last,int(match[2])) if match[2] else last;status=206
            if first>last:self.send_response(416);self.send_header('Content-Range','bytes */'+str(len(data)));self.end_headers();return
        self.send_response(status);self.send_header('Accept-Ranges','bytes');self.send_header('Content-Type','video/mp2t')
        self.send_header('Content-Length',str(last-first+1))
        if status==206:self.send_header('Content-Range',f'bytes {first}-{last}/{len(data)}')
        self.end_headers()
        if not head:
            try:self.wfile.write(data[first:last+1])
            except (OSError,BrokenPipeError):pass


class MediaTransportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ffmpeg=shutil.which('ffmpeg');cls.ffprobe=shutil.which('ffprobe')
        if not cls.ffmpeg or not cls.ffprobe:raise RuntimeError('These transport integration checks require FFmpeg and ffprobe')
        cls.temp=tempfile.TemporaryDirectory(prefix='mipsdvr-media-transport-');cls.root=Path(cls.temp.name)
        fixture=cls.root/'synthetic.ts'
        result=subprocess.run([cls.ffmpeg,'-v','error','-nostdin','-f','lavfi','-i','testsrc2=size=160x90:rate=30',
            '-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','3','-c:v','mpeg2video','-g','15','-b:v','150k',
            '-pix_fmt','yuv420p','-c:a','aac','-b:a','48k','-f','mpegts','-y',str(fixture)],stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=20)
        if result.returncode:raise RuntimeError('Synthetic video fixture generation failed')
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),MediaHandler);cls.server.media=fixture.read_bytes();cls.server.calls=[];cls.server.movies={42:copy.deepcopy(MOVIE)};cls.server.multipage=False
        movie=cls.server.movies[42];movie['duration']=3000;movie['Media'][0].update(container='ts',duration=3000,bitrate=500)
        part=movie['Media'][0]['Part'][0];part.update(size=len(cls.server.media));part['Stream']=part['Stream'][:2];part['Stream'][0].update(codec='mpeg2video',width=160,height=90);part['Stream'][1]['channels']=1
        cls.worker=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.worker.start();cls.url='http://127.0.0.1:'+str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.worker.join();cls.temp.cleanup()

    def transport(self,client,identity):
        from jellyfin_media import LibraryStream
        self.server.calls=[];stream=None;expired=threading.Event();timer=None
        with patch.dict(os.environ,{'OPENTE3_TRANSLATION_DATA':str(self.root),'OPENTE3_TRANSPORT_STATUS_DIR':str(self.root)}),patch('jellyfin_downloads.STORAGE_STATE',self.root/'no-external-storage.json'):
            try:
                stream=LibraryStream(client,identity,self.ffmpeg,native_controls=False)
                def stop():expired.set();stream._kill()
                timer=threading.Timer(18,stop);timer.start();output=bytearray()
                while len(output)<8<<20:
                    block=stream.read()
                    if not block:break
                    output.extend(block)
                self.assertFalse(expired.is_set(),'library playback exceeded its fixture deadline')
                self.assertGreater(len(output),188*10);self.assertLess(len(output),8<<20)
                self.assertTrue(all(output[index]==0x47 for index in range(0,min(len(output),188*100),188)),'real output lost MPEG-TS packet synchronization')
                self.assertFalse(getattr(stream,'read_timed_out',False));self.assertEqual(stream.process.wait(timeout=3),0)
            finally:
                if timer:timer.cancel()
                if stream:stream.close()
        result=subprocess.run([self.ffprobe,'-v','error','-show_entries','stream=codec_name,codec_type','-of','json','pipe:0'],input=bytes(output),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=10)
        self.assertEqual(result.returncode,0);tracks=json.loads(result.stdout)['streams']
        self.assertIn(('video','mpeg2video'),[(row['codec_type'],row['codec_name']) for row in tracks])
        self.assertIn(('audio','aac'),[(row['codec_type'],row['codec_name']) for row in tracks])
        return self.server.calls

    def test_plex_native_part_range_remuxes_actual_picture_and_sound(self):
        client=PlexClient(self.url,TOKEN);calls=self.transport(client,client.encode_id(42))
        media=[row for row in calls if row[0]=='/library/parts/9/1/file.mkv'];self.assertTrue(media)
        self.assertTrue(any(row[2].get('Range') for row in media));self.assertTrue(all(row[1].get('X-Plex-Token')==[TOKEN] or row[2].get('X-Plex-Token')==TOKEN for row in media))
        self.assertFalse(any(row[0].startswith(('/Videos/','/Items/')) for row in calls),'Plex received a Jellyfin media route')

    def test_emby_native_numeric_item_range_remuxes_actual_picture_and_sound(self):
        from emby_client import EmbyClient
        client=EmbyClient(self.url,EMBY_TOKEN,'fixture-emby-user');calls=self.transport(client,client.normal_id('42'))
        media=[row for row in calls if row[0]=='/emby/Videos/42/stream'];self.assertTrue(media)
        self.assertTrue(any(row[2].get('Range') for row in media));self.assertTrue(all(EMBY_TOKEN in row[2].get('Authorization','') or row[2].get('X-Emby-Token')==EMBY_TOKEN for row in media))
        self.assertFalse(any('eb'+client.id_namespace in row[0] for row in calls),'Emby received the application UUID instead of its numeric ID')


if __name__=='__main__':unittest.main()
