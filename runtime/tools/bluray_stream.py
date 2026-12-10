"""Private Range-backed Blu-ray input for the original media gateway.

Credentials stay in this process. The host reader receives numeric seek/runtime
arguments and disc blocks, then returns the selected playlist's M2TS bytes.
No public HTTP endpoint, full-image download, disk cache or native-state write.
"""
import collections,hashlib,http.client,json,os,queue,re,select,socket,struct,subprocess,threading,time
from pathlib import Path
from urllib.parse import urlencode,urlsplit
from app_identity import user_agent

INDEX_CHUNK=64*1024
STREAM_CHUNK=2*1024*1024
INDEX_TIMEOUT=20
READ_TIMEOUT=12
HTTP_TIMEOUT=8
INDEX_TTL=300
_INDEX_LOCK=threading.RLock()
_INDEX_CACHE=collections.OrderedDict()
REQUEST,META,SAMPLE,FINAL,READY,DATA,FAILED,START=1,2,3,4,5,10,11,12

class BluRayError(OSError):
    """A fixed local reason, never a remote URL, body or exception message."""

def _fail(reason):raise BluRayError(reason)

def _index_get(key,base,now=None):
    now=time.monotonic() if now is None else now
    with _INDEX_LOCK:
        for old in list(_INDEX_CACHE):
            if _INDEX_CACHE[old]['expires']<=now:del _INDEX_CACHE[old]
        store=_INDEX_CACHE.get(key)
        if not store:return None
        _INDEX_CACHE.move_to_end(key)
        return store['blocks'].get(base)

def _index_commit(key,blocks,validator,now=None):
    now=time.monotonic() if now is None else now
    with _INDEX_LOCK:
        store=_INDEX_CACHE.get(key)
        previous=store['blocks'] if store and store['expires']>now and store.get('validator')==validator else {}
        rows=collections.OrderedDict(previous)
        for base,data in blocks.items():rows[base]=data;rows.move_to_end(base)
        while sum(map(len,rows.values()))>2*1024*1024:rows.popitem(last=False)
        _INDEX_CACHE[key]={'blocks':rows,'expires':now+INDEX_TTL,'validator':validator}
        _INDEX_CACHE.move_to_end(key)
        while len(_INDEX_CACHE)>2:_INDEX_CACHE.popitem(last=False)

def _index_forget(key):
    with _INDEX_LOCK:_INDEX_CACHE.pop(key,None)

def _index_validator(key):
    with _INDEX_LOCK:
        store=_INDEX_CACHE.get(key)
        return store.get('validator') if store and store['expires']>time.monotonic() else None

def _source_key(client,identity,source):
    values=[str(client.url),str(getattr(client,'user_id','')),str(client.authorization),identity,
            source['Id'],source['Size'],str(source.get('ETag')or''),str(source.get('DateModified')or source.get('LastModified')or'')]
    return hashlib.sha256(json.dumps(values,ensure_ascii=True,separators=(',',':')).encode()).digest()

class _Entry:
    def __init__(self,key,base,size,phase):self.key=key;self.base=base;self.size=size;self.phase=phase;self.ready=threading.Event();self.data=None;self.error=None

class _CancelConnect:
    """A DNS/connect that finishes after close must never send auth headers."""
    def connect(self):
        if self._disc_cancel.is_set():_fail('disc_cancelled')
        super().connect()
        if self._disc_cancel.is_set():
            try:
                if self.sock:self.sock.shutdown(socket.SHUT_RDWR)
            except Exception:pass
            super().close();_fail('disc_cancelled')
    def send(self,data):
        if self._disc_cancel.is_set():_fail('disc_cancelled')
        return super().send(data)

class _HttpConnection(_CancelConnect,http.client.HTTPConnection):pass
class _HttpsConnection(_CancelConnect,http.client.HTTPSConnection):pass

