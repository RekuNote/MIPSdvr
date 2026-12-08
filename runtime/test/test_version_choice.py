"""Version names, order and slow-server playback for On Demand films."""
import http.server,threading,time,types,unittest
from unittest import mock
import jellyfin_media as media
from jellyfin_versions import best_first,length,version_info

def film(minutes,size,container='ts',**source):
    return {'Type':'Movie','Name':'Film','MediaSources':[{'Id':'a'*32,'Size':size,'Container':container,
        'RunTimeTicks':int(minutes*600_000_000) or None,**source}]}
DISC=film(102,40_500_000_000,VideoType='Iso',IsoType='BluRay')
FILE=film(102,9_900_000_000,'mkv')
PIECE=film(24,3_500_000_000)
LOOP=film(10/60,5_600_000)
UNKNOWN=film(0,5_100_000_000,'m2ts')

class Names(unittest.TestCase):
    def test_length_type_and_size_come_first(self):
        self.assertEqual([version_info(i)['subtitle'] for i in (DISC,FILE,PIECE,LOOP,UNKNOWN)],
            ['Version: 1h 42m / Blu-ray / 40.5 GB','Version: 1h 42m / MKV / 9.9 GB','Version: 24m / TS / 3.5 GB',
             'Version: 10s / TS / 5.6 MB','Version: M2TS / 5.1 GB'])
    def test_lengths(self):
        self.assertEqual([length(s) for s in (0,44,60,1448,3599,3600,6112,7200,36000)],['1s','44s','1m','24m','1h','1h','1h 42m','2h','10h'])
    def test_complete_film_is_first_and_nothing_is_hidden(self):
        self.assertEqual(best_first([PIECE,UNKNOWN,DISC,LOOP,FILE]),[FILE,DISC,PIECE,LOOP,UNKNOWN])
    def test_server_is_named_only_in_a_mixed_list(self):
        from jellyfin_ondemand import OnDemand
        owner=types.SimpleNamespace(items={1:FILE,2:DISC})
        def offer(partner,name):return {'partnerId':partner,'partnerInfo':{'partnerId':partner,'displayName':name}}
        same=[offer('p','One'),offer('p','One')];self.assertIs(OnDemand.name_servers(owner,same,[1,2]),same)
        mixed=OnDemand.name_servers(owner,[offer('p','One'),offer('q','Two (UK)')],[1,2])
        self.assertEqual(mixed[1]['subtitle'],'Version: 1h 42m / Blu-ray / 40.5 GB / on Two (UK)')

class Link(unittest.TestCase):
    def setUp(self):
        media._link_rates.clear();case=self;self.delay=0;self.status=206;self.requests=0
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_GET(self):
                case.requests+=1;self.send_response(case.status);self.end_headers()
                if case.status!=206:return
                try:
                    for _ in range(media.LINK_PROBE_BYTES>>16):self.wfile.write(bytes(65536));time.sleep(case.delay)
                except OSError:pass
        self.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.client=types.SimpleNamespace(url=f'http://127.0.0.1:{self.server.server_port}',authorization='test')
    def tearDown(self):self.server.shutdown();self.server.server_close()
    def check(self,item,identity='b'*32):return media.too_fast_for_link(self.client,identity,item['MediaSources'][0])
    def test_fast_server_keeps_the_original_file(self):self.assertFalse(self.check(DISC))
    def test_slow_server_converts_and_is_measured_once(self):
        self.delay=.06
        with mock.patch.object(media,'LINK_PROBE_SECONDS',1):
            self.assertTrue(self.check(DISC));self.assertTrue(self.check(DISC))
        self.assertEqual(self.requests,1)
    def test_small_file_is_never_measured(self):
        self.assertFalse(self.check(film(100,1_500_000_000)));self.assertEqual(self.requests,0)
    def test_refusal_is_not_called_slow(self):
        self.status=403;self.assertFalse(self.check(DISC))
    def test_server_that_cannot_convert_is_left_alone(self):
        self.assertFalse(self.check(film(102,40_500_000_000,SupportsTranscoding=False)));self.assertEqual(self.requests,0)

    def test_one_slow_result_settles_the_next_film(self):
        media._link_rates[self.client.url]=(time.monotonic()+60,10_000_000)
        self.assertTrue(self.check(DISC));self.assertEqual(self.requests,0)
        self.assertFalse(self.check(FILE));self.assertEqual(self.requests,1)

class Buffer(unittest.TestCase):
    def serve(self,body):
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_GET(self):
                try:body(self)
                except OSError:pass
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        from read_ahead import ReadAhead
        reader=ReadAhead(f'http://127.0.0.1:{server.server_port}/','test',5,capacity=1<<20);reader.open();self.addCleanup(reader.close);return reader
    def test_film_is_complete_and_in_order_past_the_capacity(self):
        data=bytes(range(256))*16384
        def body(h):h.send_response(200);h.send_header('Content-Length',str(len(data)));h.end_headers();h.wfile.write(data)
        reader=self.serve(body);time.sleep(.3);self.assertLessEqual(reader.held,(1<<20)+65536)
        got=b''
        while block:=reader.stdout.read(65536):got+=block
        self.assertEqual(got,data);self.assertTrue(reader.clean_eof)
    def test_a_server_pause_is_covered(self):
        gate=threading.Event()
        def body(h):h.send_response(200);h.end_headers();h.wfile.write(bytes(600_000));gate.wait(5)
        reader=self.serve(body);time.sleep(.3);started=time.monotonic();count=0
        while count<600_000:count+=len(reader.stdout.read(65536))
        self.assertLess(time.monotonic()-started,1);gate.set()
    def test_a_refusal_is_not_a_finished_film(self):
        reader=self.serve(lambda h:h.send_error(500));self.assertEqual(reader.stdout.read(10),b'')
        for thread in reader.threads:thread.join(2)
        self.assertFalse(reader.clean_eof)
    def test_stopping_hangs_up_on_the_server(self):
        gone=threading.Event()
        def body(h):
            h.send_response(200);h.end_headers()
            try:
                while True:h.wfile.write(bytes(65536))
            finally:gone.set()
        reader=self.serve(body);reader.stdout.read(10);reader.close();self.assertTrue(gone.wait(3))
        for thread in reader.threads:thread.join(3);self.assertFalse(thread.is_alive())

class Converted(unittest.TestCase):
    def test_picture_subtitles_are_drawn_by_the_server(self):
        stream=media.LibraryStream.__new__(media.LibraryStream)
        for text,expected in ((False,True),(True,False)):
            chosen={'Index':5};stream.tracks=types.SimpleNamespace(selected_stream=lambda:chosen,text_stream=lambda s:text)
            query=stream.converted_tracks({'MediaStreams':[{'Type':'Audio','Index':2}],'DefaultAudioStreamIndex':2})
            self.assertEqual(query['audioStreamIndex'],2);self.assertEqual('subtitleStreamIndex' in query,expected)
            self.assertEqual(stream.server_subtitle,expected)
        stream.process=None;stream.source=None;stream.disc_reader=None

if __name__=='__main__':unittest.main()
