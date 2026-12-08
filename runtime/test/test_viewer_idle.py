"""The viewer sleeps while nothing changes and local frames are not compressed."""
import sys,threading,time,unittest,zlib
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
import linux_frames,socket


class LocalFrames(unittest.TestCase):
    def test_frame_is_stored_uncompressed_and_arrives_intact(self):
        with socket.create_server(('127.0.0.1',0)) as probe:port=probe.getsockname()[1]
        server=linux_frames.FrameServer(port);self.addCleanup(server.close)
        pixels=bytes(range(256))*(1280*720*4//256);levels=[];real=zlib.compress
        def compress(data,level=-1):levels.append(level);return real(data,level)
        with patch.object(linux_frames.zlib,'compress',compress):
            client=linux_frames.LinuxFramebuffer(port);self.addCleanup(client.close)
            server.publish(pixels,1280,720,2)
            self.assertEqual(client.capture_pixels(),(pixels,1280*4))
        self.assertEqual(levels,[0])


class IdleLoop(unittest.TestCase):
    def test_both_frame_producers_wake_the_drawing_loop(self):
        text=(ROOT/'tools/firmware_sdl.py').read_text(encoding='utf-8')
        self.assertEqual(text.count('self.wake.set()'),2)
        self.assertIn('self.wake.wait(.008);self.wake.clear()',text)

    def test_queued_frame_ends_the_wait_immediately(self):
        wake=threading.Event();threading.Timer(.02,wake.set).start();began=time.monotonic()
        self.assertTrue(wake.wait(1));self.assertLess(time.monotonic()-began,.5)


class LastPicture(unittest.TestCase):
    def test_a_change_is_repainted_and_then_the_viewer_rests(self):
        from firmware_sdl import Settle
        settle=Settle();self.assertFalse(settle.repaint(0));settle.changed(10)
        self.assertFalse(settle.repaint(10.01))
        self.assertEqual([settle.repaint(10+at) for at in (.04,.11,.12,.2,.31,5)],[False,True,False,False,True,False])

    def test_a_newer_change_restarts_the_repaints(self):
        from firmware_sdl import Settle
        settle=Settle();settle.changed(1);settle.repaint(1.4);settle.changed(2)
        self.assertTrue(settle.repaint(2.11))

    def test_playing_video_is_not_drawn_twice(self):
        from firmware_sdl import Settle
        settle=Settle();extra=0
        for picture in range(100):
            settle.changed(picture*.04);extra+=sum(settle.repaint(picture*.04+at) for at in (.01,.02,.03,.039))
        self.assertEqual(extra,0)


class Vsync(unittest.TestCase):
    def test_only_nouveau_presents_immediately(self):
        import tempfile
        from firmware_sdl import renderer_flags
        with tempfile.TemporaryDirectory() as folder,patch('firmware_sdl.sys.platform','linux'):
            self.assertEqual(renderer_flags(Path(folder)),6)
            (Path(folder)/'nouveau').mkdir();self.assertEqual(renderer_flags(Path(folder)),2)


if __name__=='__main__':unittest.main()
