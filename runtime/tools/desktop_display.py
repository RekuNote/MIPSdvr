"""Paired, bounded 30 fps view of the appliance's actual X11 display.

This captures the presented desktop, including the original firmware pixels
and video. It does not rebuild a TiVo screen or open another media source.
"""
import contextlib,json,math,os,re,select,socket,subprocess,sys,threading,time
from pathlib import Path

BOUNDARY='OpenTiVoDisplay'
FPS=30
WIDTH,HEIGHT=1280,720
MAX_FRAME=2*1024*1024
MAX_HEADER=8192

class DisplayUnavailable(Exception):pass
class DisplayBusy(Exception):pass

def bounded(path,maximum):
    with path.open('rb') as stream:value=stream.read(maximum+1)
    if len(value)>maximum:raise DisplayUnavailable('Display state is invalid')
    return value

def process_start(proc):
    fields=bounded(proc/'stat',8192).decode().rsplit(')',1)[1].split()
    if fields[0]=='Z':raise DisplayUnavailable('The display is not running')
    return fields[19]

class Target:
    def __init__(self,data,proc_root=Path('/proc')):
        self.ready=Path(data)/'youtube/control/ready.json'
        if self.ready.is_symlink():raise DisplayUnavailable('Display state is invalid')
        raw=bounded(self.ready,4096);value=json.loads(raw)
        pid=value.get('pid')
        if value.get('protocol')!=1 or type(pid)is not int or not 1<=pid<=4194304:
            raise DisplayUnavailable('Display state is invalid')
        self.proc=Path(proc_root)/str(pid);self.start=process_start(self.proc)
        uid=self.proc.stat().st_uid
        if uid==0 or self.ready.stat().st_uid!=uid or value.get('start')!=self.start:
            raise DisplayUnavailable('Display state is invalid')
        arguments=bounded(self.proc/'cmdline',16384).split(b'\0')
        expected=b'/opt/opente3/project/tools/view_debian_translation.py'
        if expected not in arguments or b'--kiosk' not in arguments:
            raise DisplayUnavailable('The appliance display is not available')
        executable=(self.proc/'exe').resolve().name
        if not re.fullmatch(r'python3(?:\.\d+)?',executable):
            raise DisplayUnavailable('The appliance display is not available')
        environment={}
        for item in bounded(self.proc/'environ',131072).split(b'\0'):
            key,separator,value=item.partition(b'=')
            if separator and key in (b'DISPLAY',b'XAUTHORITY'):
                environment[key.decode('ascii')]=value.decode('utf-8')
        display=environment.get('DISPLAY','')
        if not re.fullmatch(r':[0-9]{1,3}(?:\.[0-9]{1,2})?',display):
            raise DisplayUnavailable('A local display is not available')
        authority=environment.get('XAUTHORITY')
        if authority:
            path=Path(authority)
            if not path.is_absolute() or not path.is_file() or path.stat().st_size>1024*1024 or path.stat().st_uid not in (0,uid):
                raise DisplayUnavailable('Display access is not available')
        import pwd
        self.env={'PATH':'/usr/bin:/bin','LC_ALL':'C','HOME':pwd.getpwuid(uid).pw_dir,
                  'PYTHONPATH':'/opt/opente3/project/tools',**environment}
        self.display=display;self.raw=raw
        if not self.current():raise DisplayUnavailable('The display changed')

    def current(self):
        try:return bounded(self.ready,4096)==self.raw and process_start(self.proc)==self.start
        except (OSError,ValueError,IndexError,DisplayUnavailable):return False

    def geometry(self):
        # A separate, short-lived process supplies XAUTHORITY without changing
        # the threaded API's environment or sharing an Xlib connection.
        command=[sys.executable,'-c',
            'import json; from display_policy import root_size; print(json.dumps(root_size()))']
        result=subprocess.run(command,env=self.env,stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=4,check=False)
        if result.returncode or len(result.stdout)>128:raise DisplayUnavailable('The display is not available')
        value=json.loads(result.stdout)
        if not isinstance(value,list) or len(value)!=2 or any(type(x)is not int or not 1<=x<=8192 for x in value) or value[0]*value[1]>33554432:
            raise DisplayUnavailable('Display dimensions are unsupported')
        return value

def command(target,size,ffmpeg='/usr/bin/ffmpeg'):
    width,height=size
    if type(width)is not int or type(height)is not int or not 1<=width<=8192 or not 1<=height<=8192 or width*height>33554432:
        raise DisplayUnavailable('Display dimensions are unsupported')
    return [ffmpeg,'-hide_banner','-loglevel','error','-nostdin','-filter_threads','1',
        '-f','x11grab','-framerate',str(FPS),'-draw_mouse','0','-video_size',f'{width}x{height}',
        '-i',target.display+'+0,0','-an','-vf',
        'scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1',
        '-c:v','mjpeg','-pix_fmt','yuvj420p','-q:v','5','-threads','2','-f','mpjpeg','pipe:1']

def jpeg_dimensions(value):
    if not value.startswith(b'\xff\xd8') or not value.endswith(b'\xff\xd9'):
        raise DisplayUnavailable('Invalid display frame')
    at=2
    while at<len(value)-2:
        if value[at]!=255:raise DisplayUnavailable('Invalid display frame')
        while at<len(value) and value[at]==255:at+=1
        if at>=len(value):break
        marker=value[at];at+=1
        if marker in (0xd8,0x01) or 0xd0<=marker<=0xd7:continue
        if marker in (0xd9,0xda):break
        if at+2>len(value):break
        length=int.from_bytes(value[at:at+2],'big')
        if length<2 or at+length>len(value):break
        if marker in (0xc0,0xc1,0xc2):
            if length<8:break
            height=int.from_bytes(value[at+3:at+5],'big');width=int.from_bytes(value[at+5:at+7],'big')
            if 1<=width<=WIDTH and 1<=height<=HEIGHT:return width,height
            break
        at+=length
    raise DisplayUnavailable('Invalid display frame')

