"""Remote Display transport bounds, authentication and owned-child lifetime."""
import hashlib,http.client,io,json,os,stat,struct,sys,tempfile,threading,types,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import desktop_display as display

def jpeg(width=1280,height=720,comment=b''):
    value=b'\xff\xd8'
    if comment:value+=b'\xff\xfe'+struct.pack('>H',len(comment)+2)+comment
    return value+b'\xff\xc0\x00\x0b\x08'+struct.pack('>HH',height,width)+b'\x01\x01\x11\x00\xff\xd9'

def part(value,extra=b''):
    return b'--ffmpeg\r\nContent-type: image/jpeg\r\nContent-length: '+str(len(value)).encode()+b'\r\n'+extra+b'\r\n'+value+b'\r\n'

class Fragmented:
    def __init__(self,value,chunk=3):self.value=value;self.chunk=chunk
    def read(self,count):
        value=self.value[:min(count,self.chunk)];self.value=self.value[len(value):];return value

class Connection:
    def settimeout(self,value):self.timeout=value

class Handler:
    def __init__(self,broken=False):
        self.connection=Connection();self.wfile=io.BytesIO();self.response_started=False;self.status=None;self.headers={}
        if broken:self.wfile.write=lambda value:(_ for _ in ()).throw(BrokenPipeError())
    def send_response(self,status):self.status=status
    def send_header(self,key,value):self.headers[key]=value
    def end_headers(self):self.response_started=True
    def reply(self,status,value):self.status=status;self.error=value;self.response_started=True

class FakeCapture:
    made=0;closed=0
    def __init__(self,*args):type(self).made+=1;self.done=False
    def frames(self):yield jpeg();yield jpeg(comment=b'\xff\xd9')
    def close(self):
        if not self.done:type(self).closed+=1;self.done=True