class _Ranges:
    def __init__(self,client,identity,source,*,connection_factory=None,clock=time.monotonic):
        parsed=urlsplit(str(client.url))
        if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:_fail('disc_origin_invalid')
        if str(source.get('VideoType','')).lower()!='iso' or str(source.get('IsoType','')).lower()!='bluray':_fail('disc_kind_unsupported')
        if not re.fullmatch(r'[0-9a-fA-F]{32}',identity) or not re.fullmatch(r'[0-9a-fA-F]{32}',str(source.get('Id',''))):_fail('disc_identity_invalid')
        size=source.get('Size')
        if type(size)is not int or size<=0 or size%2048 or size>2147483647*2048:_fail('disc_size_invalid')
        from media_server_http import request_url
        address=urlsplit(request_url(client,'Videos/'+identity+'/stream',static='true',mediaSourceId=source['Id']))
        if (address.scheme,address.hostname,address.port)!=(parsed.scheme,parsed.hostname,parsed.port):_fail('disc_origin_invalid')
        self.parsed=parsed;self.path=address.path+('?' + address.query if address.query else '')
        self.authorization=str(client.authorization);self.agent=user_agent();self.size=size;self.key=_source_key(client,identity,source);self.clock=clock
        self.started=clock();self.phase='index';self.closed=threading.Event();self.lock=threading.RLock();self.entries=collections.OrderedDict();self.pending_index=collections.OrderedDict()
        self.jobs=queue.PriorityQueue(maxsize=4);self.sequence=0;self.connections=set();self.responses=set();self.etag=_index_validator(self.key);self.index_gets=0;self.index_bytes=0;self.index_cache_hit=False
        self.factory=connection_factory;self.workers=[]
    def start(self):
        for ordinal in range(2):
            worker=threading.Thread(target=self._worker,name='opente3-disc-range-'+str(ordinal),daemon=True);self.workers.append(worker);worker.start()
    def _connection(self,timeout):
        if self.factory:return self.factory(self.parsed,timeout)
        kind=_HttpsConnection if self.parsed.scheme=='https' else _HttpConnection
        connection=kind(self.parsed.hostname,self.parsed.port,timeout=timeout);connection._disc_cancel=self.closed
        return connection
    def _check(self):
        if self.closed.is_set():_fail('disc_cancelled')
        if self.phase=='index' and self.clock()-self.started>=INDEX_TIMEOUT:_fail('disc_index_timeout')
    def _fetch(self,entry,connection):
        self._check();timeout=HTTP_TIMEOUT
        with self.lock:
            if entry.phase=='index':
                if self.index_gets>=64 or self.index_bytes+entry.size>16*1024*1024:_fail('disc_index_budget')
                self.index_gets+=1;timeout=min(10,INDEX_TIMEOUT-(self.clock()-self.started))
                if timeout<=0:_fail('disc_index_timeout')
        deadline=self.clock()+timeout;connection.timeout=timeout
        if connection.sock:connection.sock.settimeout(timeout)
        end=min(self.size,entry.base+entry.size)-1;length=end-entry.base+1
        headers={'Authorization':self.authorization,'User-Agent':self.agent,'Range':f'bytes={entry.base}-{end}','Accept-Encoding':'identity'}
        with self.lock:
            if self.etag and not self.etag.startswith('W/'):headers['If-Range']=self.etag
        self._check();connection.request('GET',self.path,headers=headers)
        response=connection.getresponse()
        with self.lock:self.responses.add(response)
        try:
            self._check()
            if response.status!=206:_fail('disc_range_status')
            if response.getheader('Content-Range')!=f'bytes {entry.base}-{end}/{self.size}':_fail('disc_range_invalid')
            if str(response.getheader('Content-Encoding','identity')).lower() not in ('','identity'):_fail('disc_range_encoding')
            count=response.getheader('Content-Length')
            if count is not None and count!=str(length):_fail('disc_range_length')
            tag=response.getheader('ETag')
            with self.lock:
                if tag and len(tag)>256:_fail('disc_validator_invalid')
                if self.etag is not None and tag!=self.etag:_index_forget(self.key);_fail('disc_representation_changed')
                if tag:self.etag=tag
            output=bytearray()
            while len(output)<length:
                self._check();remaining=deadline-self.clock()
                if remaining<=0:_fail('disc_range_timeout')
                active=connection.sock or getattr(getattr(getattr(response,'fp',None),'raw',None),'_sock',None)
                if active:active.settimeout(remaining)
                data=response.read1(min(65536,length-len(output)))
                if not data:_fail('disc_range_short')
                output.extend(data)
            raw=bytes(output)
            with self.lock:
                if entry.phase=='index':
                    self.index_bytes+=len(raw);self.pending_index[entry.base]=raw
                    while sum(map(len,self.pending_index.values()))>2*1024*1024:self.pending_index.popitem(last=False)
            return raw
        finally:
            with self.lock:self.responses.discard(response)
            response.close()
    def _worker(self):
        connection=None
        try:
            while not self.closed.is_set():
                try:unused,unused_sequence,entry=self.jobs.get(timeout=.1)
                except queue.Empty:continue
                try:
                    if entry.ready.is_set():continue
                    if connection is None:
                        connection=self._connection(HTTP_TIMEOUT)
                        with self.lock:self.connections.add(connection)
                    entry.data=self._fetch(entry,connection)
                except BluRayError as error:entry.error=str(error)
                except (TimeoutError,socket.timeout):entry.error='disc_range_timeout'
                except Exception:entry.error='disc_range_network_error'
                finally:
                    entry.ready.set();self.jobs.task_done()
                if entry.error:
                    try:connection.close()
                    except Exception:pass
                    with self.lock:self.connections.discard(connection)
                    connection=None
        finally:
            if connection:
                try:connection.close()
                except Exception:pass
                with self.lock:self.connections.discard(connection)
    def _entry(self,base,priority):
        self._check();size=INDEX_CHUNK if self.phase=='index' else STREAM_CHUNK;key=(self.phase,base)
        with self.lock:
            entry=self.entries.get(key)
            if entry:self.entries.move_to_end(key);return entry
            limit=32 if self.phase=='index' else 8
            while len(self.entries)>=limit:
                old=next((name for name,row in self.entries.items() if row.ready.is_set()),None)
                if old is None:
                    if priority:return None
                    _fail('disc_buffer_bound')
                self.entries.pop(old)
            entry=_Entry(key,base,size,self.phase);self.entries[key]=entry
            if self.phase=='index':
                cached=_index_get(self.key,base)
                if cached is not None:entry.data=cached;entry.ready.set();self.index_cache_hit=True;return entry
            self.sequence+=1;job=(priority,self.sequence,entry)
            try:self.jobs.put_nowait(job)
            except queue.Full:
                self.entries.pop(key,None)
                if priority:return None
                _fail('disc_queue_bound')
            return entry
    def blocks(self,lba,count):
        if type(lba)is not int or type(count)is not int or lba<0 or not 0<count<=2048:_fail('disc_block_invalid')
        start=lba*2048;length=count*2048
        if start+length>self.size:_fail('disc_block_outside_source')
        output=bytearray();deadline=self.clock()+READ_TIMEOUT
        while len(output)<length:
            self._check();size=INDEX_CHUNK if self.phase=='index' else STREAM_CHUNK;position=start+len(output);base=position//size*size
            entry=self._entry(base,0)
            if self.phase=='stream' and base+size<self.size:self._entry(base+size,1)
            while not entry.ready.wait(.05):
                self._check()
                if self.clock()>=deadline:_fail('disc_read_timeout')
            if entry.error:_fail(entry.error)
            data=entry.data
            if data is None:_fail('disc_block_unavailable')
            take=min(length-len(output),len(data)-(position-base))
            if take<=0:_fail('disc_cache_range')
            output.extend(data[position-base:position-base+take])
        return bytes(output)
    def verified_ready(self):
        _index_commit(self.key,self.pending_index,self.etag)
    def streaming(self):
        with self.lock:self.phase='stream';self.entries.clear();self.pending_index.clear()
    def close(self):
        if self.closed.is_set():return
        self.closed.set()
        with self.lock:
            for entry in self.entries.values():
                if not entry.ready.is_set():entry.error='disc_cancelled';entry.ready.set()
            connections=list(self.connections);responses=list(self.responses)
            self.entries.clear();self.pending_index.clear()
        for item in connections+responses:
            try:
                active=getattr(item,'sock',None) or getattr(getattr(getattr(item,'fp',None),'raw',None),'_sock',None)
                if active:active.shutdown(socket.SHUT_RDWR)
            except Exception:pass
            try:item.close()
            except Exception:pass

