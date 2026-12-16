"""Use one resolved live source, including when its entry gateway is intermittent."""
from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import hls_manifest
import jellyfin_media


@contextmanager
def gateway(folder, first_status=302):
    counts=Counter()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def do_GET(self):
            counts[self.path]+=1
            if self.path=='/entry.m3u8':
                status=first_status if counts[self.path]==1 else 502
                self.send_response(status)
                if status==302:self.send_header('Location','/media/playlist.m3u8')
                self.send_header('Content-Length','0');self.end_headers();return
            if self.path=='/retry.m3u8' and counts[self.path]==1:
                self.send_response(502);self.send_header('Content-Length','0');self.end_headers();return
            name='playlist.m3u8' if self.path=='/retry.m3u8' else Path(self.path).name
            path=folder/name
            if not path.is_file():self.send_error(404);return
            body=path.read_bytes();self.send_response(200)
            self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.daemon_threads=True
    worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
    try:yield f'http://127.0.0.1:{server.server_port}',counts
    finally:server.shutdown();server.server_close();worker.join(timeout=2)


class RedirectHandoff(unittest.TestCase):
    def test_leaf_callback_keeps_the_first_successful_document_and_final_address(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);body=b'#EXTM3U\n#EXTINF:1,\npart0.ts\n'
            (root/'playlist.m3u8').write_bytes(body)
            with gateway(root) as (base,counts):
                leaf=[]
                self.assertIsNone(hls_manifest.selected_manifest(base+'/entry.m3u8',{},on_media=lambda data,url:leaf.append((data,url))))
                self.assertEqual(leaf,[(body,base+'/media/playlist.m3u8')])
                self.assertEqual(counts['/entry.m3u8'],1)

    def test_one_transient_gateway_failure_is_retried(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'playlist.m3u8').write_text('#EXTM3U\n#EXTINF:1,\npart.ts\n')
            with gateway(root) as (base,counts):
                leaf=[]
                hls_manifest.selected_manifest(base+'/retry.m3u8',{},on_media=lambda *args:leaf.append(args))
                self.assertEqual(counts['/retry.m3u8'],2);self.assertEqual(len(leaf),1)

    def test_permanent_gateway_failure_is_bounded(self):
        with tempfile.TemporaryDirectory() as folder, gateway(Path(folder),502) as (base,counts):
            with self.assertRaises(HTTPError):hls_manifest.selected_manifest(base+'/entry.m3u8',{})
            self.assertEqual(counts['/entry.m3u8'],2)

    def test_permission_failure_is_not_retried(self):
        with tempfile.TemporaryDirectory() as folder, gateway(Path(folder),403) as (base,counts):
            with self.assertRaises(HTTPError):hls_manifest.selected_manifest(base+'/entry.m3u8',{})
            self.assertEqual(counts['/entry.m3u8'],1)

    def test_redirected_external_source_does_not_receive_account_headers_from_ffmpeg(self):
        client=MagicMock(url='http://account:8096',authorization='ACCOUNT_SECRET',user_id='test')
        source={'Path':'http://account:8096/live.m3u8','MediaStreams':[{'Type':'Video','Codec':'mpeg2video'}]}
        process=MagicMock();process.stderr=io.BytesIO();process.poll.return_value=0
        def resolved(url,headers,**options):options['on_media'](b'#EXTM3U\n','http://cdn.invalid/live.m3u8')
        with patch.object(jellyfin_media,'live_media_source',return_value=source),\
             patch.object(hls_manifest,'selected_manifest',side_effect=resolved),\
             patch('media_process.owned_command',side_effect=lambda args:args),\
             patch.object(jellyfin_media.subprocess,'Popen',return_value=process) as spawn:
            stream=jellyfin_media.LiveStream(client,'fixture','ffmpeg',realtime=True)
            stream.progress_thread.join(timeout=2);command=spawn.call_args.args[0];stream.close()
        self.assertEqual(command[command.index('-i')+1],'http://cdn.invalid/live.m3u8')
        self.assertNotIn('ACCOUNT_SECRET',' '.join(command))

    def test_real_ffmpeg_keeps_every_picture_when_entry_gateway_fails_after_resolution(self):
        ffmpeg=shutil.which('ffmpeg')
        if not ffmpeg:self.skipTest('FFmpeg required for actual HLS transport')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            subprocess.run([ffmpeg,'-hide_banner','-loglevel','error','-f','lavfi','-i',
                'testsrc2=size=96x64:rate=10:duration=2','-c:v','mpeg2video','-g','10','-bf','0',
                '-f','hls','-hls_time','1','-hls_list_size','0','-hls_playlist_type','vod',
                '-hls_segment_filename',str(root/'part%d.ts'),str(root/'playlist.m3u8')],
                check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=15)
            with gateway(root) as (base,counts):
                client=MagicMock(url='http://account.invalid',authorization='fixture',user_id='test')
                source={'Path':base+'/entry.m3u8','MediaStreams':[{'Type':'Video','Codec':'mpeg2video'}]}
                with patch.object(jellyfin_media,'live_media_source',return_value=source):
                    stream=jellyfin_media.LiveStream(client,'fixture',ffmpeg,realtime=True)
                    try:
                        data=bytearray()
                        while True:
                            chunk=stream.read()
                            if not chunk:break
                            data.extend(chunk)
                    finally:stream.close()
                self.assertEqual(counts['/entry.m3u8'],1)
            result=subprocess.run([ffmpeg,'-hide_banner','-loglevel','error','-f','mpegts','-i','pipe:0',
                '-map','0:v:0','-f','framemd5','pipe:1'],input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=10)
            frames=[l for l in result.stdout.splitlines() if l and not l.startswith(b'#')]
            self.assertEqual(len(frames),20)


if __name__=='__main__':unittest.main()