class DisplayTests(unittest.TestCase):
    def setUp(self):FakeCapture.made=FakeCapture.closed=0
    def manager(self,**kwargs):return display.Display('/fixture',target=lambda data:object(),capture=FakeCapture,**kwargs)
    def test_fragmented_length_delimited_frames_ignore_entropy_marker_bytes(self):
        expected=[jpeg(comment=b'not an end: \xff\xd9'),jpeg(320,240)]
        source=Fragmented(b''.join(map(part,expected)))
        reader=display.MjpegReader(source.read)
        self.assertEqual([reader.frame(),reader.frame()],expected)
    def test_oversized_truncated_and_duplicate_headers_fail_bounded(self):
        values=[b'--ffmpeg\r\nContent-Type: image/jpeg\r\nContent-Length: 2097153\r\n\r\n',
                part(jpeg(),b'Content-Length: 10\r\n'),part(jpeg())[:-5],b'--wrong\r\n',
                b'--ffmpeg\r\n'+b'A'*8193+b'\r\n']
        for value in values:
            with self.subTest(length=len(value)),self.assertRaises(display.DisplayUnavailable):
                display.MjpegReader(Fragmented(value,4096).read).frame()
    def test_invalid_or_excessive_jpeg_dimensions_are_rejected(self):
        for value in (jpeg(1281,720),jpeg(1280,721),jpeg(0,1),b'bad!',b'\xff\xd8\xff\xd9'):
            with self.subTest(value=value[:12]),self.assertRaises(display.DisplayUnavailable):display.jpeg_dimensions(value)
        self.assertEqual(display.jpeg_dimensions(jpeg()),(1280,720))
    def test_capture_command_samples_real_display_at_30_without_audio(self):
        target=types.SimpleNamespace(display=':0.0')
        command=display.command(target,[1920,1080]);self.assertEqual(command[0],'/usr/bin/ffmpeg')
        self.assertEqual(command[command.index('-framerate')+1],'30')
        self.assertEqual(command[command.index('-f')+1],'x11grab')
        self.assertEqual(command[command.index('-video_size')+1],'1920x1080')
        self.assertIn('-an',command);self.assertIn('pipe:1',command)
        self.assertIn('force_original_aspect_ratio=decrease',command[command.index('-vf')+1])
        with self.assertRaises(display.DisplayUnavailable):display.command(target,[999999,1080])
    def test_head_never_resolves_display_or_starts_encoder(self):
        manager=self.manager();handler=Handler();manager.serve(handler,True)
        self.assertEqual(handler.status,200);self.assertEqual(FakeCapture.made,0)
        self.assertEqual(handler.headers['X-Display-Frame-Rate'],'30')
        self.assertEqual(handler.wfile.getvalue(),b'')
    def test_parts_include_exact_lengths_increasing_sequence_and_finite_clock(self):
        manager=self.manager(clock=lambda:12.5);handler=Handler();manager.serve(handler)
        body=handler.wfile.getvalue()
        self.assertEqual(handler.status,200);self.assertEqual(body.count(b'--OpenTiVoDisplay\r\n'),2)
        self.assertIn(b'X-Frame-Sequence: 1\r\n',body);self.assertIn(b'X-Frame-Sequence: 2\r\n',body)
        self.assertEqual(body.count(b'X-Frame-Monotonic: 12.500000000\r\n'),2)
        self.assertEqual(FakeCapture.closed,1)
    def test_disconnect_closes_capture_and_releases_single_slot(self):
        manager=self.manager();manager.serve(Handler(broken=True));self.assertEqual(FakeCapture.closed,1)
        manager.serve(Handler());self.assertEqual((FakeCapture.made,FakeCapture.closed),(2,2))
    def test_parallel_display_is_rejected_without_starting_second_capture(self):
        manager=self.manager()
        with manager.open(Connection()):
            handler=Handler();manager.serve(handler);self.assertEqual(handler.status,429)
            self.assertEqual(FakeCapture.made,1)
        self.assertEqual(FakeCapture.closed,1)
    def test_setup_failure_releases_slot_and_returns_no_internal_details(self):
        count=0
        def broken(data):
            nonlocal count;count+=1
            raise OSError('private path or token must not be returned')
        manager=display.Display('/fixture',target=broken)
        for _ in range(2):
            handler=Handler();manager.serve(handler);self.assertEqual(handler.status,503)
            self.assertNotIn('private path',json.dumps(handler.error))
        self.assertEqual(count,2)
    def test_owned_capture_termination_escalates_once_and_is_idempotent(self):
        class Process:
            def __init__(self):self.stdout=io.BytesIO();self.terminated=self.killed=self.waited=0
            def poll(self):return None
            def terminate(self):self.terminated+=1
            def kill(self):self.killed+=1
            def wait(self,timeout):
                self.waited+=1
                if self.waited==1:raise display.subprocess.TimeoutExpired('fixture',timeout)
        capture=display.Capture.__new__(display.Capture);capture.closed=False;capture.process=Process()
        capture.close();capture.close()
        self.assertEqual((capture.process.terminated,capture.process.killed,capture.process.waited),(1,1,2))
        self.assertTrue(capture.process.stdout.closed)
    def test_disconnected_socket_detection_does_not_consume_client_bytes(self):
        class Socket:
            def recv(self,size,flags):self.flags=flags;return b''
        connection=Socket()
        with patch.object(display.select,'select',return_value=([connection],[],[])):
            self.assertTrue(display.disconnected(connection));self.assertTrue(connection.flags&display.socket.MSG_PEEK)
    def test_target_requires_current_owned_viewer_and_copies_only_x11_environment(self):
        ready={'protocol':1,'pid':123,'start':'31415'}
        state={'uid':1000,'start':'31415','cmdline':b'/usr/bin/python3\0/opt/opente3/project/tools/view_debian_translation.py\0--kiosk\0',
            'env':b'DISPLAY=:0\0XAUTHORITY='+str(Path.cwd()/'fixture-authority').encode()+b'\0JELLYFIN_TOKEN=do-not-copy\0LD_PRELOAD=do-not-copy\0'}
        def bounded(path,maximum):
            name=path.name
            if name=='ready.json':return json.dumps(ready).encode()
            if name=='stat':return ('123 (python3) '+' '.join(['S']+['0']*18+[state['start']])).encode()
            if name=='cmdline':return state['cmdline']
            if name=='environ':return state['env']
            raise AssertionError(name)
        def facts(path,*args,**kwargs):return os.stat_result((stat.S_IFREG|0o600,1,1,1,state['uid'],1000,128,0,0,0))
        with patch.object(display,'bounded',side_effect=bounded),patch.object(Path,'is_symlink',return_value=False),patch.object(Path,'stat',facts),patch.object(Path,'resolve',return_value=Path('/usr/bin/python3.13')),patch.dict(sys.modules,{'pwd':types.SimpleNamespace(getpwuid=lambda uid:types.SimpleNamespace(pw_dir='/fixture/home'))}):
            target=display.Target('/fixture');self.assertTrue(target.current())
            self.assertNotIn('JELLYFIN_TOKEN',target.env);self.assertNotIn('LD_PRELOAD',target.env)
            self.assertEqual(target.env['DISPLAY'],':0')
            state['start']='changed'
            with self.assertRaises(display.DisplayUnavailable):display.Target('/fixture')
            state['start']='31415';state['cmdline']=b'/usr/bin/python3\0/unrelated.py\0--kiosk\0'
            with self.assertRaises(display.DisplayUnavailable):display.Target('/fixture')
            state['cmdline']=b'/usr/bin/python3\0/opt/opente3/project/tools/view_debian_translation.py\0--kiosk\0';state['uid']=0
            with self.assertRaises(display.DisplayUnavailable):display.Target('/fixture')

