"""A film continues after its server broke off (Release55)."""
import os
import io
import struct
import threading
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from types import SimpleNamespace

import dvd_image
from read_ahead import ReadAhead
from jellyfin_media import Resume, LiveStream, LibraryStream, MediaError
from unittest.mock import Mock, patch


class ResumeTest(unittest.TestCase):
    def test_broken_remux_uses_continuation_instead_of_clean_eof(self):
        film = LibraryStream.__new__(LibraryStream)
        film.process = Mock()
        with patch.object(LiveStream, 'read', return_value=b''):
            film.process.poll.return_value = 0
            self.assertEqual(film.read(), b'')
            film.process.poll.return_value = None
            film.process.wait.return_value = 183
            with self.assertRaises(MediaError):
                film.read()
            film.process.poll.return_value = 0
            film.read_timed_out = True
            with self.assertRaises(MediaError):
                film.read()
            film.handed_over = True
            with self.assertRaises(ConnectionError):
                film.read()

    def stream(self,seconds,duration=6_000_000):
        return SimpleNamespace(progress={'out_time_us':str(int(seconds*1e6))},duration_ms=duration)

    def test_continues_where_the_sent_film_stopped(self):
        resume=Resume(clock=lambda:100.)
        self.assertEqual(resume.position(421129,self.stream(4040)),421129+4040000)
        self.assertEqual(resume.until,100+Resume.SECONDS)

    def test_a_finished_film_is_not_asked_for_again(self):
        self.assertIsNone(Resume().position(0,self.stream(5990)))

    def test_clean_exit_far_from_the_expected_end_is_retried_after_a_seek(self):
        resume=Resume(clock=lambda:100.)
        movie=self.stream(240,duration=3_600_000)
        self.assertFalse(resume.early_eof(1_200_000,movie))
        movie.progress['progress']='end'
        self.assertTrue(resume.early_eof(1_200_000,movie))
        self.assertEqual(resume.position(1_200_000,movie),1_440_000)
        self.assertFalse(resume.early_eof(3_350_000,movie))
        movie.duration_ms=0
        self.assertFalse(resume.early_eof(1_200_000,movie))

    def test_remux_reports_terminal_progress_to_the_gateway(self):
        movie=LibraryStream.__new__(LibraryStream)
        movie.progress, movie.warning_counts = {}, {}
        movie.duration_ms=3_600_000
        movie.process=SimpleNamespace(stderr=io.BytesIO(b'out_time_us=240000000\nprogress=end\n'))
        with patch('pathlib.Path.write_text'):
            movie._progress()
        self.assertTrue(Resume().early_eof(1_200_000,movie))

    def test_a_server_that_only_sends_moments_is_given_up(self):
        resume=Resume();results=[resume.position(0,self.stream(1)) for _ in range(Resume.LIMIT)]
        self.assertIsNone(results[-1]);self.assertTrue(all(value is not None for value in results[:-1]))

    def test_attempts_stop_at_the_deadline(self):
        now=[0.];resume=Resume(clock=lambda:now[0]);resume.PAUSE=0
        self.assertFalse(resume.again());resume.position(0,self.stream(60));self.assertTrue(resume.again())
        now[0]=Resume.SECONDS+1;self.assertFalse(resume.again())


class PartTest(unittest.TestCase):
    def serve(self,data,breaks):
        asked=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_GET(self):
                first,last=map(int,self.headers['Range'][6:].split('-'));asked.append(first);body=data[first:last+1]
                self.send_response(206);self.send_header('Content-Length',str(len(body)));self.end_headers()
                self.wfile.write(body[:breaks.pop(0)] if breaks else body)
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_port}/film',asked

    @unittest.skipIf(os.name=='nt','Needs a POSIX pipe')
    def test_part_of_a_file_continues_at_the_right_byte(self):
        data=os.urandom(700_000);url,asked=self.serve(data,[100_000,50_000])
        reader=ReadAhead(url,'token',5,part=(2048,600_000));reader.open()
        got=b''
        while True:
            block=reader.stdout.read(65536)
            if not block:break
            got+=block
        self.assertEqual(got,data[2048:600_000]);self.assertEqual(asked,[2048,102_048,152_048]);self.assertTrue(reader.clean_eof)
        reader.close()


