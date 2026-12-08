"""The player's second opening is answered from memory and keeps seeking possible."""
import http.server,os,threading,time,types,unittest,urllib.request
import jellyfin_media as media
from read_ahead import BufferedFile,ReadAhead

DATA=bytes(range(251))*12000


class Source(unittest.TestCase):
    def setUp(self):
        case=self;self.asked=[];self.gate=threading.Event();self.gate.set()
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_GET(self):
                header=self.headers.get('Range');case.asked.append(header);first=int(header.split('=')[1].split('-')[0]) if header else 0
                self.send_response(206 if header else 200);self.send_header('Content-Length',str(len(DATA)-first))
                if header:self.send_header('Content-Range',f'bytes {first}-{len(DATA)-1}/{len(DATA)}')
                self.end_headers()
                try:self.wfile.write(DATA[first:first+400_000]);case.gate.wait(5);self.wfile.write(DATA[first+400_000:])
                except OSError:pass
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown);self.url=f'http://127.0.0.1:{server.server_port}/film'
    def everything(self,pipe):
        data=b''
        while block:=pipe.read(65536):data+=block
        return data
    def test_converted_film_starts_again_without_asking_the_server(self):
        film=ReadAhead(self.url,'x',5);film.open();self.addCleanup(film.close);old=film.stdout
        head=b''
        while len(head)<300_000:head+=old.read(65536)
        self.assertTrue(film.again());self.assertIsNot(film.stdout,old);self.assertEqual(self.everything(film.stdout),DATA);self.assertEqual(len(self.asked),1)
        for thread in film.threads[-1:]:thread.join(3)
        self.assertTrue(film.clean_eof)
    def test_first_reader_does_not_see_an_end(self):
        film=ReadAhead(self.url,'x',5);film.open();old=film.stdout;old.read(1000);film.again();ended=threading.Event()
        def drain():
            while old.read(65536):pass
            ended.set()
        threading.Thread(target=drain,daemon=True).start();self.assertFalse(ended.wait(.6));film.close();self.assertTrue(ended.wait(3))
    def test_beginning_is_not_kept_for_the_whole_film(self):
        film=ReadAhead(self.url,'x',5);film.started-=60;film.open();self.addCleanup(film.close);film.stdout.read(65536);time.sleep(.3);self.assertFalse(film.again())
    def test_original_file_repeats_from_memory_then_continues(self):
        self.gate.clear();film=BufferedFile(self.url,'x');self.addCleanup(film.close)
        def ask():return urllib.request.urlopen(urllib.request.Request(film.address,headers={'Range':'bytes=0-'}),timeout=5)
        one=ask();first=b''
        while len(first)<400_000:first+=one.read(50_000)
        self.assertTrue(film.again());two=ask();self.assertEqual(two.headers['Content-Range'],f'bytes 0-{len(DATA)-1}/{len(DATA)}')
        self.assertEqual(two.read(350_000),DATA[:350_000]);self.gate.set();self.assertEqual(two.read(),DATA[350_000:]);self.assertEqual(self.asked,['bytes=0-','bytes=400000-'])
        one.close();two.close()


class Index(Source):
    def test_jumps_read_the_index_from_memory(self):
        film=BufferedFile(self.url,'x');self.addCleanup(film.close);film.RANGE_BYTES=200_000
        def ask(first,size):
            with urllib.request.urlopen(urllib.request.Request(film.address,headers={'Range':f'bytes={first}-'}),timeout=5) as reply:return reply.read(size)
        ask(0,1000);time.sleep(.3);end=len(DATA)-2000;self.assertEqual(ask(end,2000),DATA[end:]);self.asked.clear()
        for _ in range(3):self.assertEqual(ask(0,1000),DATA[:1000]);self.assertEqual(ask(end,2000),DATA[end:])
        film.started-=100;self.assertEqual(ask(end,2000),DATA[end:]);self.assertNotIn(f'bytes={end}-',self.asked);self.assertNotIn('bytes=0-',self.asked)


class Jump(unittest.TestCase):
    KEY='c'*32
    def film(self,**more):
        stream=types.SimpleNamespace(like=('sources',False),file_buffer=None,duration_ms=6_000_000);stream.__dict__.update(more);return stream
    def gateway(self):
        gateway=media.MediaGateway.__new__(media.MediaGateway);gateway.lock=threading.Lock();return gateway
    def test_open_film_needs_no_new_questions(self):
        gateway=self.gateway();self.assertIsNone(gateway.same_film(self.KEY));gateway.film_opened(self.KEY,self.film());self.assertEqual(gateway.same_film(self.KEY)['duration'],6_000_000)
        self.assertIsNone(gateway.same_film('d'*32));gateway.film['used']-=gateway.FILM_SECONDS+1;self.assertIsNone(gateway.same_film(self.KEY))
    def test_shared_file_closes_with_its_last_user(self):
        data=BufferedFile('http://127.0.0.1:9/none','x');gateway=self.gateway();gateway.film_opened(self.KEY,self.film(file_buffer=data));gateway.film_opened(self.KEY,self.film(file_buffer=data))
        data.close();self.assertFalse(data.closed);gateway.film_opened('d'*32,self.film());self.assertTrue(data.closed)
    def test_disc_without_shared_settings_opens_normally(self):
        gateway=self.gateway();gateway.film_opened(self.KEY,self.film(like=None));self.assertIsNone(gateway.same_film(self.KEY))


class Gateway(unittest.TestCase):
    KEY='c'*32
    def gateway(self,stream):
        gateway=media.MediaGateway.__new__(media.MediaGateway);gateway.lock=threading.Lock();gateway.opened(self.KEY,0,object(),stream);return gateway
    def stream(self,**more):
        stream=media.LibraryStream.__new__(media.LibraryStream);stream.process=stream.source=None;stream.disc_reader=None;stream.file_buffer='data';stream.like=('sources',False)
        stream.tracks=types.SimpleNamespace(choice=1,current_choice=lambda:1);stream.__dict__.update(more);return stream
    def test_data_moves_to_the_second_request_once(self):
        stream=self.stream();gateway=self.gateway(stream);self.assertEqual(gateway.second_opening(self.KEY,'bytes=0-'),(('sources',False),'data'))
        self.assertIsNone(stream.file_buffer);self.assertIsNone(gateway.second_opening(self.KEY,'bytes=0-'))
    def test_rewind_and_forward_are_ordinary_openings(self):
        gateway=self.gateway(self.stream());self.assertIsNone(gateway.second_opening(self.KEY,'bytes=400000000-'));self.assertIsNotNone(gateway.second_opening(self.KEY,None))
    def test_fast_disc_reader_or_new_subtitles_open_normally(self):
        for change in (dict(like=None),dict(file_buffer=None,disc_reader='disc'),dict(tracks=types.SimpleNamespace(choice=1,current_choice=lambda:2))):
            self.assertIsNone(self.gateway(self.stream(**change)).second_opening(self.KEY,'bytes=0-'))


if __name__=='__main__':unittest.main()
