"""Remote films survive pauses and dropped connections."""
import http.server,re,threading,types,unittest,urllib.error,urllib.request
import jellyfin_media as media
from read_ahead import BufferedFile

DATA=bytes(range(251))*20000

class File(unittest.TestCase):
    def start(self,drop=0,refuse=None):
        case=self;self.ranges=[];self.drops=drop;self.named=[]
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_GET(self):
                case.named.append((self.headers.get('Authorization'),self.headers.get('User-Agent')))
                if refuse:self.send_error(refuse);return
                m=re.fullmatch(r'bytes=(\d+)-(\d*)',self.headers['Range']);a=int(m[1]);b=int(m[2] or len(DATA)-1);case.ranges.append(a);part=DATA[a:b+1]
                self.send_response(206);self.send_header('Content-Length',str(len(part)));self.send_header('Content-Range',f'bytes {a}-{b}/{len(DATA)}');self.send_header('Accept-Ranges','bytes');self.end_headers()
                if case.drops:case.drops-=1;part=part[:700_001]
                try:self.wfile.write(part)
                except OSError:pass
                self.close_connection=True
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        film=BufferedFile(f'http://127.0.0.1:{server.server_port}/film','secret','MIPSdvr/1',5,capacity=1<<20);self.addCleanup(film.close);return film
    def read(self,film,first=0,last=''):
        with urllib.request.urlopen(urllib.request.Request(film.address,headers={'Range':f'bytes={first}-{last}'}),timeout=10) as r:return r.status,r.read()
    def test_whole_file_and_seeking(self):
        film=self.start();self.assertEqual(self.read(film),(206,DATA));self.assertEqual(self.read(film,4_000_000)[1],DATA[4_000_000:])
        self.assertEqual(self.read(film,10,99)[1],DATA[10:100]);self.assertEqual(self.named[0],('secret','MIPSdvr/1'))
    def test_dropped_connection_resumes_at_the_same_byte(self):
        film=self.start(drop=3);self.assertEqual(self.read(film)[1],DATA);self.assertEqual(self.ranges,[0,700_001,1_400_002,2_100_003])
    def test_refusal_is_passed_on(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:self.read(self.start(refuse=403))
        self.assertEqual(caught.exception.code,403);caught.exception.close()
    def test_address_is_private(self):
        film=self.start()
        with self.assertRaises(urllib.error.HTTPError) as caught:urllib.request.urlopen(film.address.rsplit('/',1)[0]+'/film',timeout=5)
        self.assertEqual(caught.exception.code,404);caught.exception.close();self.assertEqual(self.ranges,[])

class OtherWay(unittest.TestCase):
    def setUp(self):media._conversion_failures.clear();media._direct_failures.clear()
    tearDown=setUp
    def test_each_way_is_tried_once(self):
        direct=types.SimpleNamespace(direct=('s','f'));converted=types.SimpleNamespace(conversion=('s','f'),converting_disc=False)
        self.assertTrue(media.try_another_way(direct));self.assertFalse(media.try_another_way(converted))
        self.setUp();self.assertTrue(media.try_another_way(converted));self.assertFalse(media.try_another_way(direct))
        self.assertFalse(media.try_another_way(None))

if __name__=='__main__':unittest.main()
