"""Completed native draws survive asynchronous startup role discovery."""
from pathlib import Path
import json,mmap,select,socket,struct,subprocess,sys,tempfile,time,unittest
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from startup_frames import StartupFrames
from present_server import COMMIT_PACKET,CompletedFramebuffer
from linux_frames import LinuxFramebuffer

HD=(1280,720);SD=(720,480)
BLUE=b'\xff\x20\x50\xa0';GREEN=b'\xff\x30\x90\x40'

def pixels(size,colour=BLUE):return colour*(size[0]*size[1])
def owners(hd=(),silicon=()):return SimpleNamespace(hd=set(hd),silicon=set(silicon))


class StartupPolicy(unittest.TestCase):
    def test_known_hd_completed_visible_frame_releases_normal_boot(self):
        gate=StartupFrames();self.assertTrue(gate.accept(pixels(HD),HD,42,owners(hd=[42]),0))

    def test_normal_sd_requires_known_sihost_and_completed_boundary(self):
        gate=StartupFrames();roles=owners(silicon=[42])
        self.assertFalse(gate.accept(pixels(SD),SD,43,roles,1))
        self.assertFalse(gate.accept(pixels(SD),SD,42,roles,0))
        self.assertTrue(gate.accept(pixels(SD),SD,42,roles,1))

    def test_first_run_still_waits_for_sihost_even_when_hd_is_ready(self):
        gate=StartupFrames(first_run=True);roles=owners(hd=[42],silicon=[43])
        self.assertFalse(gate.accept(pixels(HD),HD,42,roles,0));self.assertIsNone(gate.retry(roles))
        self.assertTrue(gate.accept(pixels(SD),SD,43,roles,1))

    def test_unknown_owner_never_releases_without_actual_role_discovery(self):
        gate=StartupFrames();roles=owners()
        self.assertFalse(gate.accept(pixels(HD),HD,42,roles,0))
        for _ in range(100):self.assertIsNone(gate.retry(roles))
        self.assertFalse(gate.released)
        roles.hd.add(42);self.assertIsNotNone(gate.retry(roles));self.assertTrue(gate.released)

    def test_retained_copy_is_immutable_and_latest_per_role_family_is_bounded(self):
        gate=StartupFrames();raw=bytearray(pixels(HD));roles=owners()
        gate.accept(raw,HD,42,roles,0,(1,131072,5120));raw[:]=bytes(len(raw))
        roles.hd.add(42);saved=gate.retry(roles)
        self.assertEqual(saved[0],pixels(HD));self.assertEqual(saved[-1],(1,131072,5120))
        gate=StartupFrames()
        for owner in range(20):
            gate.accept(pixels(HD),HD,owner,owners(),0)
            gate.accept(pixels(SD),SD,owner,owners(),1)
        self.assertEqual(len(gate.pending),2)

    def test_clears_do_not_release_boot_but_real_black_frames_pass_after_release(self):
        gate=StartupFrames();roles=owners(hd=[42])
        self.assertFalse(gate.accept(bytes(1280*720*4),HD,42,roles,0))
        self.assertEqual(gate.pending,{})
        self.assertTrue(gate.accept(pixels(HD),HD,42,roles,0))
        self.assertTrue(gate.accept(bytes(1280*720*4),HD,42,roles,0))


def free_port(kind):
    with socket.socket(socket.AF_INET,kind) as connection:
        connection.bind(('127.0.0.1',0));return connection.getsockname()[1]


