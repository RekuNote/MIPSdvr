"""Real TCP/pipe traffic, including delayed connect and a closed peer."""
import array,fcntl,os,shutil,socket,subprocess,sys,tempfile,threading,time,unittest
from pathlib import Path

@unittest.skipUnless(shutil.which('cc'),'A native C compiler is required')
class ForwardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();cls.exe=str(Path(cls.temp.name)/'forward')
        source=Path(__file__).resolve().parents[1]/'native/mind_forward.c'
        subprocess.run(['cc','-O2','-Wall','-Wextra','-Werror',str(source),'-o',cls.exe],check=True)
    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()
    def server(self,port,delay,received):
        time.sleep(delay)
        with socket.socket() as server:
            server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);server.bind(('127.0.0.1',port));server.listen()
            with server.accept()[0] as client:
                data=bytearray()
                while part:=client.recv(65536):data.extend(part)
                received.append(bytes(data));client.sendall(data)
    def port(self):
        with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
    def exchange(self,data,delay):
        port=self.port();received=[];worker=threading.Thread(target=self.server,args=(port,delay,received));worker.start()
        with subprocess.Popen([self.exe,'127.0.0.1',str(port)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as child:
            result,error=child.communicate(data,timeout=8)
            self.assertEqual(child.returncode,0,error)
        worker.join(2);self.assertEqual(received,[data]);self.assertEqual(result,data)
    def test_large_duplex_stream_and_half_close(self):self.exchange(bytes(range(256))*4096,0)
    def test_command_waits_in_pipe_until_initial_connection(self):
        port=self.port();received=[];worker=threading.Thread(target=self.server,args=(port,.6,received));worker.start()
        with subprocess.Popen([self.exe,'127.0.0.1',str(port)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as child:
            data=b'one non-idempotent command\n';child.stdin.write(data);child.stdin.flush();time.sleep(.15)
            unread=array.array('i',[0]);fcntl.ioctl(child.stdin.fileno(),0x541B,unread,True)
            self.assertEqual(unread[0],len(data))
            output,error=child.communicate(timeout=8);self.assertEqual(child.returncode,0,error);self.assertEqual(output,data)
        worker.join(2);self.assertEqual(received,[data])
    def test_peer_close_never_reconnects(self):
        port=self.port();calls=[];ready=threading.Event()
        def close_peer():
            with socket.socket() as s:
                s.bind(('127.0.0.1',port));s.listen();s.settimeout(1);ready.set()
                with s.accept()[0] as c:calls.append(c.recv(32))
                try:
                    extra,_=s.accept();extra.close();calls.append(b'reconnected')
                except socket.timeout:pass
        worker=threading.Thread(target=close_peer);worker.start();ready.wait(2)
        with subprocess.Popen([self.exe,'127.0.0.1',str(port)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as child:child.communicate(b'command',timeout=5)
        worker.join(2);self.assertEqual(calls,[b'command'])

if __name__=='__main__':unittest.main()
