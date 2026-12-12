"""Actual Surface/IR route produces the YouTube renderer protocol."""
import io,json,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from youtube_app import Surface
from tivo_remote import RemoteControl,KEYS,APP_KEYS

REQUESTS={'THUMBSUP':{'action':'like'},'THUMBSDOWN':{'action':'dislike'},'PAUSE':{'action':'toggle'},
    'PLAY':{'action':'play'},'SLOW':{'action':'slow'},'FORWARD':{'action':'seek','seconds':10},
    'REVERSE':{'action':'seek','seconds':-10},'REPLAY':{'action':'seek','seconds':-8},
    'ADVANCE':{'action':'advance','seconds':30},'INFO':{'action':'description'},
    'SUBTITLE':{'action':'subtitles'},'SUBTITLES':{'action':'subtitles'},'CC':{'action':'subtitles'},'TEXT':{'action':'comments'},
    'UP':{'action':'key','key':'Up'},'SELECT':{'action':'key','key':'Return'}}

def surface(application='youtube'):
    item=Surface.__new__(Surface);item.stopping=False;item.application=application
    item.process=SimpleNamespace(poll=lambda:None,stdin=io.BytesIO())
    return item

def bridge_fixture():
    """Node feeds these actual Surface output records into the Electron bridge."""
    result={}
    for button in REQUESTS:
        item=surface();item.button(button)
        result[button]=json.loads(item.process.stdin.getvalue())
    return result

class YouTubeRemote(unittest.TestCase):
    def surface(self,application='youtube'):
        return surface(application)
    def test_every_requested_button_emits_exact_action(self):
        for button,request in REQUESTS.items():
            with self.subTest(button=button):
                item=self.surface();self.assertTrue(item.button(button))
                self.assertEqual(json.loads(item.process.stdin.getvalue()),request)
    def test_physical_input_route_reaches_surface_once_without_native_socket(self):
        item=self.surface()
        def route(key):return item.button(key)
        with patch('youtube_app.route_button',side_effect=route) as send,patch('tivo_remote.socket.create_connection') as connect:
            remote=RemoteControl(31340)
            for key in ('THUMBSUP','THUMBSDOWN','PAUSE','PLAY','SLOW','FORWARD','REVERSE','SUBTITLE','INFO','TEXT'):remote.press(key)
        self.assertEqual(send.call_count,10);connect.assert_not_called()
        self.assertEqual(len(item.process.stdin.getvalue().splitlines()),10)
    @unittest.skipIf(sys.platform=='win32','evdev/IR requires fcntl; exercised on Linux/Cygwin')
    def test_standard_subtitle_text_slow_codes_are_learnable(self):
        from ir_input import DEFAULTS
        self.assertEqual((DEFAULTS[370],DEFAULTS[388],DEFAULTS[409]),('SUBTITLE','TEXT','SLOW'))
        self.assertTrue(APP_KEYS<=KEYS)
    @unittest.skipIf(sys.platform=='win32','evdev/IR requires fcntl; exercised on Linux/Cygwin')
    def test_learned_ir_and_default_buttons_reach_actual_unix_route_and_surface(self):
        import ir_input,youtube_app
        item=self.surface();sent=[]
        class Datagram:
            def __init__(self,*args):pass
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def settimeout(self,*args):pass
            def sendto(self,data,address):
                self_test.assertEqual(address,str(folder/'youtube/input.sock'))
                sent.append(data.decode('ascii'));item.button(sent[-1])
        self_test=self
        loop=ir_input.InputLoop(None)
        row=dict(path='/synthetic/receiver',id='synthetic',kind='rc',defaults={})
        # These are learned TiVo remote scancodes; no real receiver is opened.
        loop.profile={row['id']:{'scan:'+str(index):key for index,key in enumerate(REQUESTS)}}
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary);control=folder/'youtube/control';control.mkdir(parents=True)
            (control/'active').write_text('1')
            with patch.object(youtube_app.sys,'platform','linux'),patch.object(youtube_app,'data_root',return_value=folder), \
                    patch.object(youtube_app,'viewer_ready',return_value=True),patch('netflix_app.route_button',return_value=False), \
                    patch.object(youtube_app.socket,'socket',Datagram),patch('tivo_remote.socket.create_connection') as tcp, \
                    patch.object(ir_input,'learning',return_value=None):
                for index,key in enumerate(REQUESTS):
                    self.assertTrue(loop.key(row,set(),index,0,1))
                # An unlearned receiver can also send the standard evdev keys.
                row['defaults']=ir_input.DEFAULTS
                for code in (370,388,409):self.assertTrue(loop.key(row,set(),1000+code,code,1))
                tcp.assert_not_called()
        self.assertEqual(sent,[*REQUESTS,'SUBTITLE','TEXT','SLOW'])
        self.assertEqual([json.loads(line) for line in item.process.stdin.getvalue().splitlines()],
                         [*REQUESTS.values(),REQUESTS['SUBTITLE'],REQUESTS['TEXT'],REQUESTS['SLOW']])
    def test_new_app_only_buttons_never_send_invalid_native_ir_codes(self):
        with patch('youtube_app.route_button',return_value=False),patch('tivo_remote.socket.create_connection') as connect:
            for key in APP_KEYS:RemoteControl(31340).press(key)
        connect.assert_not_called()
    def test_optional_netflix_control_semantics_unchanged(self):
        for key,request in (('ADVANCE',{'action':'seek','seconds':30}),('INFO',{'action':'key','key':'I'})):
            item=self.surface('netflix');item.button(key);self.assertEqual(json.loads(item.process.stdin.getvalue()),request)
        for key in ('THUMBSUP','THUMBSDOWN','SLOW','SUBTITLE','TEXT'):
            item=self.surface('netflix');item.button(key);self.assertEqual(item.process.stdin.getvalue(),b'')
    def test_inactive_surface_does_not_consume_keys(self):
        item=self.surface();item.process=None
        for key in REQUESTS:self.assertFalse(item.button(key))

if __name__=='__main__':
    if sys.argv[1:]==['--bridge-fixture']:print(json.dumps(bridge_fixture()))
    else:unittest.main()
