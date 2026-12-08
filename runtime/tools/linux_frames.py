"""Lossless transport of completed original firmware frames; no disk handoff."""
import socket,struct,threading,zlib

HEADER=struct.Struct('>4s6I')
REQUEST=struct.Struct('>I')
MAX_FRAME=1280*720*4

def read_exact(connection,size):
    data=bytearray()
    while len(data)<size:
        part=connection.recv(size-len(data))
        if not part:raise ConnectionError('Frame connection closed')
        data.extend(part)
    return bytes(data)

class FrameServer:
    def __init__(self,port):
        self.condition=threading.Condition();self.frame=None;self.closed=False
        self.encode_lock=threading.Lock();self.encoded=None
        self.socket=socket.socket();self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        self.socket.bind(('127.0.0.1',port));self.socket.listen(4);self.socket.settimeout(.2)
        threading.Thread(target=self.accept,daemon=True).start()
    def publish(self,pixels,width,height,generation):
        with self.condition:
            self.frame=(pixels,width,height,generation);self.condition.notify_all()
    def accept(self):
        while not self.closed:
            try:connection,_=self.socket.accept()
            except socket.timeout:continue
            except OSError:return
            threading.Thread(target=self.client,args=(connection,),daemon=True).start()
    def client(self,connection):
        with connection:
            connection.settimeout(5)
            connection.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
            try:
                while not self.closed:
                    previous=REQUEST.unpack(read_exact(connection,REQUEST.size))[0]
                    with self.condition:
                        self.condition.wait_for(lambda:self.closed or self.frame and self.frame[3]!=previous,timeout=.5)
                        if self.closed:return
                        frame=self.frame
                    if frame is None or frame[3]==previous:
                        connection.sendall(HEADER.pack(b'OTLF',1,0,0,previous,0,0));continue
                    pixels,width,height,generation=frame
                    with self.encode_lock:
                        if self.encoded is None or self.encoded[0]!=generation:
                            # Local only, so store rather than compress: level 1
                            # cost a slow machine over 100 ms for each menu draw.
                            self.encoded=(generation,zlib.compress(pixels,0))
                        compressed=self.encoded[1]
                    connection.sendall(HEADER.pack(b'OTLF',1,width,height,generation,len(compressed),len(pixels))+compressed)
            except (OSError,ValueError,ConnectionError):return
    def close(self):
        with self.condition:self.closed=True;self.condition.notify_all()
        self.socket.close()

class LinuxFramebuffer:
    def __init__(self,port=11413):
        self.connection=socket.create_connection(('127.0.0.1',port),timeout=2)
        self.connection.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        self.connection.settimeout(2);self.previous=0;self.completed_frames=0
        self.width,self.height=1280,720
    def capture_pixels(self):
        self.connection.sendall(REQUEST.pack(self.previous))
        magic,version,width,height,generation,length,raw_length=HEADER.unpack(read_exact(self.connection,HEADER.size))
        if (magic,version)!=(b'OTLF',1):raise ValueError('Unexpected Linux frame protocol')
        if not length and not width and not height:return None
        if (width,height) not in ((1280,720),(720,480)) or raw_length!=width*height*4 or not 0<length<=MAX_FRAME+65536:
            raise ValueError('Invalid Linux frame dimensions')
        decoder=zlib.decompressobj()
        pixels=decoder.decompress(read_exact(self.connection,length),raw_length+1)
        if len(pixels)!=raw_length or not decoder.eof or decoder.unused_data:raise ValueError('Invalid Linux frame payload')
        self.previous=generation;self.completed_frames=generation//2;self.width,self.height=width,height
        return pixels,width*4
    def close(self):self.connection.close()