class MjpegReader:
    """Read FFmpeg's length-delimited parts; entropy marker bytes are opaque."""
    def __init__(self,read):self.read=read;self.buffer=bytearray()
    def exact(self,size):
        while len(self.buffer)<size:
            chunk=self.read(min(65536,size-len(self.buffer)))
            if not chunk:raise DisplayUnavailable('The display stream ended')
            self.buffer.extend(chunk)
        value=bytes(self.buffer[:size]);del self.buffer[:size];return value
    def line(self,maximum):
        while True:
            end=self.buffer.find(b'\r\n')
            if end>=0:
                if end>maximum:raise DisplayUnavailable('Invalid display frame header')
                value=bytes(self.buffer[:end]);del self.buffer[:end+2];return value
            if len(self.buffer)>maximum:raise DisplayUnavailable('Invalid display frame header')
            chunk=self.read(min(4096,maximum+2-len(self.buffer)))
            if not chunk:raise DisplayUnavailable('The display stream ended')
            self.buffer.extend(chunk)
    def frame(self):
        line=self.line(128)
        if not line:line=self.line(128)
        if line!=b'--ffmpeg':raise DisplayUnavailable('Invalid display boundary')
        headers={};total=0
        for _ in range(12):
            line=self.line(MAX_HEADER-total);total+=len(line)+2
            if not line:break
            key,separator,value=line.partition(b':');key=key.strip().lower()
            if not separator or key in headers or total>MAX_HEADER:raise DisplayUnavailable('Invalid display frame header')
            headers[key]=value.strip()
        else:raise DisplayUnavailable('Invalid display frame header')
        size=headers.get(b'content-length',b'')
        if headers.get(b'content-type',b'').lower()!=b'image/jpeg' or not re.fullmatch(b'[0-9]{1,7}',size):
            raise DisplayUnavailable('Invalid display frame header')
        length=int(size)
        if not 4<=length<=MAX_FRAME:raise DisplayUnavailable('Display frame is too large')
        value=self.exact(length);jpeg_dimensions(value)
        return value

def disconnected(connection):
    try:
        if not select.select([connection],[],[],0)[0]:return False
        return not connection.recv(1,socket.MSG_PEEK|getattr(socket,'MSG_DONTWAIT',0))
    except (OSError,ValueError):return True

class Capture:
    def __init__(self,target,connection,popen=subprocess.Popen,clock=time.monotonic):
        self.target=target;self.connection=connection;self.clock=clock;self.closed=False;self.check_at=0
        self.process=popen(command(target,target.geometry()),env=target.env,stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0,close_fds=True)
        self.reader=MjpegReader(self.read)
    def read(self,size):
        deadline=self.clock()+5
        while self.clock()<deadline:
            if self.closed or disconnected(self.connection):raise DisplayUnavailable('The display viewer disconnected')
            if self.clock()>=self.check_at:
                self.check_at=self.clock()+1
                if not self.target.current():raise DisplayUnavailable('The display changed')
            ready=select.select([self.process.stdout],[],[],.1)[0]
            if ready:return os.read(self.process.stdout.fileno(),size)
            if self.process.poll() is not None:raise DisplayUnavailable('The display capture ended')
        raise DisplayUnavailable('The display capture timed out')
    def frames(self):
        while not self.closed:yield self.reader.frame()
    def close(self):
        if self.closed:return
        self.closed=True
        if self.process.stdout:self.process.stdout.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(timeout=2)

class Display:
    def __init__(self,data,*,target=Target,capture=Capture,clock=time.monotonic):
        self.data=Path(data);self.target=target;self.capture=capture;self.clock=clock
        self.slot=threading.BoundedSemaphore(1)
    @contextlib.contextmanager
    def open(self,connection):
        if not self.slot.acquire(blocking=False):raise DisplayBusy()
        capture=None
        try:
            capture=self.capture(self.target(self.data),connection)
            yield capture
        finally:
            try:
                if capture:capture.close()
            finally:self.slot.release()
    def headers(self,handler):
        handler.send_response(200)
        handler.send_header('Content-Type',f'multipart/x-mixed-replace; boundary={BOUNDARY}')
        handler.send_header('Cache-Control','no-store')
        handler.send_header('Connection','close')
        handler.send_header('X-Display-Frame-Rate',str(FPS))
        handler.end_headers()
    def serve(self,handler,head=False):
        if head:self.headers(handler);return
        try:
            with self.open(handler.connection) as capture:
                frames=capture.frames();first=next(frames)
                handler.connection.settimeout(5);self.headers(handler)
                sequence=0
                for value in _first_then(first,frames):
                    sequence+=1;observed=self.clock()
                    if not math.isfinite(observed):raise DisplayUnavailable('Invalid display clock')
                    header=(f'--{BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(value)}\r\n'
                        f'X-Frame-Sequence: {sequence}\r\nX-Frame-Monotonic: {observed:.9f}\r\n\r\n').encode('ascii')
                    handler.wfile.write(header);handler.wfile.write(value);handler.wfile.write(b'\r\n');handler.wfile.flush()
        except DisplayBusy:return handler.reply(429,{'error':'Remote Display is already open. Close the other display window and try again.'})
        except (OSError,ValueError,KeyError,IndexError,StopIteration,subprocess.SubprocessError,DisplayUnavailable):
            if not handler.response_started:return handler.reply(503,{'error':'The DVR display is not available. Check that its screen is connected, then retry.'})

def _first_then(first,frames):
    yield first
    yield from frames
