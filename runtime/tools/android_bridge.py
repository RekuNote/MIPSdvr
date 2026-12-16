"""Unprivileged SDL client of the service-owned Android presenter."""
import collections,json,os,queue,socket,threading,time
from pathlib import Path
from youtube_app import FRAME
from android_access import folder

class Surface:
    application='android'
    def __init__(self,data,report=print,mute=False):
        self.data=Path(data);self.endpoint=folder(data);self.report=report
        self.folder=Path(os.environ.get('XDG_RUNTIME_DIR',str(Path.home()/'.cache')))/'opentivo-android-viewer'
        self.active=False;self.generation=0;self.pixels=None;self.size=None
        self.events=queue.Queue(8);self.frames=queue.Queue(2);self.native=[]
        self.closed=threading.Event();self.connection=None;self.next_connect=0
        self.received=0;self.consumed=0;self.replaced=0;self.state_messages=0
    def launch_due(self):return False
    def _read(self,connection):
        def exact(size):
            raw=bytearray()
            while len(raw)<size:
                block=connection.recv(size-len(raw))
                if not block:raise EOFError
                raw.extend(block)
            return bytes(raw)
        try:
            while not self.closed.is_set():
                magic,w,h,size=FRAME.unpack(exact(FRAME.size))
                if magic==b'OTAD':
                    if (w,h,size)!=(1280,720,1280*720*4):raise ValueError('Invalid Android frame')
                    value=exact(size);self.received+=1
                    if self.frames.full():self.frames.get_nowait();self.replaced+=1
                    self.frames.put_nowait(value)
                elif magic in (b'OTAS',b'OTAN') and w==h==0 and size<=4096:
                    self.events.put((magic,exact(size)),timeout=.5)
                else:raise ValueError('Invalid Android presentation message')
        except (OSError,EOFError,ValueError,queue.Full):pass
        finally:
            connection.close()
            if self.connection is connection:self.connection=None
            try:self.events.put_nowait((b'OTAS',b'{"active":false}'))
            except queue.Full:pass
    def update(self):
        changed=False;now=time.monotonic()
        if self.connection is None and now>=self.next_connect and not self.closed.is_set():
            self.next_connect=now+1
            try:
                if not (self.endpoint/'control/ready.json').is_file():raise FileNotFoundError
                connection=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);connection.settimeout(.1)
                connection.connect(str(self.endpoint/'frames.sock'));connection.settimeout(None)
                self.connection=connection
                threading.Thread(target=self._read,args=(connection,),daemon=True,name='Android service frames').start()
            except OSError:
                if 'connection' in locals():connection.close()
        while not self.events.empty():
            magic,raw=self.events.get_nowait()
            if magic==b'OTAN':self.native.append(raw.decode('ascii'))
            else:
                value=json.loads(raw);active=value.get('active') is True
                if active:self.folder.mkdir(mode=0o700,parents=True,exist_ok=True)
                if type(value.get('generation')) is int:self.state_messages+=1
                generation=value.get('generation',self.generation)
                if active!=self.active or generation!=self.generation:
                    self.active=active;self.generation=generation;self.pixels=None;self.size=None;changed=True
        if not self.active:
            while not self.frames.empty():self.frames.get_nowait()
        elif not self.frames.empty():
            self.pixels=self.frames.get_nowait();self.size=(1280,720);self.consumed+=1;changed=True
        return changed
    def send(self,value):
        if not self.active:return False
        from android_surface import _service_request
        return _service_request(value,self.data)
    def button(self,key):return self.send({'action':'button','key':key})
    def text(self,value):return self.send({'action':'text','text':value})
    def stop(self):self.button('EXIT')
    def native_buttons(self):value=self.native;self.native=[];return value
    def stats(self):return {'application':'android','received_frames':self.received,'consumed_frames':self.consumed,'replaced_frames':self.replaced,'service_state_messages':self.state_messages}
    def close(self):
        self.stop();self.closed.set()
        if self.connection:
            try:self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            self.connection.close();self.connection=None