class Presenter:
    def __init__(self,tcp=True):
        self.temporary=tempfile.TemporaryDirectory(prefix='native-startup-')
        self.folder=Path(self.temporary.name);self.log=self.folder/'firmware.log';self.log.touch()
        self.session=self.folder/'session.json';self.output=self.folder/'completed'
        self.udp_port=free_port(socket.SOCK_DGRAM);self.tcp_port=free_port(socket.SOCK_STREAM)
        self.memory=None;self.stream=None;self.reader=None;self.process=None
        self.heap('heap')
        command=[sys.executable,'-B',str(ROOT/'tools/present_server.py'),str(self.output),
                 '--session',str(self.session),'--port',str(self.udp_port)]
        if tcp:command+=['--tcp-port',str(self.tcp_port)]
        self.process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        if not select.select([self.process.stdout],[],[],5)[0]:raise RuntimeError('Presenter did not start')
        if b'COMPLETED_FRAME_SERVER_READY' not in self.process.stdout.readline():raise RuntimeError('Presenter startup failed')
        self.reader=LinuxFramebuffer(self.tcp_port) if tcp else CompletedFramebuffer(self.output)
        self.producer=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);self.producer.settimeout(3)

    def heap(self,name):
        if self.memory:self.memory.close();self.stream.close()
        path=self.folder/name;self.stream=path.open('w+b');self.stream.truncate(48*1024*1024)
        self.memory=mmap.mmap(self.stream.fileno(),0)
        self.session.write_text(json.dumps(dict(linux_user_heap=str(path),serial_log=str(self.log),hold_boot_frame=True,first_run=False)))

    def role(self,owner,silicon=False):
        with self.log.open('a') as output:output.write('TmkInit[%d]: TOTAL for %s\n'%(owner,'SiHost' if silicon else 'tcdui'))

    def send(self,sequence,size=HD,owner=42,boundary=0,mode=0,colour=BLUE,valid=True):
        width,height=size;offset=131072;pitch=width*4;raw=pixels(size,colour)
        self.memory[86356:86388]=struct.pack('>8I',0x4f545048,sequence,offset,pitch,width,height,owner,int(valid))
        self.memory[86388:86392]=struct.pack('>I',mode)
        self.memory[offset:offset+len(raw)]=raw
        self.producer.sendto(COMMIT_PACKET.pack(0x4f544650,sequence,offset,pitch,width,height,owner,boundary),('127.0.0.1',self.udp_port))
        return struct.unpack('>2I',self.producer.recv(64))

    def reuse(self):
        self.memory[86356:86388]=bytes(32)
        self.memory[131072:131072+1280*720*4]=bytes(1280*720*4)

    def frame(self,seconds=2):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            result=self.reader.capture_pixels()
            if result:return result
            time.sleep(.02)
        return None

    def close(self):
        if self.reader:self.reader.close()
        if self.process:
            self.process.terminate();self.process.wait(timeout=3)
            self.process.stdout.close();self.process.stderr.close()
        if getattr(self,'producer',None):self.producer.close()
        if self.memory:self.memory.close();self.stream.close()
        self.temporary.cleanup()


class CompletedDrawIntegration(unittest.TestCase):
    def presenter(self,tcp=True):
        presenter=Presenter(tcp);self.addCleanup(presenter.close);return presenter

    def late_hd(self,tcp):
        server=self.presenter(tcp)
        self.assertEqual(server.send(1),(0x4f54414b,1));server.reuse()
        server.role(42)
        frame=server.frame();self.assertIsNotNone(frame)
        self.assertEqual(frame,(pixels(HD),1280*4))

    def test_late_hd_role_releases_original_acked_copy_over_tcp_without_new_draw(self):self.late_hd(True)
    def test_late_hd_role_releases_original_acked_copy_over_exchange_file(self):self.late_hd(False)

    def test_late_sihost_role_releases_completed_original_sd_frame(self):
        server=self.presenter();self.assertEqual(server.send(1,SD,boundary=1,mode=2),(0x4f54414b,1))
        server.reuse();server.role(42,silicon=True)
        self.assertEqual(server.frame(),(pixels(SD),720*4))

    def test_latest_pending_completed_draw_wins_after_role_discovery(self):
        server=self.presenter();server.send(1);server.send(2,colour=GREEN);server.reuse();server.role(42)
        self.assertEqual(server.frame(),(pixels(HD,GREEN),1280*4))

    def test_old_pending_frame_cannot_cross_a_selected_heap_session_change(self):
        server=self.presenter();server.send(1);server.heap('replacement');server.role(42)
        self.assertIsNone(server.frame(.6))
        server.role(43);server.send(2,owner=43,colour=GREEN)
        self.assertEqual(server.frame(),(pixels(HD,GREEN),1280*4))

    def test_invalid_producer_hold_guard_is_never_retained_for_late_release(self):
        server=self.presenter();self.assertEqual(server.send(1,valid=False),(0x4f544552,1));server.role(42)
        self.assertIsNone(server.frame(.6))
        server.send(2);self.assertEqual(server.frame(),(pixels(HD),1280*4))

    def test_missed_draw_does_not_reread_a_long_boot_log(self):
        server=self.presenter();server.role(42)
        self.assertEqual(server.send(1,valid=False),(0x4f544552,1))
        # Same length, no roles: a second full read could not find owner 42.
        server.log.write_text(' '*server.log.stat().st_size)
        self.assertEqual(server.send(2),(0x4f54414b,2))
        self.assertEqual(server.frame(),(pixels(HD),1280*4))

    def test_valid_sd_boot_can_transition_to_original_hd_and_then_black(self):
        server=self.presenter();server.role(42,silicon=True)
        server.send(1,SD,boundary=1,mode=2);self.assertEqual(server.frame(),(pixels(SD),720*4))
        server.role(43);server.send(2,owner=43,colour=GREEN)
        self.assertEqual(server.frame(),(pixels(HD,GREEN),1280*4))
        server.send(3,owner=43,colour=bytes(4))
        self.assertEqual(server.frame(),(bytes(1280*720*4),1280*4))


if __name__=='__main__':unittest.main(verbosity=2)