def record(name,sector,size,folder=False):
    name=name.encode();length=33+len(name)+(len(name)+1)%2;row=bytearray(length)
    row[0]=length;struct.pack_into('<I',row,2,sector);struct.pack_into('<I',row,10,size);row[25]=2 if folder else 0
    row[32]=len(name);row[33:33+len(name)]=name;return bytes(row)


class DvdImageTest(unittest.TestCase):
    def image(self,scrambled=False,sectors=40000):
        S=2048;parts={}
        parts[16]=b'\1CD001'.ljust(156,b'\0')+record('\0',20,S,True)
        parts[20]=record('VIDEO_TS',21,S,True)
        parts[21]=(record('VTS_01_0.IFO;1',30,3*S)+record('VTS_01_0.VOB;1',40,S)+record('VTS_01_1.VOB;1',100,S*(sectors-10000))+
                   record('VTS_01_2.VOB;1',100+sectors-10000,S*10000)+record('VTS_02_1.VOB;1',90,S*5))
        info=bytearray(3*S);info[:12]=b'DVDVIDEO-VTS';struct.pack_into('>I',info,0xcc,1);struct.pack_into('>I',info,0xd4,2)
        struct.pack_into('>H',info,0x202,2);info[0x204:0x208]=bytes((0x04,5))+b'fr';info[0x20c:0x210]=bytes((0x04,1))+b'en'
        struct.pack_into('>H',info,S,1);struct.pack_into('>I',info,S+12,16);chain=S+16
        info[chain+3]=1;info[chain+4:chain+7]=bytes((0x01,0x30,0));struct.pack_into('>HH',info,chain+12,0x8000,0x8100)
        struct.pack_into('>H',info,chain+0xe8,0xec);struct.pack_into('>I',info,chain+0xec+8,0);struct.pack_into('>I',info,chain+0xec+20,sectors-1)
        struct.pack_into('>H',info,2*S,1);struct.pack_into('>I',info,2*S+8,16);info[2*S+16]=60;struct.pack_into('>H',info,2*S+18,90)
        for n in range(90):struct.pack_into('>I',info,2*S+20+4*n,(n+1)*400)
        parts[30]=bytes(info)
        pack=(b'\0\0\1\xba'+bytes(9)+b'\xf8'+b'\0\0\1\xe0'+b'\x07\xec'+bytes((0xb0 if scrambled else 0x80,))).ljust(S,b'\0')
        def read(offset,size):
            out=bytearray(size)
            for at,data in parts.items():
                start=at*S-offset
                if -len(data)<start<size:
                    a=max(0,start);piece=data[a-start:a-start+size-a];out[a:a+len(piece)]=piece
            if offset>=100*S:
                for n in range(0,size,S):out[n:n+S]=pack
            return bytes(out)
        return read

    def test_finds_the_film_its_length_and_its_sound(self):
        title=dvd_image.main_title(self.image())
        self.assertEqual((title['start'],title['first'],title['last'],title['duration_ms']),(100,0,40000,5_400_000))
        self.assertEqual([(a['Codec'],a['Language'],a['Channels'],a['_stream']) for a in title['audio']],[('ac3','fr',6,0x80),('ac3','en',2,0x81)])
        source=dvd_image.playable_source({'Id':'x','RunTimeTicks':0,'MediaStreams':[{'Type':'Audio','Index':3,'Codec':'mp2'}]},title)
        self.assertEqual(source['RunTimeTicks'],54_000_000_000)
        from playable_formats import prefer_english,dvd_duration_ms
        self.assertEqual(prefer_english(source)['DefaultAudioStreamIndex'],2);self.assertEqual(dvd_duration_ms(source),5_400_000)

    def test_jumps_use_the_disc_time_map(self):
        title=dvd_image.main_title(self.image())
        self.assertEqual(dvd_image.byte_range(title,0),(100*2048,40100*2048))
        self.assertEqual(dvd_image.byte_range(title,605_000)[0],(100+4000)*2048)
        title['times']=[];self.assertEqual(dvd_image.byte_range(title,2_700_000)[0],(100+20000)*2048)

    def test_protected_and_foreign_images_stay_with_the_server(self):
        with self.assertRaisesRegex(dvd_image.DvdImageError,'protected'):dvd_image.main_title(self.image(True))
        with self.assertRaises(dvd_image.DvdImageError):dvd_image.main_title(lambda offset,size:bytes(size))


if __name__=='__main__':unittest.main()
