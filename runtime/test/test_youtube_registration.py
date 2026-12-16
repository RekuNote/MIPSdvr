"""Installed YouTube stays registered while its presenter finishes starting."""
from pathlib import Path
import os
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

    def test_root_api_request_retains_presenter_ownership_and_private_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            folder=Path(directory)/'youtube';control=folder/'control';control.mkdir(parents=True)
            ready=control/'ready.json';ready.write_text('{}')
            owner=ready.stat()
            with patch.object(youtube_app,'viewer_ready',return_value=True), \
                 patch.object(youtube_app.os,'geteuid',return_value=0,create=True), \
                 patch.object(youtube_app.os,'fchown',create=True) as own:
                self.assertTrue(youtube_app.request_start(Path(directory)))
            self.assertEqual(own.call_args.args[1:],(owner.st_uid,owner.st_gid))
            self.assertGreater(int((folder/'launch').read_text()),0)
            if os.name=='posix':self.assertEqual((folder/'launch').stat().st_mode&0o777,0o600)
            self.assertFalse(list(folder.glob('.launch-*')))

    def test_failed_request_publication_removes_temporary_file(self):
        with tempfile.TemporaryDirectory() as directory:
            folder=Path(directory)/'youtube';control=folder/'control';control.mkdir(parents=True)
            with patch.object(youtube_app,'viewer_ready',return_value=True), \
                 patch.object(youtube_app.os,'geteuid',return_value=0,create=True):
                with self.assertRaises(FileNotFoundError):youtube_app.request_start(Path(directory))
            self.assertFalse((folder/'launch').exists())
            self.assertFalse(list(folder.glob('.launch-*')))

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

    def test_youtube_tivo_takes_direct_original_home_route_after_stopping_app(self):
        for key in ('TIVO',):
            with self.subTest(key=key):self.assertEqual(self.exit_wire(key),[b'TELEPORT TIVO\r\n'])

    def test_youtube_desktop_back_keeps_app_open_and_sends_escape(self):
        import io,json
        surface=youtube_app.Surface.__new__(youtube_app.Surface)
        surface.application='youtube';surface.stopping=False;surface.native=[]
        output=io.BytesIO();surface.process=SimpleNamespace(poll=lambda:None,stdin=output)
        self.assertTrue(surface.button('EXIT'))
        self.assertEqual(json.loads(output.getvalue()),{'action':'key','key':'Escape'})
        self.assertEqual(surface.native,[]);self.assertIsNotNone(surface.process)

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
