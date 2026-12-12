"""Installed YouTube stays registered while its presenter finishes starting."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import youtube_app
from tivo_remote import RemoteControl,send


class YouTubeRegistration(unittest.TestCase):
    def setUp(self):
        for name,value in (('available',True),('updating',False),('viewer_ready',False)):
            stub=patch.object(youtube_app,name,return_value=value)
            stub.start();self.addCleanup(stub.stop)

    def test_installed_app_is_registered_in_apps_and_myshows_before_presenter_ready(self):
        for area,identity in youtube_app.AREAS.items():
            with self.subTest(area=area):
                rows=youtube_app.ui_reply(dict(type='uiElementSearch',displayArea=area))
                self.assertEqual(len(rows),1)
                self.assertEqual(rows[0]['uiElementId'],'tivo:ue.'+identity)
                self.assertEqual(rows[0]['displayName'],'YouTube')
                self.assertEqual(rows[0]['action']['uri'],'opentivo:youtube')

    def test_start_still_requires_live_presenter_and_writes_no_launch_request(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertFalse(youtube_app.request_start(Path(folder)))
            self.assertFalse((Path(folder)/'youtube/launch').exists())

    def test_unprepared_package_or_active_update_is_not_registered(self):
        for name in ('available','updating'):
            with patch.object(youtube_app,name,return_value=name=='updating'):
                for area in youtube_app.AREAS:
                    self.assertEqual(youtube_app.ui_elements(area),[])

    def test_registered_ids_remain_resolvable_through_presenter_restart(self):
        wanted=['tivo:ue.'+identity for identity in youtube_app.AREAS.values()]
        request=dict(type='uiElementSearch',uiElementId=wanted)
        self.assertTrue(youtube_app.ui_request(request))
        self.assertEqual({row['uiElementId'] for row in youtube_app.ui_reply(request)},set(wanted))

    def exit_wire(self,key):
        surface=youtube_app.Surface.__new__(youtube_app.Surface)
        surface.application='youtube';surface.stopping=False
        surface.process=SimpleNamespace(poll=lambda:None);surface.native=[]
        stopped=[]
        def stop():surface.process=None;stopped.append(True)
        surface.stop=stop;sent=[]
        def receive(*args):raise BlockingIOError()
        connection=SimpleNamespace(sendall=sent.append,setsockopt=lambda *args:None,
            setblocking=lambda *args:None,settimeout=lambda *args:None,recv=receive)
        self.assertTrue(surface.button(key));self.assertEqual(stopped,[True])
        with patch('tivo_remote.socket.create_connection',return_value=connection):
            remote=RemoteControl(port=31339)
            for button in surface.native_buttons():remote.press(button)
        self.assertEqual(surface.native_buttons(),[])
        return sent

    def test_youtube_tivo_and_exit_take_direct_original_home_route_after_stopping_app(self):
        for key in ('TIVO','EXIT'):
            with self.subTest(key=key):self.assertEqual(self.exit_wire(key),[b'TELEPORT TIVO\r\n'])

    def test_myshows_guide_and_livetv_keep_their_distinct_native_routes(self):
        for key in ('NOWSHOWING','GUIDE','LIVETV'):
            command='TELEPORT NOWPLAYING' if key=='NOWSHOWING' else 'IRCODE '+key
            with self.subTest(key=key):self.assertEqual(self.exit_wire(key),[(command+'\r\n').encode()])

    def test_plain_tivo_key_outside_app_is_not_changed_to_direct_home(self):
        sent=[]
        class Connection:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def sendall(self,value):sent.append(value)
        with patch('tivo_remote.socket.create_connection',return_value=Connection()),patch('tivo_remote.time.sleep'):
            send(['TIVO','HOME','NOWSHOWING'],port=31339)
        self.assertEqual(sent,[b'IRCODE TIVO\r\n',b'TELEPORT TIVO\r\n',b'TELEPORT NOWPLAYING\r\n'])


if __name__=='__main__':unittest.main(verbosity=2)
