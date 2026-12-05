"""In-memory decoded hardware video plane transport, alongside original OSD."""
import json,socket,struct,threading,zlib
from linux_frames import read_exact

HEADER=struct.Struct('>4sIII')
class VideoServer:
    def __init__(self,port=11414):
        self.condition=threading.Condition();self.frame=None;self.sequence=0;self.encoded=None;self.lock=threading.Lock()
        self.closed=False
        self.server=socket.socket();self.server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        self.server.bind(('127.0.0.1',port));self.server.listen(4);self.server.settimeout(.2)
        threading.Thread(target=self.accept,daemon=True).start()
    def publish(self,frame):
        with self.condition:self.sequence+=1;self.frame=frame;self.condition.notify_all()
    def accept(self):
        while not self.closed:
            try:connection,_=self.server.accept()
            except socket.timeout:continue
            except OSError:return
            threading.Thread(target=self.client,args=(connection,),daemon=True).start()
    def close(self):
        with self.condition:self.closed=True;self.condition.notify_all()
        self.server.close()
    def client(self,connection):
        with connection:
            connection.settimeout(5);connection.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
            try:
                while not self.closed:
                    previous=struct.unpack('>I',read_exact(connection,4))[0]
                    with self.condition:
                        self.condition.wait_for(lambda:self.closed or self.frame is not None and self.sequence!=previous,timeout=.1)
                        if self.closed:return
                        sequence,frame=self.sequence,self.frame
                    if frame is None or sequence==previous:
                        connection.sendall(HEADER.pack(b'OTLV',previous,0,0));continue
                    with self.lock:
                        if self.encoded is None or self.encoded[0]!=sequence:
                            meta=json.dumps({k:v for k,v in frame.items() if k!='pixels'}).encode()
                            self.encoded=(sequence,meta,zlib.compress(frame['pixels'],1))
                        _,meta,pixels=self.encoded
                    connection.sendall(HEADER.pack(b'OTLV',sequence,len(meta),len(pixels))+meta+pixels)
            except (OSError,ConnectionError,ValueError):return

class LinuxVideoPlane:
    def __init__(self,port=11414):self.port=port;self.socket=None;self.sequence=0;self.latest=None
    def capture(self):
        try:
            if self.socket is None:
                self.socket=socket.create_connection(('127.0.0.1',self.port),timeout=.1)
                self.socket.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1);self.socket.settimeout(1)
            self.socket.sendall(struct.pack('>I',self.sequence))
            magic,sequence,meta_size,data_size=HEADER.unpack(read_exact(self.socket,HEADER.size))
            if magic!=b'OTLV' or meta_size>4096 or data_size>3840*2160*4+65536:raise ValueError('Invalid video transport')
            if not meta_size:return None
            frame=json.loads(read_exact(self.socket,meta_size));width,height=frame['size']
            if not 0<=width<=3840 or not 0<=height<=2160 or frame['pitch']!=width*4:raise ValueError('Invalid video dimensions')
            decoder=zlib.decompressobj();expected=width*height*4 if frame['visible'] else 0
            pixels=decoder.decompress(read_exact(self.socket,data_size),expected+1)
            if len(pixels)!=expected or not decoder.eof:raise ValueError('Invalid video pixels')
            frame['pixels']=pixels;frame['size']=tuple(frame['size']);self.sequence=sequence;self.latest=frame;return frame
        except (OSError,ValueError,ConnectionError):self.close();return None
    def close(self):
        if self.socket:self.socket.close()
        self.socket=None;self.sequence=0
