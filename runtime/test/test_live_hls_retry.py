"""Real FFmpeg HLS recovery: retain segment order and bound failed-open retry."""
from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock,patch
from urllib.parse import urlsplit

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'tools'))
import jellyfin_media


def native_command(path,realtime=True):
    """Capture the production LiveStream launch without a backend/process."""
    source={'Path':path,'MediaStreams':[{'Type':'Video','Codec':'mpeg2video'}]}
    client=MagicMock(url='http://127.0.0.1:1',authorization='fixture',user_id='fixture')
    process=MagicMock();process.stderr=io.BytesIO();process.poll.return_value=0
    with patch.object(jellyfin_media,'live_media_source',return_value=source),\
         patch('hls_manifest.selected_manifest',return_value=None),\
         patch('media_process.owned_command',side_effect=lambda args:args),\
         patch.object(jellyfin_media.subprocess,'Popen',return_value=process) as spawn:
        stream=jellyfin_media.LiveStream(client,'fixture','ffmpeg',realtime=realtime)
        stream.progress_thread.join(timeout=2);command=spawn.call_args.args[0]
        stream.close()
    return command


@contextmanager
def serve(folder,failures):
    counts=Counter();lock=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            name=Path(urlsplit(self.path).path).name
            with lock:counts[name]+=1;attempt=counts[name]
            if name=='part1.ts' and attempt<=failures:
                self.send_response(503);self.send_header('Content-Length','0')
                self.send_header('Connection','close');self.end_headers();return
            path=folder/name
            if not path.is_file():self.send_error(404);return
            data=path.read_bytes();begin=0
            value=self.headers.get('Range','')
            if value.startswith('bytes='):
                try:begin=int(value[6:].split('-',1)[0])
                except ValueError:self.send_error(400);return
            if begin>=len(data):self.send_error(416);return
            self.send_response(206 if value else 200)
            if value:self.send_header('Content-Range',f'bytes {begin}-{len(data)-1}/{len(data)}')
            self.send_header('Content-Length',str(len(data)-begin));self.send_header('Accept-Ranges','bytes')
            self.send_header('Connection','close');self.end_headers();self.wfile.write(data[begin:])
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:yield f'http://127.0.0.1:{server.server_port}/playlist.m3u8',counts
    finally:server.shutdown();server.server_close();thread.join(timeout=2)


class NativeLiveHlsRetry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ffmpeg=shutil.which('ffmpeg')
        if not cls.ffmpeg:raise AssertionError('FFmpeg required for the segment recovery fixture')
        cls.folder=tempfile.TemporaryDirectory(prefix='mipsdvr-hls-retry-')
        cls.root=Path(cls.folder.name)
        result=subprocess.run([cls.ffmpeg,'-hide_banner','-loglevel','error','-nostdin',
            '-f','lavfi','-i','testsrc2=size=96x64:rate=10:duration=4',
            '-c:v','mpeg2video','-g','10','-bf','0','-sc_threshold','1000000000',
            '-f','hls','-hls_time','1','-hls_list_size','0','-hls_playlist_type','vod',
            '-hls_segment_filename',str(cls.root/'part%d.ts'),str(cls.root/'playlist.m3u8')],
            stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=15)
        if result.returncode:raise AssertionError('Could not generate the local synthetic HLS fixture')

    @classmethod
    def tearDownClass(cls):cls.folder.cleanup()

    def transport(self,failures,retry):
        with serve(self.root,failures) as (url,counts):
            command=native_command(url)
            command[0]=self.ffmpeg
            if not retry:
                at=command.index('-seg_max_retry');del command[at:at+2]
            result=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
            self.assertEqual(result.returncode,0,'Local HLS transport failed')
            data=result.stdout;requests=dict(counts)
        # Frame hashes test actual decoded pictures, not just monotonic PTS
        # or a command-line flag. Neither raw stderr nor media is persisted.
        decoded=subprocess.run([self.ffmpeg,'-hide_banner','-loglevel','error','-nostdin',
            '-f','mpegts','-i','pipe:0','-map','0:v:0','-f','framemd5','pipe:1'],
            input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
        self.assertEqual(decoded.returncode,0,'Synthetic transport could not decode')
        frames=[line.rsplit(',',1)[-1].strip() for line in decoded.stdout.decode().splitlines()
                if line and not line.startswith('#')]
        return frames,requests

    def test_retry_recovers_the_unopened_segment_without_lost_or_replayed_pictures(self):
        healthy,_=self.transport(0,True)
        skipped,old_requests=self.transport(1,False)
        recovered,new_requests=self.transport(1,True)
        self.assertEqual(len(healthy),40)
        self.assertEqual(len(skipped),30)
        self.assertEqual(old_requests['part1.ts'],1)
        self.assertEqual(new_requests['part1.ts'],2)
        self.assertEqual(recovered,healthy)

    def test_permanent_segment_failure_is_bounded_and_reaches_later_content(self):
        healthy,_=self.transport(0,True)
        partial,requests=self.transport(100,True)
        self.assertEqual(requests['part1.ts'],2)
        self.assertEqual(len(partial),30)
        self.assertEqual(partial[-10:],healthy[-10:])

    def test_only_native_realtime_hls_gets_a_segment_retry(self):
        native=native_command('http://127.0.0.1/channel.m3u8')
        self.assertEqual(native[native.index('-seg_max_retry')+1],'1')
        self.assertNotIn('-reconnect_at_eof',native)
        self.assertNotIn('-reconnect_streamed',native)
        self.assertNotIn('-seg_max_retry',native_command('http://127.0.0.1/channel.m3u8',False))
        self.assertNotIn('-seg_max_retry',native_command('http://127.0.0.1/channel.ts'))


if __name__=='__main__':unittest.main()
