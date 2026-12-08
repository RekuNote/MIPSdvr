"""Keep about a minute of a server-converted film ready in memory.

FFmpeg reads its input at playing speed, so without this a few slow seconds on
a distant or busy server stopped the picture. Same interface as BluRayInput.
"""
import collections,os,re,secrets,socket,threading
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request,urlopen

CAPACITY=32*1024*1024


def hang_up(response):
    """Wake a blocked reader and tell the server to stop."""
    try:response.fp.raw._sock.shutdown(socket.SHUT_RDWR)
    except (AttributeError,OSError):pass


class ReadAhead:
    def __init__(self,url,authorization,timeout,agent='MIPSdvr',capacity=CAPACITY):
        self.request=Request(url,headers={'Authorization':authorization,'User-Agent':agent});self.timeout=timeout;self.capacity=capacity
        self.ready=threading.Condition();self.blocks=collections.deque();self.held=0
        self.ended=self.closed=self.failed=False;self.clean_eof=False;self.response=None;self.stdout=None;self.threads=[]

    def open(self):
        read,write=os.pipe();self.stdout=os.fdopen(read,'rb',buffering=0)
        for work,arguments in ((self._fetch,()),(self._send,(write,))):
            thread=threading.Thread(target=work,args=arguments,daemon=True);thread.start();self.threads.append(thread)

    def release_stdout(self):
        if self.stdout:self.stdout.close()

    def _fetch(self):
        try:
            with urlopen(self.request,timeout=self.timeout) as response:
                self.response=response
                while not self.closed:
                    data=response.read1(65536)
                    if not data:break
                    with self.ready:
                        while self.held>=self.capacity and not self.closed:self.ready.wait()
                        self.blocks.append(data);self.held+=len(data);self.ready.notify_all()
        except Exception as error:
            # Never the message: it can contain the server's address.
            self.failed=True
            if not self.closed:print(f'OPENTE3_MEDIA_READ_AHEAD_ERROR {type(error).__name__} {getattr(error,"code","")}'.rstrip(),flush=True)
        finally:
            with self.ready:self.ended=True;self.ready.notify_all()

    def _send(self,pipe):
        try:
            while True:
                with self.ready:
                    while not self.blocks and not self.ended and not self.closed:self.ready.wait()
                    if self.closed or not self.blocks:break
                    data=self.blocks.popleft();self.held-=len(data);self.ready.notify_all()
                view=memoryview(data)
                while view:view=view[os.write(pipe,view):]
            self.clean_eof=not self.closed and not self.failed
        except OSError:pass
        finally:os.close(pipe)

    def close(self):
        with self.ready:self.closed=True;self.blocks.clear();self.held=0;self.ready.notify_all()
        self.release_stdout()
        # Hang up at once so the server stops converting.
        hang_up(self.response)


class BufferedFile:
    """The server's original file at a private local address, read ahead.

    FFmpeg can still seek: each range it asks for is passed on and kept about
    32 MB ahead. A dropped connection resumes at the exact byte, so it is no
    longer the end of the film.
    """
    RESUMES=6

    def __init__(self,url,authorization,agent='MIPSdvr',timeout=20,capacity=CAPACITY):
        self.url,self.timeout,self.capacity=url,timeout,capacity;self.closed=False;self.active=set();self.lock=threading.Lock()
        self.headers={'Authorization':authorization,'User-Agent':agent};owner=self;path='/'+secrets.token_hex(16)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_GET(self):
                if self.path!=path:self.send_error(404);return
                owner.serve(self);self.close_connection=True
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler);self.server.daemon_threads=True
        self.address=f'http://127.0.0.1:{self.server.server_address[1]}{path}'
        threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':.2},name='Buffered film',daemon=True).start()

    def _open(self,first,last):
        response=urlopen(Request(self.url,headers={**self.headers,'Range':f'bytes={first}-{"" if last is None else last}'}),timeout=self.timeout)
        with self.lock:self.active.add(response)
        return response

    def _done(self,response):
        with self.lock:self.active.discard(response)
        hang_up(response);response.close()

    def serve(self,handler):
        wanted=re.fullmatch(r'bytes=(\d+)-(\d*)',(handler.headers.get('Range') or 'bytes=0-').strip())
        if not wanted:handler.send_error(416);return
        first=int(wanted[1]);last=int(wanted[2]) if wanted[2] else None
        try:response=self._open(first,last)
        except HTTPError as error:handler.send_error(error.code);return
        except OSError:handler.send_error(502);return
        handler.send_response(response.status)
        for name in ('Content-Type','Content-Length','Content-Range','Accept-Ranges'):
            if response.headers.get(name):handler.send_header(name,response.headers[name])
        handler.send_header('Connection','close');handler.end_headers()
        length=response.headers.get('Content-Length');length=int(length) if length else None
        ready=threading.Condition();blocks=collections.deque();state={'held':0,'ended':False,'stop':False}
        def fetch(response):
            count=0;tries=0
            try:
                while not state['stop'] and not self.closed:
                    try:data=response.read1(65536)
                    except (OSError,HTTPException):data=b''
                    if data:
                        count+=len(data);tries=0
                        with ready:
                            while state['held']>=self.capacity and not state['stop']:ready.wait()
                            blocks.append(data);state['held']+=len(data);ready.notify_all()
                        continue
                    if length is None or count>=length or response.status!=206 and first+count:break
                    self._done(response);response=None
                    while response is None and tries<self.RESUMES and not state['stop'] and not self.closed:
                        tries+=1
                        try:response=self._open(first+count,last)
                        except OSError:threading.Event().wait(min(4,tries))
                        else:
                            if response.status!=206:self._done(response);response=None;tries=self.RESUMES
                    if response is None:print('OPENTE3_MEDIA_RESUME_FAILED',flush=True);break
                    print('OPENTE3_MEDIA_RESUMED',flush=True)
            finally:
                if response is not None:self._done(response)
                with ready:state['ended']=True;ready.notify_all()
        threading.Thread(target=fetch,args=(response,),name='Film read-ahead',daemon=True).start()
        try:
            while True:
                with ready:
                    while not blocks and not state['ended']:ready.wait()
                    if not blocks:break
                    data=blocks.popleft();state['held']-=len(data);ready.notify_all()
                handler.wfile.write(data)
        except OSError:pass
        finally:
            with ready:state['stop']=True;blocks.clear();ready.notify_all()

    def close(self):
        if self.closed:return
        self.closed=True
        with self.lock:active=list(self.active)
        for response in active:hang_up(response)
        self.server.shutdown();self.server.server_close()
