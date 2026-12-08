import importlib.util,io,json,os,struct,sys,tempfile,threading,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
spec=importlib.util.spec_from_file_location('bluray_stream',Path(__file__).resolve().parents[1]/'tools/bluray_stream.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

IDENTITY='a'*32
SOURCE={'Id':'b'*32,'Size':40*1024*1024,'RunTimeTicks':20000000,'VideoType':'Iso','IsoType':'Bluray','ETag':'version-one'}
CLIENT=SimpleNamespace(url='https://fixture.invalid/jellyfin',authorization='PRIVATE_AUTH',user_id='c'*32)
METADATA={'version':[1,3,4],'uid':1000,'gid':1000,'duration90k':180000,'playlist':800,'clip_count':1,'chapter_count':1,'angle_count':1,'duration_matches_metadata':True,'clips':[{'id':'00300','in90k':0,'out90k':180000,'start90k':0}],
 'video':[{'pid':4113,'coding_type':27,'lang':'und'}],'audio':[{'pid':4353,'coding_type':129,'lang':'eng'}],'pg':[{'pid':4608,'coding_type':144,'lang':'eng'}]}

class Sock:
 def settimeout(self,timeout):self.timeout=timeout
 def shutdown(self,how):self.stopped=True

class Response:
 def __init__(self,start,length,total=SOURCE['Size'],status=206,etag='"one"',short=False):
  self.status=status;self.headers={'Content-Range':f'bytes {start}-{start+length-1}/{total}','Content-Length':str(length),'ETag':etag};self.remaining=length-int(short);self.closed=False
 def getheader(self,key,default=None):return self.headers.get(key,default)
 def read1(self,count):count=min(count,self.remaining);self.remaining-=count;return bytes(count)
 def close(self):self.closed=True

class Connection:
 def __init__(self,status=206,etag='"one"',short=False):self.sock=Sock();self.status=status;self.etag=etag;self.short=short;self.requests=[];self.closed=False
 def request(self,method,path,headers):self.requests.append((method,path,headers));self.headers=headers
 def getresponse(self):
  start,end=map(int,self.headers['Range'].split('=')[1].split('-'));return Response(start,end-start+1,status=self.status,etag=self.etag,short=self.short)
 def close(self):self.closed=True

class CacheTests(unittest.TestCase):
 def setUp(self):
  with module._INDEX_LOCK:module._INDEX_CACHE.clear()
 def test_account_token_and_source_version_bind_key(self):
  first=module._source_key(CLIENT,IDENTITY,SOURCE)
  other=SimpleNamespace(url=CLIENT.url,authorization='OTHER_AUTH',user_id=CLIENT.user_id)
  self.assertNotEqual(first,module._source_key(other,IDENTITY,SOURCE));self.assertNotEqual(first,module._source_key(CLIENT,IDENTITY,{**SOURCE,'ETag':'two'}))
  self.assertNotIn(b'PRIVATE_AUTH',first)
 def test_index_ttl_and_two_title_bound(self):
  module._index_commit(b'a',{0:b'abc'},None,now=0);self.assertEqual(module._index_get(b'a',0,now=1),b'abc');self.assertIsNone(module._index_get(b'a',0,now=301))
  for key in (b'a',b'b',b'c'):module._index_commit(key,{0:b'abc'},None,now=400)
  self.assertEqual(len(module._INDEX_CACHE),2);self.assertIsNone(module._index_get(b'a',0,now=401))
 def test_each_title_index_cache_two_mebibytes(self):
  rows={n*65536:bytes(65536) for n in range(40)};module._index_commit(b'a',rows,None,now=0)
  self.assertEqual(sum(map(len,module._INDEX_CACHE[b'a']['blocks'].values())),2*1024*1024)
 def test_expired_recommit_never_resurrects_old_chunks(self):
  module._index_commit(b'a',{0:b'old'},None,now=0);module._index_commit(b'a',{65536:b'new'},None,now=301)
  self.assertIsNone(module._index_get(b'a',0,now=302));self.assertEqual(module._index_get(b'a',65536,now=302),b'new')
 def test_changed_validator_discards_old_chunks(self):
  module._index_commit(b'a',{0:b'old'},'"old"',now=0);module._index_commit(b'a',{65536:b'new'},'"new"',now=1)
  self.assertIsNone(module._index_get(b'a',0,now=2));self.assertEqual(module._index_get(b'a',65536,now=2),b'new')
 def test_verified_warm_index_avoids_http(self):
  key=module._source_key(CLIENT,IDENTITY,SOURCE);module._index_commit(key,{0:bytes(65536)},None)
  ranges=module._Ranges(CLIENT,IDENTITY,SOURCE,connection_factory=mock.Mock(side_effect=AssertionError('No network')))
  self.assertEqual(ranges.blocks(0,1),bytes(2048));self.assertTrue(ranges.index_cache_hit);ranges.close()

class HttpTests(unittest.TestCase):
 def setUp(self):
  with module._INDEX_LOCK:module._INDEX_CACHE.clear()
 def ranges(self):return module._Ranges(CLIENT,IDENTITY,SOURCE)
 def test_index_fetch_exact_range_auth_header_only(self):
  ranges=self.ranges();entry=module._Entry(('index',0),0,65536,'index');conn=Connection();data=ranges._fetch(entry,conn)
  self.assertEqual(len(data),65536);method,path,headers=conn.requests[0];self.assertEqual(headers['Range'],'bytes=0-65535');self.assertEqual(headers['Authorization'],'PRIVATE_AUTH');self.assertNotIn('PRIVATE_AUTH',path)
 def test_range200_is_not_a_full_image_download(self):
  ranges=self.ranges();conn=Connection(status=200)
  with self.assertRaises(module.BluRayError) as error:ranges._fetch(module._Entry(('index',0),0,65536,'index'),conn)
  self.assertEqual(str(error.exception),'disc_range_status')
 def test_wrong_total_and_short_body_rejected(self):
  ranges=self.ranges();entry=module._Entry(('index',0),0,65536,'index');conn=Connection(short=True)
  with self.assertRaises(module.BluRayError) as error:ranges._fetch(entry,conn)
  self.assertEqual(str(error.exception),'disc_range_short')
  conn=Connection();conn.getresponse=lambda:Response(0,65536,total=1)
  with self.assertRaises(module.BluRayError):ranges._fetch(entry,conn)
 def test_etag_change_drops_shared_index(self):
  ranges=self.ranges();ranges.etag='"old"';module._index_commit(ranges.key,{0:b'cached'},'"old"')
  with self.assertRaises(module.BluRayError):ranges._fetch(module._Entry(('index',0),0,65536,'index'),Connection(etag='"new"'))
  self.assertNotIn(ranges.key,module._INDEX_CACHE)
 def test_index_deadline_and_count_caps(self):
  clock=[0];ranges=module._Ranges(CLIENT,IDENTITY,SOURCE,clock=lambda:clock[0]);clock[0]=21
  with self.assertRaises(module.BluRayError):ranges.blocks(0,1)
  clock[0]=0;ranges.index_gets=64
  with self.assertRaises(module.BluRayError):ranges._fetch(module._Entry(('index',0),0,65536,'index'),Connection())
 def test_two_workers_prefetch_only_after_start(self):
  calls=[]
  def factory(parsed,timeout):conn=Connection();calls.append(conn);return conn
  ranges=module._Ranges(CLIENT,IDENTITY,SOURCE,connection_factory=factory);ranges.start()
  try:
   self.assertEqual(ranges.blocks(0,1),bytes(2048));time.sleep(.02);self.assertEqual(sum(len(c.requests) for c in calls),1)
   ranges.streaming();self.assertEqual(ranges.blocks(0,1),bytes(2048));time.sleep(.03)
   requests=[row for conn in calls for row in conn.requests];self.assertEqual(len(requests),3);requests.sort(key=lambda row:int(row[2]['Range'][6:].split('-')[0]));self.assertEqual(requests[-1][2]['Range'],f'bytes={module.STREAM_CHUNK}-{2*module.STREAM_CHUNK-1}')
   self.assertLessEqual(len(ranges.workers),2);self.assertLessEqual(len(ranges.entries)*module.STREAM_CHUNK,16*1024*1024)
  finally:ranges.close()
 def test_cancel_unblocks_waiter_and_closes_owned_sockets(self):
  ranges=self.ranges();conn=Connection();ranges.connections.add(conn);entry=module._Entry(('index',0),0,65536,'index');ranges.entries[entry.key]=entry;ranges.close();ranges.close()
  self.assertTrue(entry.ready.is_set());self.assertEqual(entry.error,'disc_cancelled');self.assertTrue(conn.closed);self.assertTrue(conn.sock.stopped)
 def test_source_origin_and_kind_are_restricted(self):
  with self.assertRaises(module.BluRayError):module._Ranges(SimpleNamespace(url='https://name:secret@fixture.invalid',authorization='SECRET'),IDENTITY,SOURCE)
  with self.assertRaises(module.BluRayError):module._Ranges(CLIENT,IDENTITY,{**SOURCE,'IsoType':'Dvd'})
 def test_late_connect_cancellation_never_sends_headers(self):
  cancelled=threading.Event()
  class Base:
   def __init__(self):self.sock=Sock();self.closed=False;self.sent=[]
   def connect(self):cancelled.set() # Simulates DNS/TCP returning after close.
   def close(self):self.closed=True
   def send(self,data):self.connect();self.sent.append(data)
  class Late(module._CancelConnect,Base):pass
  connection=Late();connection._disc_cancel=cancelled
  with self.assertRaises(module.BluRayError) as error:connection.send(b'Authorization: PRIVATE_AUTH')
  self.assertEqual(str(error.exception),'disc_cancelled');self.assertFalse(connection.sent);self.assertTrue(connection.closed);self.assertTrue(connection.sock.stopped)
 def test_already_cancelled_connection_does_not_connect_or_send(self):
  cancelled=threading.Event();cancelled.set();connection=module._HttpConnection('fixture.invalid');connection._disc_cancel=cancelled
  with mock.patch.object(module.http.client.HTTPConnection,'connect') as connect:
   with self.assertRaises(module.BluRayError):connection.send(b'Authorization: PRIVATE_AUTH')
  connect.assert_not_called()

class MetadataTests(unittest.TestCase):
 def test_default_reader_uses_actual_data_root_override(self):
  tools=Path(__file__).resolve().parents[1]/'tools';sys.path.insert(0,str(tools))
  try:
   from setup_linux_translation import data_root
   with tempfile.TemporaryDirectory() as temporary,mock.patch.dict(os.environ,{'OPENTE3_TRANSLATION_DATA':temporary}):
    expected=Path(temporary).resolve()/'adapters/opente3-bluray-reader';self.assertEqual(data_root(),Path(temporary).resolve())
    self.assertEqual(module.BluRayInput(CLIENT,IDENTITY,SOURCE).reader_path,expected)
  finally:sys.path.remove(str(tools))
 def test_authoritative_pid_language_map(self):self.assertEqual(module._metadata(METADATA)['audio'],[{'pid':4353,'coding_type':129,'lang':'eng'}])
 def test_duplicate_pid_and_invalid_language_rejected(self):
  with self.assertRaises(module.BluRayError):module._metadata({**METADATA,'audio':[{'pid':4113,'coding_type':129,'lang':'eng'}]})
  with self.assertRaises(module.BluRayError):module._metadata({**METADATA,'pg':[{'pid':4608,'coding_type':144,'lang':'PRIVATE_AUTH'}]})
 def test_duration_failure_and_seek_past_end(self):
  with self.assertRaises(module.BluRayError):module._metadata({**METADATA,'duration_matches_metadata':False})
  with self.assertRaises(module.BluRayError):module.BluRayInput(CLIENT,IDENTITY,SOURCE,start_ms=2000)

def frame(kind,body):
 raw=json.dumps(body).encode() if isinstance(body,dict) else body
 return struct.pack('>II',kind,len(raw))+raw

class FakeInput(io.BytesIO):
 def fileno(self):return 42

class FakeProcess:
 def __init__(self,frames):self.stdout=io.BytesIO(frames);self.stdin=FakeInput();self.stderr=io.BytesIO(b'PRIVATE_URL_TOKEN');self.code=None;self.killed=False
 def poll(self):return self.code
 def wait(self,timeout):self.code=0;return 0
 def kill(self):self.killed=True;self.code=-9

class BridgeTests(unittest.TestCase):
 def fixture(self,clean=True):
  frames=frame(module.META,METADATA)+frame(module.READY,{'requested_start_ms':0,'actual_seek90k':0})+frame(module.SAMPLE,b'fixture_m2ts')
  if clean:frames+=frame(module.FINAL,{'success':True,'reason':'clean_eof','io_failed':False})
  process=FakeProcess(frames);bridge=module.BluRayInput(CLIENT,IDENTITY,SOURCE,reader_path='candidate-reader');sent=[];video=[]
  bridge.reader_path=mock.Mock();bridge.reader_path.is_file.return_value=True
  def read(count):
   raw=process.stdout.read(count)
   if len(raw)!=count:raise module.BluRayError('disc_reader_closed')
   return raw
  bridge._read=read;bridge._send=lambda kind,data=b'':sent.append((kind,data))
  def output(data):video.append(data);bridge._bytes+=len(data)
  bridge._video=output
  return bridge,process,sent,video
 def patch(self,process):
  stack=context_stack=__import__('contextlib').ExitStack();stack.enter_context(mock.patch.object(module,'sys_platform',return_value='linux'));stack.enter_context(mock.patch.object(module.os,'access',return_value=True));stack.enter_context(mock.patch.object(module.os,'set_blocking',create=True));stack.enter_context(mock.patch.object(module.os,'geteuid',return_value=0,create=True));stack.enter_context(mock.patch.object(module.os,'getgid',return_value=0,create=True));spawn=stack.enter_context(mock.patch.object(module.subprocess,'Popen',return_value=process));return context_stack,spawn
 def test_ready_does_not_stream_until_explicit_release(self):
  bridge,process,sent,video=self.fixture();stack,spawn=self.patch(process)
  with stack:
   try:
    self.assertIs(bridge.open(),bridge);time.sleep(.02);self.assertFalse(sent);self.assertFalse(video);self.assertFalse(bridge.clean_eof)
    self.assertEqual(bridge.metadata['video'][0]['pid'],4113)
   finally:bridge.close();bridge.close()
  self.assertFalse(sent);self.assertTrue(process.killed)
 def test_release_clean_eof_and_child_secret_isolation(self):
  bridge,process,sent,video=self.fixture();stack,spawn=self.patch(process)
  with stack:
   bridge.open();bridge.release_stdout();bridge.thread.join(timeout=1)
   self.assertEqual(sent,[(module.START,b'')]);self.assertEqual(video,[b'fixture_m2ts']);self.assertTrue(bridge.clean_eof);self.assertIsNone(bridge.error_reason)
   args,kwargs=spawn.call_args;self.assertEqual(kwargs['user'],1000);self.assertEqual(kwargs['group'],1000);self.assertEqual(set(kwargs['env']),{'PATH','LANG','HOME','XDG_CACHE_HOME'});self.assertNotIn('PRIVATE_AUTH',str(args)+str(kwargs));bridge.close()
 def test_truncated_input_is_never_clean_eof(self):
  bridge,process,sent,video=self.fixture(clean=False);stack,spawn=self.patch(process)
  with stack:
   bridge.open();bridge.release_stdout();bridge.thread.join(timeout=1)
   self.assertFalse(bridge.clean_eof);self.assertEqual(bridge.error_reason,'disc_reader_closed');bridge.close()

if __name__=='__main__':unittest.main()
