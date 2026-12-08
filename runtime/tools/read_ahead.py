"""Keep about a minute of a server-converted film ready in memory.

FFmpeg reads its input at playing speed, so without this a few slow seconds on
a distant or busy server stopped the picture. Same interface as BluRayInput.
"""
import collections,os,re,secrets,socket,threading,time
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request,urlopen

CAPACITY=32*1024*1024
PART_RESUMES=12


def hang_up(response):
    """Wake a blocked reader and tell the server to stop."""
    try:response.fp.raw._sock.shutdown(socket.SHUT_RDWR)
    except (AttributeError,OSError):pass


# The player opens a film twice within seconds. Keep its beginning this long.
KEEP_SECONDS,KEEP_BYTES=25,24*1024*1024


class ReadAhead:
    def __init__(self,url,authorization,timeout,agent='MIPSdvr',capacity=CAPACITY,part=None):
        self.part=part;headers={'Range':f'bytes={part[0]}-{part[1]-1}'} if part else {}
        self.request=Request(url,headers={'Authorization':authorization,'User-Agent':agent,**headers});self.timeout=timeout;self.capacity=capacity
        self.ready=threading.Condition();self.blocks=collections.deque();self.held=0
        self.kept=[];self.kept_bytes=0;self.started=time.monotonic();self.turn=0;self.releases=[]
        self.ended=self.closed=self.failed=False;self.clean_eof=False;self.response=None;self.stdout=None;self.threads=[]

    def open(self):
        self._thread(self._fetch);self._pipe()

    def _thread(self,work,*arguments):
        thread=threading.Thread(target=work,args=arguments,daemon=True);thread.start();self.threads.append(thread)

    def _pipe(self):
        read,write=os.pipe();self.stdout=os.fdopen(read,'rb',buffering=0);release=threading.Event();self.releases.append(release)
        self._thread(self._send,write,self.turn,release)

    def again(self):
        """Start from the first byte for a new reader; False if that is gone.

        The previous reader's pipe stays open and silent until close(), so it
        does not mistake this for the end of the film.
        """
        with self.ready:
            if self.kept is None or self.closed or self.failed:return False
            self.turn+=1;self.blocks.extendleft(reversed(self.kept));self.held+=self.kept_bytes;self.kept=[];self.kept_bytes=0
            self.ready.notify_all()
        self._pipe();return True

    def release_stdout(self):
        if self.stdout:self.stdout.close()

    def _fetch(self):
        count=tries=0
        try:
            while not self.closed:
                try:
                    with urlopen(self.request,timeout=self.timeout) as response:
                        self.response=response
                        if self.part and response.status!=206:raise ValueError('The server ignored the requested part')
                        while not self.closed:
                            data=response.read1(65536)
                            if not data:break
                            count+=len(data);tries=0
                            with self.ready:
                                while self.held>=self.capacity and not self.closed:self.ready.wait()
                                self.blocks.append(data);self.held+=len(data);self.ready.notify_all()
                except (OSError,HTTPException):
                    # Part of a file can continue where it stopped; a
                    # conversion has to be asked for again by its owner.
                    if not self.part or not count or tries>=PART_RESUMES:raise
                if not self.part or count>=self.part[1]-self.part[0]:break
                if self.closed or tries>=PART_RESUMES:raise ConnectionError('The film stopped early')
                tries+=1;time.sleep(min(4,tries-1))
                self.request.add_header('Range',f'bytes={self.part[0]+count}-{self.part[1]-1}')
        except Exception as error:
            # Never the message: it can contain the server's address.
            self.failed=True
            if not self.closed:print(f'OPENTE3_MEDIA_READ_AHEAD_ERROR {type(error).__name__} {getattr(error,"code","")}'.rstrip(),flush=True)
        finally:
            with self.ready:self.ended=True;self.ready.notify_all()

    def _send(self,pipe,turn,release):
        mine=lambda:self.turn==turn and not self.closed
        try:
            while True:
                with self.ready:
                    while not self.blocks and not self.ended and mine():self.ready.wait()
                    if not mine() or not self.blocks:break
                    data=self.blocks.popleft();self.held-=len(data)
                    if self.kept is not None:
                        self.kept.append(data);self.kept_bytes+=len(data)
                        if self.kept_bytes>KEEP_BYTES or time.monotonic()-self.started>KEEP_SECONDS:self.kept=None
                    self.ready.notify_all()
                view=memoryview(data)
                while view:view=view[os.write(pipe,view):]
            if self.turn!=turn:release.wait()
            elif not self.closed:self.clean_eof=not self.failed
        except OSError:pass
        finally:os.close(pipe)

    def close(self):
        with self.ready:self.closed=True;self.blocks.clear();self.held=0;self.kept=None;self.ready.notify_all()
        for release in self.releases:release.set()
        self.release_stdout()
        # Hang up at once so the server stops converting.
        hang_up(self.response)


