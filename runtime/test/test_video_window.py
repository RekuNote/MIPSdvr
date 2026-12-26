"""Original signed Nexus window coordinates through the actual shared plane.

No AV library, firmware process, device, mount, or media connection is needed.
"""
import ast
from collections import deque
import mmap
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
from video_plane import VideoPlane, presentation_rect
from video_timing import PreparedPicture


def decoder_plane_class():
    tree=ast.parse((TOOLS/'nexus_decoder.py').read_text(encoding='utf-8'))
    nodes=[node for node in tree.body if
           isinstance(node,ast.ClassDef) and node.name=='Plane' or
           isinstance(node,ast.Assign) and any(isinstance(target,ast.Name) and
              target.id in ('PLANE','PLANE_OFFSET','PLANE_SIZE','STATUS','STATUS_V2') for target in node.targets)]
    namespace=dict(deque=deque,mmap=mmap,Path=Path,struct=struct,threading=threading,time=time,
                   PreparedPicture=PreparedPicture)
    exec(compile(ast.Module(body=nodes,type_ignores=[]),str(TOOLS/'nexus_decoder.py'),'exec'),namespace)
    return namespace['Plane']


class VideoWindow(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory(prefix='video-window-')
        self.path=Path(self.folder.name)/'video.live'
        self.plane=decoder_plane_class()(self.path)
        self.reader=VideoPlane(self.path)
        self.pump=SimpleNamespace(start_order=1,vod_generation=None)
        self.plane.begin(self.pump)
        self.picture=PreparedPicture(2,2,b'\x20\x40\x60\xff'*4,90000)

    def tearDown(self):
        self.reader.close();self.plane.close();self.folder.cleanup()

    def window(self,rect):
        self.plane.window(struct.pack('>hhHH',*rect)+bytes(100))

    def publish(self):
        self.assertTrue(self.plane.publish_prepared(self.pump,self.picture,(50,1),(1,1)))
        frame=self.reader.capture();self.assertIsNotNone(frame)
        self.assertEqual(frame['pixels'],self.picture.pixels)
        return frame

    def test_positive_windows_keep_the_existing_wire_layout(self):
        self.window((909,1,368,207));frame=self.publish()
        with self.path.open('rb') as source:wire=source.read(96)
        legacy=struct.unpack('>4s15I2Q',wire[:80])
        self.assertEqual(legacy[7:11],(909,1,368,207))
        self.assertEqual(struct.unpack_from('>4I',wire,80),(909,1,368,207))
        self.assertEqual(frame['rect'],(909,1,368,207))
        self.assertEqual(frame['preview_rect'],(909,1,368,207))

    def test_negative_window_origins_remain_publishable_and_signed(self):
        for rect in ((-1,-1,1280,720),(-32768,-32768,1280,720),(-12,18,368,207)):
            with self.subTest(rect=rect):
                self.window(rect);frame=self.publish()
                self.assertEqual(frame['rect'],rect)
                self.assertEqual(presentation_rect(frame,None,(1280,720)),rect)

    def test_preview_with_negative_y_round_trips_in_extended_metadata(self):
        self.window((909,-1,368,207));frame=self.publish()
        self.assertEqual(frame['preview_rect'],(909,-1,368,207))
        self.assertEqual(frame['rect'],frame['preview_rect'])
        self.assertEqual(frame['output_size'],(1280,720))

    def test_full_to_signed_mini_and_back_preserves_attachment_semantics(self):
        self.plane.window_inputs(struct.pack('>I',1))
        self.window((0,0,1920,1080));self.assertTrue(self.publish()['visible'])
        self.plane.window_inputs(struct.pack('>I',0))
        self.assertFalse(self.reader.capture()['visible'])
        self.window((1364,-1,552,311))
        self.plane.window_inputs(struct.pack('>I',1))
        self.assertFalse(self.reader.capture()['visible'])
        frame=self.publish();self.assertTrue(frame['visible'])
        self.assertEqual(frame['rect'],(1364,-1,552,311))
        self.assertEqual(presentation_rect(frame,None,(1280,720)),(909,-1,368,207))
        self.window((0,0,1280,720));frame=self.publish()
        self.assertEqual(presentation_rect(frame,None,(1280,720)),(0,0,1280,720))

    def test_window_diagnostics_are_bounded_geometry_and_attachment_only(self):
        for index in range(20):
            self.window((900+index,1,368,207))
            self.plane.window_inputs(struct.pack('>I',index%2))
        self.assertEqual(len(self.plane.window_events),16)
        last_window,last_inputs=list(self.plane.window_events)[-2:]
        self.assertEqual(last_window['rect'],(919,1,368,207))
        self.assertEqual(set(last_window),{'event','monotonic','rect','output_size','preview_rect'})
        self.assertEqual(last_inputs['mask'],1)
        self.assertEqual(set(last_inputs),{'event','monotonic','mask'})


if __name__=='__main__':unittest.main(verbosity=2)
