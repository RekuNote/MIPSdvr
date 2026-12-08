"""A slow host must not lose the Playpump connection; a stopped one must fail fast."""
import os,shutil,socket,struct,subprocess,sys,tempfile,threading,time,unittest
from pathlib import Path
from unittest import mock

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
HARNESS=r'''
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
struct Playpump {int decoder_fd;unsigned capacity;uint32_t decoder_generation;};
static struct Playpump playpumps[1]={{-1,4096,7}};
DEFINES
BODY
int main(void){return decoder_open(playpumps)?1:0;}
'''


@unittest.skipUnless(sys.platform=='linux' and shutil.which('cc'),'needs a Linux C compiler')
class DecoderPatience(unittest.TestCase):
    def build(self,folder,port):
        text=(ROOT/'native/nexus_decode.h').read_text()
        body=text[text.index('static int decoder_connect(void)'):text.index('static int decoder_control(')]
        body=body.replace('0x0a000202','0x7f000001').replace('OPENTE3_DECODER_PORT',str(port))
        wait=text[text.index('#ifndef OPENTE3_DECODER_WAIT_MS'):];wait=wait[:wait.index('#endif')+6]
        source=Path(folder)/'h.c';source.write_text(HARNESS.replace('DEFINES',wait).replace('BODY',body))
        subprocess.run(['cc','-Wall','-o',str(Path(folder)/'h'),str(source)],check=True)
        return str(Path(folder)/'h')

    def test_reply_after_400_ms_is_accepted(self):
        with tempfile.TemporaryDirectory() as folder,socket.create_server(('127.0.0.1',0)) as server:
            def serve():
                client,_=server.accept()
                with client:
                    client.recv(24,socket.MSG_WAITALL);time.sleep(.4);client.sendall(struct.pack('>I',0));client.recv(1)
            threading.Thread(target=serve,daemon=True).start()
            self.assertEqual(subprocess.run([self.build(folder,server.getsockname()[1])],timeout=10).returncode,0)

    def test_stopped_decoder_fails_at_once(self):
        with socket.create_server(('127.0.0.1',0)) as server:port=server.getsockname()[1]
        with tempfile.TemporaryDirectory() as folder:
            program=self.build(folder,port);began=time.monotonic()
            self.assertEqual(subprocess.run([program],timeout=10).returncode,1)
            self.assertLess(time.monotonic()-began,.3)


@unittest.skipUnless(sys.platform=='linux','Linux process priorities')
class BackgroundPriority(unittest.TestCase):
    def test_child_runs_at_low_priority(self):
        import linux_backend
        child=subprocess.Popen(['sleep','5'])
        try:
            linux_backend.background(child)
            self.assertEqual(os.getpriority(os.PRIO_PROCESS,child.pid),10)
        finally:child.kill();child.wait()

    def test_exited_child_is_ignored(self):
        import linux_backend
        with mock.patch.object(linux_backend.os,'setpriority',side_effect=ProcessLookupError):
            linux_backend.background(mock.Mock(pid=1))


if __name__=='__main__':unittest.main()