class _LocalRanges:
    """Bounded reads from an already verified completed private download.

    The caller supplies this path explicitly; remote source metadata cannot
    select a local file. A held descriptor and identity checks reject changed
    files, and cancellation never closes a descriptor borrowed by a read.
    """
    def __init__(self,path,source,*,clock=time.monotonic):
        if str(source.get('VideoType','')).lower()!='iso' or str(source.get('IsoType','')).lower()!='bluray':_fail('disc_kind_unsupported')
        size=source.get('Size')
        if type(size)is not int or size<=0 or size%2048 or size>2147483647*2048:_fail('disc_size_invalid')
        self.path=Path(path);self.size=size;self.clock=clock;self.started=clock()
        self.closed=threading.Event();self.lock=threading.RLock();self.fd=None
        self.phase='index';self.index_cache_hit=False;self.identity=None
    @staticmethod
    def _identity(info):return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
    def _check(self):
        if self.closed.is_set():_fail('disc_cancelled')
        if self.phase=='index' and self.clock()-self.started>=INDEX_TIMEOUT:_fail('disc_index_timeout')
    def start(self):
        import stat
        with self.lock:
            self._check()
            if self.fd is not None:return
            fd=None
            try:
                if self.path.is_symlink():_fail('disc_local_link')
                fd=os.open(self.path,os.O_RDONLY|getattr(os,'O_CLOEXEC',0)|getattr(os,'O_NOFOLLOW',0))
                info=os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_size!=self.size:_fail('disc_local_size_or_type')
                self.identity=self._identity(info);self.fd=fd;fd=None
            except BluRayError:raise
            except OSError:_fail('disc_local_unavailable')
            finally:
                if fd is not None:os.close(fd)
    def blocks(self,lba,count):
        if type(lba)is not int or type(count)is not int or lba<0 or not 0<count<=2048:_fail('disc_block_invalid')
        start=lba*2048;length=count*2048
        if start+length>self.size:_fail('disc_block_outside_source')
        with self.lock:
            self._check()
            if self.fd is None:_fail('disc_local_unavailable')
            fd=os.dup(self.fd)
        try:
            if self._identity(os.fstat(fd))!=self.identity:_fail('disc_local_changed')
            output=bytearray();deadline=self.clock()+READ_TIMEOUT
            while len(output)<length:
                self._check()
                if self.clock()>=deadline:_fail('disc_read_timeout')
                part=os.pread(fd,min(65536,length-len(output)),start+len(output))
                self._check()
                if not part:_fail('disc_local_short')
                output.extend(part)
            if self._identity(os.fstat(fd))!=self.identity:_fail('disc_local_changed')
            return bytes(output)
        except BluRayError:raise
        except OSError:_fail('disc_local_read_failed')
        finally:os.close(fd)
    def verified_ready(self):self._check()
    def streaming(self):
        with self.lock:self._check();self.phase='stream'
    def close(self):
        with self.lock:
            if self.closed.is_set():return
            self.closed.set();fd,self.fd=self.fd,None
        if fd is not None:os.close(fd)