class ApiTests(unittest.TestCase):
    def setUp(self):
        from desktop_api import Service,Server
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        FakeCapture.made=FakeCapture.closed=0
        manager=display.Display('/fixture',target=lambda path:object(),capture=FakeCapture)
        self.service=Service(state=Path(self.temp.name)/'state',data=Path(self.temp.name)/'data',
            media=object(),version=lambda:{'version':'fixture'},firmware=lambda:'fixture',
            pc_libraries=object(),activity=object(),display=manager)
        self.addCleanup(lambda:self.service.pool.shutdown(wait=True,cancel_futures=True))
        self.token='fixture-token';self.service.pairing.clients[hashlib.sha256(self.token.encode()).hexdigest()]={'name':'Fixture'}
        self.server=Server(('127.0.0.1',0),self.service.handler())
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        def close():self.server.shutdown();self.server.server_close();self.thread.join(timeout=2)
        self.addCleanup(close)
    def request(self,method,paired):
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_address[1],timeout=3)
        try:
            headers={'Authorization':'Bearer '+self.token} if paired else {}
            connection.request(method,'/v1/display/stream',headers=headers)
            response=connection.getresponse();body=response.read(1024*1024)
            return response.status,dict(response.getheaders()),body
        finally:connection.close()
    def test_authentication_precedes_every_capture_operation(self):
        for method in ('GET','HEAD'):
            status,headers,body=self.request(method,False);self.assertEqual(status,401)
        self.assertEqual(FakeCapture.made,0)
    def test_authenticated_head_and_get_use_the_same_public_protocol(self):
        status,headers,body=self.request('HEAD',True)
        self.assertEqual(status,200);self.assertEqual(body,b'');self.assertEqual(FakeCapture.made,0)
        status,headers,body=self.request('GET',True)
        self.assertEqual(status,200);self.assertEqual(headers['Content-Type'],'multipart/x-mixed-replace; boundary=OpenTiVoDisplay')
        self.assertEqual(body.count(b'X-Frame-Sequence:'),2);self.assertEqual(FakeCapture.closed,1)

if __name__=='__main__':unittest.main(verbosity=2)
