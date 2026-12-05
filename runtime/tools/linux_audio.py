"""Relay original Nexus PCM losslessly to the Windows audio device.

PCM channel numbers are allocated dynamically. Channel zero can carry UI
effects or music; the native adapter suppresses the identified HPK comfort-
noise producer before channel allocation, so every emitted channel is relayed.
"""
import argparse,array,json,queue,socket,struct,threading,time
from pathlib import Path
from firmware_audio import decode

class Relay:
    def __init__(self,stats):self.clients=[];self.lock=threading.Lock();self.stats=stats;self.counts={}
    def accept(self,server):
        while True:
            connection,_=server.accept();connection.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1);connection.settimeout(1)
            pending=queue.Queue(maxsize=256)
            with self.lock:self.clients.append(pending)
            threading.Thread(target=self.send,args=(connection,pending),daemon=True).start()
    def send(self,connection,pending):
        try:
            with connection:
                while True:
                    packet=pending.get();connection.sendall(struct.pack('>I',len(packet))+packet)
        except OSError:pass
        finally:
            with self.lock:self.clients.remove(pending)
    def run(self):
        with socket.socket() as tcp,socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
            tcp.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);tcp.bind(('127.0.0.1',11415));tcp.listen(4)
            udp.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,1024*1024);udp.bind(('127.0.0.1',11403))
            threading.Thread(target=self.accept,args=(tcp,),daemon=True).start();last=0
            print('OPENTE3_AUDIO_RELAY_READY port=11415',flush=True)
            while True:
                packet,_=udp.recvfrom(65536)
                try:channel,sequence,fmt,pcm=decode(packet)
                except ValueError:continue
                row=self.counts.setdefault(str(channel),dict(packets=0,bytes=0,peak=0,format=fmt,dropped=0))
                row['packets']+=1;row['bytes']+=len(pcm)
                if fmt[1]==16:
                    samples=array.array('h',pcm);row['peak']=max(row['peak'],max(map(abs,samples),default=0))
                with self.lock:
                    for pending in self.clients:
                        try:pending.put_nowait(packet)
                        except queue.Full:row['dropped']+=1
                if time.monotonic()-last>1:
                    self.stats.write_text(json.dumps(self.counts,indent=2));last=time.monotonic()

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('--stats',type=Path,required=True)
    Relay(cli.parse_args().stats).run()