def _metadata(row):
    if not isinstance(row,dict) or row.get('version')!=[1,3,4] or row.get('uid')!=1000 or row.get('gid')!=1000 or row.get('duration_matches_metadata')is not True:_fail('disc_metadata_invalid')
    result={}
    for key in ('duration90k','playlist','clip_count','chapter_count','angle_count'):
        value=row.get(key)
        if type(value)is not int or value<0 or value>=10**18:_fail('disc_metadata_invalid')
        result[key]=value
    if not result['duration90k'] or not result['clip_count']:_fail('disc_metadata_invalid')
    seen=set()
    for key in ('video','audio','pg'):
        entries=row.get(key)
        if not isinstance(entries,list) or len(entries)>64:_fail('disc_stream_map_invalid')
        result[key]=[]
        for item in entries:
            if not isinstance(item,dict):_fail('disc_stream_map_invalid')
            pid=item.get('pid');coding=item.get('coding_type');lang=item.get('lang')
            if type(pid)is not int or not 0<pid<8192 or pid in seen or type(coding)is not int or not 0<=coding<=255 or not isinstance(lang,str) or not re.fullmatch(r'[a-z]{3}',lang):_fail('disc_stream_map_invalid')
            seen.add(pid);result[key].append({'pid':pid,'coding_type':coding,'lang':lang})
    if not result['video']:_fail('disc_stream_map_invalid')
    clips=row.get('clips',[])
    result['clips']=[{key:item[key] for key in ('id','in90k','out90k','start90k') if key in item} for item in clips[:64] if isinstance(item,dict) and re.fullmatch(r'[0-9]{5}',str(item.get('id','')))]
    return result