class BufferedFile:
    # True once the server stayed away: the film did not end, it broke off.
    lost=False
    """The server's original file at a private local address, read ahead.

    FFmpeg can still seek: each range it asks for is passed on and kept about
    32 MB ahead. A dropped connection resumes at the exact byte, so it is no
    longer the end of the film.
    """
    RESUMES=6

    def __init__(self,url,authorization,agent='MIPSdvr',timeout=20,capacity=CAPACITY):
        self.url,self.timeout,self.capacity=url,timeout,capacity;self.closed=False;self.active=set();self.lock=threading.Lock()
        self.recorded={};self.started=time.monotonic();self.users=1
        self.headers={'Authorization':authorization,'User-Agent':agent};owner=self;path='/'+secrets.token_hex(16)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_GET(self):
                if self.path!=path:self.send_error(404);return
                owner.serve(self);self.close_connection=True
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler);self.server.daemon_threads=True
        self.address=f'http://127.0.0.1:{self.server.server_address[1]}{path}'
        threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':.2},name='Buffered film',daemon=True).start()

    HEADS,HEAD_BYTES,RANGE_BYTES=8,3*1024*1024,12*1024*1024

    def again(self):
        """A new reader gets the ranges the first one read from memory."""
        return not self.closed

    def hold(self):
        """Keep the file open for the film's next rewind or forward."""
        with self.lock:self.users+=1

    def _trim(self):
        # A jump needs the file's header and index again, never the old film
        # data. Keep the start of the first ranges only.
        for entry in self.recorded.values():
            entry[3]=False;size=0
            for at,block in enumerate(entry[2]):
                size+=len(block)
                if size>=self.HEAD_BYTES:del entry[2][at+1:];break

    def _record(self,key,data):
        with self.lock:
            entry=self.recorded.get(key)
            if entry is None:return
            # Each range has its own limit: the film's first megabytes must not
            # push out the index that every later jump needs.
            if time.monotonic()-self.started>KEEP_SECONDS or entry[4]>self.RANGE_BYTES:entry[3]=False
            if entry[3]:entry[2].append(data);entry[4]+=len(data)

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
        key=first,last
        with self.lock:
            entry=self.recorded.get(key);past=list(entry[2]) if entry else []
            if time.monotonic()-self.started>KEEP_SECONDS+10:self._trim();past=list(entry[2]) if entry else []
        if past:response=None;status,headers=entry[0],entry[1]
        else:
            try:response=self._open(first,last)
            except HTTPError as error:handler.send_error(error.code);return
            except OSError:handler.send_error(502);return
            status=response.status;headers=[(name,response.headers[name]) for name in ('Content-Type','Content-Length','Content-Range','Accept-Ranges') if response.headers.get(name)]
            if status==206:
                with self.lock:
                    if time.monotonic()-self.started<=KEEP_SECONDS and len(self.recorded)<self.HEADS:self.recorded[key]=[status,headers,[],True,0]
        handler.send_response(status)
        for name,value in headers:handler.send_header(name,value)
        handler.send_header('Connection','close');handler.end_headers()
        length=dict(headers).get('Content-Length');length=int(length) if length else None
        ready=threading.Condition();blocks=collections.deque(past);state={'held':sum(map(len,past)),'ended':False,'stop':False};known=state['held']
        def fetch(response):
            count=known;tries=0
            # FFmpeg usually leaves after the header or index: don't ask the
            # server for what follows until most of it has been read.
            with ready:
                while known and state['held']>known//2 and not state['stop'] and not self.closed:ready.wait(1)
            try:
                while not state['stop'] and not self.closed:
                    try:data=response.read1(65536) if response is not None else b''
                    except (OSError,HTTPException):data=b''
                    if data:
                        count+=len(data);tries=0
                        if not known:self._record(key,data)
                        with ready:
                            while state['held']>=self.capacity and not state['stop']:ready.wait()
                            blocks.append(data);state['held']+=len(data);ready.notify_all()
                        continue
                    if length is None or count>=length or response is not None and response.status!=206 and first+count:break
                    fresh=response is None
                    if response is not None:self._done(response)
                    response=None
                    while response is None and tries<self.RESUMES and not state['stop'] and not self.closed:
                        tries+=1
                        try:response=self._open(first+count,last)
                        except OSError:threading.Event().wait(min(4,tries))
                        else:
                            if response.status!=206:self._done(response);response=None;tries=self.RESUMES
                    if response is None:
                        if not state['stop'] and not self.closed:self.lost=True;print('OPENTE3_MEDIA_RESUME_FAILED',flush=True)
                        break
                    if not fresh:print('OPENTE3_MEDIA_RESUMED',flush=True)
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
        with self.lock:
            self.users-=1
            if self.users>0 or self.closed:return
            self.closed=True;active=list(self.active)
        for response in active:hang_up(response)
        self.server.shutdown();self.server.server_close()
