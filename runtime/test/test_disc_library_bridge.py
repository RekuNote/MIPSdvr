"""Joint production LibraryStream/BluRayInput handshake, with fake C/FFmpeg."""
from contextlib import ExitStack
import io
import os
import importlib.util
import json
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
with patch.dict(sys.modules,{'jellyfin_source':SimpleNamespace(configured_source=None)}):
    spec=importlib.util.spec_from_file_location('fixture_disc_joint_media',Path(__file__).resolve().parents[1]/'tools/jellyfin_media.py')
    media=importlib.util.module_from_spec(spec);spec.loader.exec_module(media)
import bluray_stream as bridge

IDENTITY='2'*32
SOURCE={'Id':'3'*32,'Size':40*1024*1024,'RunTimeTicks':200000000,
    'VideoType':'Iso','IsoType':'Bluray','DefaultAudioStreamIndex':1,
    'MediaStreams':[{'Index':0,'Type':'Video','Codec':'h264'},
        {'Index':1,'Type':'Audio','Codec':'ac3','Language':'eng'}]}
META={'version':[1,3,4],'uid':1000,'gid':1000,'duration90k':1800000,
    'playlist':800,'clip_count':1,'chapter_count':1,'angle_count':1,'duration_matches_metadata':True,
    'clips':[{'id':'00300','in90k':0,'out90k':1800000,'start90k':0}],
    'video':[{'pid':4113,'coding_type':27,'lang':'und'}],
    'audio':[{'pid':4353,'coding_type':129,'lang':'eng'}],'pg':[]}

def frame(kind,body):
    raw=body if isinstance(body,bytes) else json.dumps(body).encode()
    return struct.pack('>II',kind,len(raw))+raw

class PipeInput(io.BytesIO):
    def fileno(self):return 42

class Process:
    def __init__(self,frames=b''):
        self.stdout=io.BytesIO(frames);self.stderr=io.BytesIO();self.stdin=PipeInput();self.code=None;self.killed=False
    def poll(self):return self.code
    def wait(self,**kwargs):self.code=0 if self.code is None else self.code;return self.code
    def kill(self):self.code=-9;self.killed=True

class ReaderPath:
    def is_file(self):return True
    def __str__(self):return 'fixture-reader'

class JointBridgeTests(unittest.TestCase):
    def construct(self,*,clean=True,start=0):
        events=[];readers=[];sent=[]
        client=SimpleNamespace(url='https://exact-owner.invalid/base',authorization='PRIVATE_AUTH',user_id='fixture-user',
            get=lambda *args,**kwargs:{'MediaSources':[SOURCE]})
        frames=frame(bridge.META,META)+frame(bridge.READY,{'requested_start_ms':start,'actual_seek90k':start*90})
        frames+=frame(bridge.SAMPLE,b'private-playlist-packets')
        if clean:frames+=frame(bridge.FINAL,{'success':True,'reason':'clean_eof','io_failed':False})
        child=Process(frames);ffmpeg=Process()
        # Production POSIX reads wait on the child's actual stdout descriptor.
        # An owned pipe with its writer closed supplies real, selectable EOF;
        # keep the separate framed-reader fixture unchanged.
        read_fd,write_fd=os.pipe();os.close(write_fd)
        ffmpeg.stdout=os.fdopen(read_fd,'rb')
        self.addCleanup(ffmpeg.stdout.close)
        actual_class=bridge.BluRayInput
        def create(c,identity,source,**kwargs):
            reader=actual_class(c,identity,source,reader_path='fixture-reader',**kwargs)
            reader.reader_path=ReaderPath()
            def read(count):
                result=child.stdout.read(count)
                if len(result)!=count:raise bridge.BluRayError('disc_reader_closed')
                return result
            reader._read=read
            reader._send=lambda kind,data=b'':sent.append((kind,data))
            def video(body):reader._bytes+=len(body)
            reader._video=video;readers.append(reader)
            reader.ranges.factory=lambda *args:(_ for _ in ()).throw(AssertionError('No real HTTP allowed'))
            return reader
        def spawn(command,**kwargs):
            if command[0]=='fixture-reader':events.append('reader-created');return child
            self.assertEqual(command[0],'fixture-ffmpeg')
            self.assertEqual(readers[0].metadata['audio'][0]['pid'],4353)
            self.assertFalse(sent,'START must wait for the FFmpeg pipe consumer')
            self.assertIs(kwargs['stdin'],readers[0].stdout)
            events.append('ffmpeg-created');return ffmpeg
        class Downloads:
            def file(self,identity):return None
        class Tracks:
            def __init__(self,*args,**kwargs):self.choice=(False,-1)
            def selected_stream(self):return None
            def server_overlay(self):return False
        modules={'jellyfin_downloads':SimpleNamespace(Downloads=Downloads),'jellyfin_tracks':SimpleNamespace(Tracks=Tracks),
            'media_process':SimpleNamespace(owned_command=lambda command:command)}
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules,modules))
            stack.enter_context(patch.object(bridge,'BluRayInput',side_effect=create))
            stack.enter_context(patch.object(bridge,'sys_platform',return_value='linux'))
            stack.enter_context(patch.object(bridge.os,'access',return_value=True))
            stack.enter_context(patch.object(bridge.os,'set_blocking',create=True))
            stack.enter_context(patch.object(bridge.os,'geteuid',return_value=0,create=True))
            stack.enter_context(patch.object(bridge.subprocess,'Popen',side_effect=spawn))
            stream=media.LibraryStream(client,IDENTITY,'fixture-ffmpeg',start_ms=start,native_controls=False)
            readers[0].thread.join(timeout=2)
            self.assertFalse(readers[0].thread.is_alive())
        return stream,readers[0],sent,child,events

    def test_real_bridge_metadata_ready_precedes_ffmpeg_then_start_clean_eof(self):
        stream,reader,sent,child,events=self.construct(start=2500)
        self.assertEqual(events,['reader-created','ffmpeg-created'])
        self.assertEqual(sent,[(bridge.START,b'')]);self.assertTrue(reader.clean_eof)
        self.assertEqual(reader.metadata['actual_seek90k'],225000)
        self.assertEqual(stream.read(),b'')
        stream.close();self.assertTrue(reader._closed.is_set());self.assertFalse(child.killed)

    def test_real_bridge_truncated_child_is_not_clean_autoplay_ending(self):
        stream,reader,sent,child,events=self.construct(clean=False)
        self.assertEqual(sent,[(bridge.START,b'')]);self.assertFalse(reader.clean_eof)
        self.assertEqual(reader.error_reason,'disc_reader_closed')
        with self.assertRaises(media.MediaError):stream.read()
        stream.close();self.assertTrue(reader._closed.is_set());self.assertTrue(child.killed)


if __name__=='__main__':unittest.main(verbosity=2)