class BluRayInput:
    def __init__(self,client,identity,media_source,*,start_ms=0,reader_path=None,local_path=None):
        if type(start_ms)is not int or start_ms<0:_fail('disc_seek_invalid')
        ticks=media_source.get('RunTimeTicks')
        if type(ticks)is not int or not 0<ticks<=10**16:_fail('disc_duration_unavailable')
        if start_ms*10000>=ticks:_fail('disc_seek_past_end')
        self.start_ms=start_ms;self.ticks=ticks
        self.ranges=_LocalRanges(local_path,media_source) if local_path is not None else _Ranges(client,identity,media_source)
        if reader_path:self.reader_path=Path(reader_path)
        else:
            from setup_linux_translation import data_root
            self.reader_path=data_root()/'adapters/opente3-bluray-reader'
        self.metadata={};self.clean_eof=False;self.error_reason=None;self.stdout=None;self.process=None;self.thread=None
        self._closed=threading.Event();self._ready=threading.Event();self._start=threading.Event();self._writer=None;self._lock=threading.RLock();self._released=False;self._bytes=0
    def open(self):
        with self._lock:
            if self._closed.is_set():_fail('disc_cancelled')
            if self.thread is None:
                if sys_platform()!='linux' or not self.reader_path.is_file() or not os.access(self.reader_path,os.X_OK):_fail('disc_reader_unavailable')
                read_fd,write_fd=os.pipe();self.stdout=os.fdopen(read_fd,'rb',buffering=0);self._writer=write_fd;os.set_blocking(write_fd,False)
                self.thread=threading.Thread(target=self._run,name='opente3-disc-input',daemon=True);self.thread.start()
        if not self._ready.wait(INDEX_TIMEOUT+.5):self.error_reason='disc_index_timeout';self.close();_fail('disc_index_timeout')
        if self.error_reason:
            reason=self.error_reason;self.close();_fail(reason)
        return self
    def release_stdout(self):
        with self._lock:
            if self._released or self._closed.is_set():return
            self._released=True
            if self.stdout:
                try:self.stdout.close()
                except OSError:pass
            self._start.set()
    def _read(self,count):
        output=bytearray();deadline=time.monotonic()+(INDEX_TIMEOUT if not self._ready.is_set() else 15)
        while len(output)<count:
            if self._closed.is_set():_fail('disc_cancelled')
            if time.monotonic()>=deadline:_fail('disc_reader_timeout')
            if not select.select([self.process.stdout],[],[],.1)[0]:continue
            data=os.read(self.process.stdout.fileno(),count-len(output))
            if not data:_fail('disc_reader_closed')
            output.extend(data)
        return bytes(output)
    def _send(self,kind,data=b''):
        output=struct.pack('>II',kind,len(data))+data;at=0;deadline=time.monotonic()+15
        while at<len(output):
            if self._closed.is_set():_fail('disc_cancelled')
            if time.monotonic()>=deadline:_fail('disc_reader_timeout')
            try:count=os.write(self.process.stdin.fileno(),output[at:])
            except BlockingIOError:select.select([],[self.process.stdin],[],.1);continue
            if count<=0:_fail('disc_reader_closed')
            at+=count
    def _video(self,data):
        at=0
        while at<len(data):
            if self._closed.is_set():_fail('disc_cancelled')
            try:count=os.write(self._writer,data[at:])
            except BlockingIOError:select.select([],[self._writer],[],.1);continue
            if count<=0:_fail('disc_consumer_closed')
            at+=count
        self._bytes+=len(data)
    def _run(self):
        stderr_thread=None
        try:
            uid=os.geteuid()
            if uid not in (0,1000) or uid==1000 and os.getgid()!=1000:_fail('disc_uid_unsupported')
            options={'user':1000,'group':1000,'extra_groups':[]} if uid==0 else {}
            environment={'PATH':'/usr/bin:/bin','LANG':'C','HOME':'/nonexistent/opente3-bluray-reader','XDG_CACHE_HOME':'/nonexistent/opente3-bluray-reader'}
            self.process=subprocess.Popen([str(self.reader_path),str(self.ticks),str(self.start_ms)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0,env=environment,**options)
            os.set_blocking(self.process.stdin.fileno(),False)
            def discard():
                try:
                    while self.process.stderr.read(4096):pass
                except OSError:pass
            stderr_thread=threading.Thread(target=discard,name='opente3-disc-stderr',daemon=True);stderr_thread.start();self.ranges.start()
            started=False
            while not self._closed.is_set():
                kind,length=struct.unpack('>II',self._read(8))
                maximum={REQUEST:8,META:32768,SAMPLE:256*1024,FINAL:256,READY:192}.get(kind)
                if maximum is None or length>maximum:_fail('disc_reader_protocol')
                body=self._read(length)
                if kind==REQUEST:
                    if length!=8:_fail('disc_reader_protocol')
                    self._send(DATA,self.ranges.blocks(*struct.unpack('>II',body)))
                elif kind==META:
                    if self.metadata:_fail('disc_reader_protocol')
                    self.metadata=_metadata(json.loads(body))
                elif kind==READY:
                    if not self.metadata or started or self._ready.is_set():_fail('disc_reader_protocol')
                    state=json.loads(body)
                    if not isinstance(state,dict) or state.get('requested_start_ms')!=self.start_ms or type(state.get('actual_seek90k'))is not int or not 0<=state['actual_seek90k']<=self.metadata['duration90k']:_fail('disc_seek_metadata_invalid')
                    self.metadata.update(requested_start_ms=self.start_ms,actual_seek90k=state['actual_seek90k'],index_cache_hit=self.ranges.index_cache_hit)
                    self.ranges.verified_ready();self._ready.set();deadline=time.monotonic()+30
                    while not self._start.wait(.1):
                        if self._closed.is_set():_fail('disc_cancelled')
                        if time.monotonic()>=deadline:_fail('disc_start_timeout')
                    if self._closed.is_set():_fail('disc_cancelled')
                    self.ranges.streaming();self._send(START);started=True
                elif kind==SAMPLE:
                    if not started or not length:_fail('disc_reader_protocol')
                    self._video(body)
                elif kind==FINAL:
                    result=json.loads(body)
                    if not isinstance(result,dict):_fail('disc_reader_protocol')
                    if not self._closed.is_set() and started and self._bytes and result.get('success')is True and result.get('reason')=='clean_eof' and result.get('io_failed')is False:
                        self.clean_eof=True;break
                    _fail('disc_reader_failed')
        except BluRayError as error:
            if not self._closed.is_set():self.error_reason=str(error)
        except Exception:
            if not self._closed.is_set():self.error_reason='disc_input_failed'
        finally:
            self._ready.set();self.ranges.close()
            if self._writer is not None:
                try:os.close(self._writer)
                except OSError:pass
                self._writer=None
            self._stop_child()
            if stderr_thread:stderr_thread.join(timeout=.1)
    def _stop_child(self):
        process=self.process
        if process is None:return
        if process.poll() is None:
            if self.clean_eof:
                try:process.wait(timeout=.1)
                except subprocess.TimeoutExpired:pass
            if process.poll() is None:
                try:process.kill()
                except OSError:pass
        try:process.wait(timeout=.3)
        except (OSError,subprocess.TimeoutExpired):pass
        for stream in (process.stdin,process.stdout):
            try:stream.close()
            except OSError:pass
    def close(self):
        with self._lock:
            if self._closed.is_set():return
            self._closed.set();self._start.set();self.ranges.close()
            if self.stdout:
                try:self.stdout.close()
                except OSError:pass
            self._stop_child()
        if self.thread and self.thread is not threading.current_thread():self.thread.join(timeout=1)
    def __enter__(self):return self.open()
    def __exit__(self,*args):self.close()

def sys_platform():
    import sys
    return sys.platform
