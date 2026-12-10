"""Tiny synthetic files and owned boundaries; no provider, FFmpeg or TiVo."""
from contextlib import ExitStack
import copy,importlib.util,io,json,os
from email.message import Message
from pathlib import Path
import sys,tempfile,threading,time,unittest
from types import SimpleNamespace
from unittest.mock import patch,Mock
from urllib.parse import urlsplit,parse_qs
HERE=Path(__file__).resolve().parent
PROJECT=Path(os.environ.get('OPENTE3_TEST_PROJECT',Path(__file__).resolve().parents[1]))
CANDIDATE=Path(os.environ.get('OPENTE3_TEST_DOWNLOAD_CANDIDATE',PROJECT/'tools'))
sys.path.insert(0,str(PROJECT/'tools'))
def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value);return value
b=module('download48_bluray',CANDIDATE/'bluray_stream.py')
d=module('download48_downloads',CANDIDATE/'jellyfin_downloads.py')
with patch.dict(sys.modules,{'jellyfin_source':SimpleNamespace(configured_source=None)}):
    m=module('download48_media',CANDIDATE/'jellyfin_media.py')
IDENTITY='2'*32;SOURCE_ID='3'*32
def source(**changes):
    value={'Id':SOURCE_ID,'VideoType':'Iso','IsoType':'Bluray','Container':'ts','Size':8192,
        'RunTimeTicks':90000000000,'DefaultAudioStreamIndex':2,'DefaultSubtitleStreamIndex':6,
        'MediaStreams':[{'Index':0,'Type':'Video','Codec':'h264'},
            {'Index':1,'Type':'Audio','Codec':'dts','Language':'jpn'},
            {'Index':2,'Type':'Audio','Codec':'ac3','Language':'eng'},
            {'Index':6,'Type':'Subtitle','Codec':'pgssub','Language':'eng','IsExternal':False}]}
    value.update(changes);return value
def title():
    return {'duration90k':810000000,'playlist':800,'clip_count':1,
        'video':[{'pid':4113,'coding_type':0x1b,'lang':'und'}],
        'audio':[{'pid':4352,'coding_type':0x82,'lang':'jpn'},{'pid':4353,'coding_type':0x81,'lang':'eng'}],
        'pg':[{'pid':4608,'coding_type':0x90,'lang':'eng'}]}
@unittest.skipUnless(hasattr(os,'pread'),'Local disc input runs on Linux')
class LocalRanges(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.folder=Path(self.temp.name);self.path=self.folder/'media'
        self.raw=bytes(range(256))*32;self.path.write_bytes(self.raw);self.readers=[]
    def tearDown(self):
        for reader in self.readers:reader.close()
        self.temp.cleanup()
    def reader(self,**kwargs):
        value=b._LocalRanges(self.path,source(),**kwargs);self.readers.append(value);value.start();return value
    def test_exact_block_reads_are_local_readonly_and_never_use_http(self):
        with patch.object(b,'_Ranges',side_effect=AssertionError('HTTP must not be used')):
            reader=self.reader();self.assertEqual(reader.blocks(1,2),self.raw[2048:6144])
            self.assertFalse(os.get_inheritable(reader.fd))
            with self.assertRaises(OSError):os.write(reader.fd,b'change')
            self.assertEqual(self.path.read_bytes(),self.raw)
    def test_bounds_and_bad_types_are_rejected(self):
        reader=self.reader()
        for lba,count in ((-1,1),(0,0),(0,2049),(True,1),(0,True),(4,1)):
            with self.subTest(lba=lba,count=count),self.assertRaises(b.BluRayError):reader.blocks(lba,count)
    def test_file_size_kind_and_nonregular_sources_are_rejected(self):
        for row in (source(Size=4096),source(VideoType='Dvd'),source(Size=True)):
            with self.subTest(source=row),self.assertRaises(b.BluRayError):
                reader=b._LocalRanges(self.path,row);self.readers.append(reader);reader.start()
        directory=b._LocalRanges(self.folder,source());self.readers.append(directory)
        with self.assertRaises(b.BluRayError):directory.start()
    def test_symlinks_are_rejected_even_with_matching_size(self):
        link=self.folder/'linked';link.symlink_to(self.path)
        reader=b._LocalRanges(link,source());self.readers.append(reader)
        with self.assertRaisesRegex(b.BluRayError,'disc_local_link'):reader.start()
    def test_changed_file_is_rejected_before_read(self):
        reader=self.reader();stat=self.path.stat();os.utime(self.path,ns=(stat.st_atime_ns,stat.st_mtime_ns+1000000))
        with self.assertRaisesRegex(b.BluRayError,'disc_local_changed'):reader.blocks(0,1)
    def test_changed_file_during_read_is_rejected(self):
        reader=self.reader();original=os.pread
        def changed(fd,count,offset):
            result=original(fd,count,offset);stat=self.path.stat();os.utime(self.path,ns=(stat.st_atime_ns,stat.st_mtime_ns+1000000));return result
        with patch.object(b.os,'pread',side_effect=changed),self.assertRaisesRegex(b.BluRayError,'disc_local_changed'):reader.blocks(0,1)
    def test_close_is_idempotent_and_future_reads_cannot_succeed(self):
        reader=self.reader();fd=reader.fd;reader.close();reader.close()
        self.assertIsNone(reader.fd)
        with self.assertRaises(OSError):os.fstat(fd)
        with self.assertRaisesRegex(b.BluRayError,'disc_cancelled'):reader.blocks(0,1)
    def test_cancellation_does_not_close_another_threads_borrowed_fd(self):
        reader=self.reader();entered=threading.Event();release=threading.Event();errors=[];original=os.pread
        def waiting(fd,count,offset):entered.set();release.wait(2);return original(fd,count,offset)
        def run():
            try:reader.blocks(0,1)
            except Exception as error:errors.append(error)
        with patch.object(b.os,'pread',side_effect=waiting):
            worker=threading.Thread(target=run);worker.start();self.assertTrue(entered.wait(1))
            started=time.monotonic();reader.close();self.assertLess(time.monotonic()-started,.2)
            release.set();worker.join(2);self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors),1);self.assertIsInstance(errors[0],b.BluRayError)
        self.assertEqual(str(errors[0]),'disc_cancelled')
    def test_index_deadline_remains_bounded_but_streaming_uses_read_deadline(self):
        now=[100.0];reader=self.reader(clock=lambda:now[0]);reader.verified_ready();reader.streaming();now[0]=1000
        self.assertEqual(reader.blocks(0,1),self.raw[:2048])
        other=self.reader(clock=lambda:now[0]);now[0]+=b.INDEX_TIMEOUT
        with self.assertRaisesRegex(b.BluRayError,'disc_index_timeout'):other.blocks(0,1)
    def test_explicit_local_keyword_selects_backend_but_remote_metadata_does_not(self):
        client=SimpleNamespace(url='https://provider.invalid',authorization='synthetic',user_id='fixture')
        with patch.object(b,'_Ranges',return_value=Mock()) as remote:
            value=b.BluRayInput(client,IDENTITY,source(_local_path=str(self.path)),reader_path='/owned/reader')
            remote.assert_called_once();value.close()
        with patch.object(b,'_Ranges',side_effect=AssertionError('HTTP must not be used')):
            value=b.BluRayInput(client,IDENTITY,source(),reader_path='/owned/reader',local_path=self.path)
            self.assertIsInstance(value.ranges,b._LocalRanges);value.close()

class Response:
    def __init__(self,body,*,status=200,offset=0,total=None,declared=None,mime='application/octet-stream',eof=None):
        self.body=io.BytesIO(body);self.status=status;self.headers=Message();self.eof=eof
        self.headers['Content-Length']=str(len(body) if declared is None else declared)
        self.headers['Content-Type']=mime;self.headers['ETag']='fixture-etag'
        if status==206:self.headers['Content-Range']=f'bytes {offset}-{offset+len(body)-1}/{total or offset+len(body)}'
    def read(self,count):
        value=self.body.read(count)
        if not value and self.eof:self.eof();self.eof=None
        return value
    def __enter__(self):return self
    def __exit__(self,*args):self.body.close()
class Transfers(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.raw=bytes(range(256))*32
        self.media=source();self.requests=[]
        self.policy={'EnableContentDownloading':True};self.details={'Id':IDENTITY,'Name':'Synthetic film','Type':'Movie','CanDownload':True,'RunTimeTicks':90000000000}
        self.client=SimpleNamespace(url='https://owning-provider.invalid/base',user_id='fixture-user',authorization='synthetic-private-header')
        self.client.get=lambda path,**kwargs: {'Policy':self.policy} if path.startswith('Users/') else {'MediaSources':[copy.deepcopy(self.media)]}
        self.owner=SimpleNamespace(client=self.client,provider_section='jellyfin.2',item=lambda identity:copy.deepcopy(self.details))
        self.downloads=d.Downloads(self.owner,root=self.root);self.downloads.sidecars=lambda *args:None
        # A developer's /tmp may be smaller than the DVR's production reserve.
        # Storage-capacity behavior has its own explicit low-space fixture.
        self.disk=patch.object(d.shutil,'disk_usage',return_value=SimpleNamespace(free=d.RESERVE+len(self.raw)*4))
        self.disk.start();self.addCleanup(self.disk.stop)
        self.pool=patch.object(d._pool,'submit',return_value=SimpleNamespace(done=lambda:False));self.pool.start();d._active.clear()
    def tearDown(self):self.pool.stop();d._active.clear();self.temp.cleanup()
    def queued(self):return self.downloads.queue({**self.details,'_server':'jellyfin.2'})
    def transfer(self,row,response):
        def open_request(request,**kwargs):self.requests.append(request);return response
        with patch.object(d,'urlopen',side_effect=open_request):self.downloads.transfer(row,self.client)
        return self.downloads.read(row['id'])
    def test_disc_copy_preserves_classification_selected_audio_and_exact_bytes(self):
        row=self.queued();result=self.transfer(row,Response(self.raw))
        self.assertEqual(result['state'],'completed');self.assertEqual(result['bytes'],len(self.raw))
        self.assertEqual(self.downloads.file(row['id']).read_bytes(),self.raw)
        saved=result['media_source']
        self.assertEqual({k:saved[k] for k in ('VideoType','IsoType','Size','DefaultAudioStreamIndex')},
                         {'VideoType':'Iso','IsoType':'Bluray','Size':8192,'DefaultAudioStreamIndex':2})
        self.assertEqual(saved['MediaStreams'],self.media['MediaStreams'])
        download=urlsplit(self.requests[0].full_url)
        self.assertEqual(download._replace(query='').geturl(),self.client.url+'/Items/'+IDENTITY+'/Download')
        self.assertEqual(parse_qs(download.query).get('mediaSourceId'),['3'*32])
        self.assertEqual(self.requests[0].get_header('Authorization'),self.client.authorization)

    def test_completed_transfer_provenance_resolves_offline_without_network(self):
        from vod_resume import account
        row=self.queued();result=self.transfer(row,Response(self.raw))
        self.assertEqual(result['resume_account'],account(self.client))
        self.assertNotIn('partial_resume_account',result)
        self.assertNotIn(self.client.authorization,json.dumps(result))
        self.assertNotIn(self.client.url,json.dumps(result))
        self.client.get=Mock(side_effect=AssertionError('offline lookup contacted server'))
        self.assertIs(self.downloads.resume_client(row['id']),self.client)
        self.client.get.assert_not_called()
        self.client.user_id='different-user'
        self.assertIsNone(self.downloads.resume_client(row['id']))
        self.client.user_id='fixture-user'
        self.assertIs(self.downloads.resume_client(row['id']),self.client)
        result.pop('resume_account');self.downloads.save(result)
        self.assertIsNone(self.downloads.resume_client(row['id']))
        self.assertEqual(self.downloads.file(row['id']).read_bytes(),self.raw)

    def test_proven_partial_resume_requires_same_account_and_strong_etag(self):
        from vod_resume import account
        row=self.queued()
        # An interrupted genuine response establishes provenance of its bytes.
        interrupted=self.transfer(row,Response(self.raw[:2048],declared=len(self.raw)))
        self.assertEqual(interrupted['state'],'failed')
        self.assertEqual(interrupted['partial_resume_account'],account(self.client))
        self.assertNotIn('resume_account',interrupted)
        result=self.transfer(interrupted,Response(self.raw[2048:],status=206,offset=2048,total=len(self.raw)))
        self.assertEqual(result['resume_account'],account(self.client))
        self.assertEqual(self.downloads.file(row['id']).read_bytes(),self.raw)

    def test_mismatched_partial_account_never_claims_completed_copy(self):
        row=self.queued()
        interrupted=self.transfer(row,Response(self.raw[:2048],declared=len(self.raw)))
        self.client.user_id='different-user'
        result=self.transfer(interrupted,Response(self.raw[2048:],status=206,offset=2048,total=len(self.raw)))
        self.assertEqual(result['state'],'completed')
        self.assertNotIn('resume_account',result)
        self.assertIsNone(self.downloads.resume_client(row['id']))

    def test_missing_item_runtime_uses_saved_source_for_native_recording_controls(self):
        self.details.pop('RunTimeTicks')
        row=self.queued();self.transfer(row,Response(self.raw))
        item=self.downloads.item(row['id'])
        self.assertEqual(item['RunTimeTicks'],self.media['RunTimeTicks'])
        self.assertEqual(item['MediaSources'][0]['MediaStreams'],self.media['MediaStreams'])
        self.assertEqual(item['Id'],row['id'])
        self.assertEqual(item['DateCreated'],self.downloads.read(row['id'])['completed'])

    def test_low_storage_never_commits_a_copy(self):
        row=self.queued()
        with patch.object(d.shutil,'disk_usage',return_value=SimpleNamespace(free=d.RESERVE-1)):
            result=self.transfer(row,Response(self.raw))
        self.assertEqual(result['state'],'failed')
        self.assertIn('free storage',result['error'])
        self.assertIsNone(self.downloads.file(row['id']))
    def test_ordinary_file_copy_keeps_existing_behavior(self):
        self.media=source(VideoType='VideoFile',IsoType=None,Container='mkv')
        row=self.queued();result=self.transfer(row,Response(self.raw))
        self.assertEqual(result['state'],'completed');self.assertEqual(self.downloads.file(row['id']).read_bytes(),self.raw)
    def test_resume_preserves_range_and_if_range(self):
        row=self.queued();row['etag']='fixture-etag';self.downloads.save(row)
        (self.downloads.folder(row['id'])/'media.part').write_bytes(self.raw[:2048])
        result=self.transfer(row,Response(self.raw[2048:],status=206,offset=2048,total=len(self.raw)))
        self.assertEqual(result['state'],'completed');self.assertEqual(self.downloads.file(row['id']).read_bytes(),self.raw)
        self.assertEqual(self.requests[0].get_header('Range'),'bytes=2048-');self.assertEqual(self.requests[0].get_header('If-range'),'fixture-etag')
        self.assertNotIn('resume_account',result) # legacy partial, no original account evidence
    def test_short_download_never_appears_as_completed(self):
        row=self.queued();result=self.transfer(row,Response(self.raw[:2048],declared=len(self.raw)))
        self.assertEqual(result['state'],'failed');self.assertIsNone(self.downloads.file(row['id']))
    def test_html_error_never_appears_as_completed(self):
        row=self.queued();result=self.transfer(row,Response(b'not-media',mime='text/html'))
        self.assertEqual(result['state'],'failed');self.assertIsNone(self.downloads.file(row['id']))
    def test_cancellation_at_eof_cannot_become_false_completion(self):
        row=self.queued();result=self.transfer(row,Response(self.raw,eof=lambda:self.downloads.cancel(row['id'])))
        self.assertEqual(result['state'],'cancelled');self.assertIsNone(self.downloads.file(row['id']))
        self.assertFalse((self.downloads.folder(row['id'])/'media').exists())
    def test_cancellation_during_sidecars_cannot_become_false_completion(self):
        row=self.queued();self.downloads.sidecars=lambda *args:self.downloads.cancel(row['id'])
        result=self.transfer(row,Response(self.raw));self.assertEqual(result['state'],'cancelled')
        self.assertFalse((self.downloads.folder(row['id'])/'media').exists())
    def test_both_account_and_item_download_permissions_are_enforced(self):
        for account,item in ((False,True),(True,False)):
            with self.subTest(account=account,item=item):
                self.policy['EnableContentDownloading']=account;self.details['CanDownload']=item
                with self.assertRaises(ValueError):self.queued()
        self.assertFalse(self.downloads.rows())

class LibraryConstructor(unittest.TestCase):
    def construct(self,*,local=True,clean=True,fail=None):
        readers=[];commands=[];events=[];requests=[];path=Path('/owned/completed-download/media')
        client=SimpleNamespace(url='https://owner.invalid',authorization='synthetic-private-header',user_id='fixture-user')
        def get(*args,**kwargs):requests.append(args);return {'MediaSources':[source()]}
        client.get=get
        class Downloads:
            def file(self,identity):return path if local else None
            def read(self,identity):return {'media_source':source()}
        class Tracks:
            def __init__(self,c,identity,row,**kwargs):self.choice=(False,-1);self.media_source=row
            def server_overlay(self):return False
            def selected_stream(self):return None
            def video_options(self,start):return ['-c:v','copy']
            def video_mapping(self):return ['-map','0:v:0?']
        class Reader:
            def __init__(self,c,identity,row,**kwargs):
                self.client=c;self.identity=identity;self.source=row;self.kwargs=kwargs;self.metadata=title();self.stdout=io.BytesIO(b'synthetic-playlist');self.clean_eof=clean;self.closed=False;readers.append(self)
            def open(self):
                if fail=='reader':raise OSError('synthetic-reader-failure')
                return self
            def release_stdout(self):self.stdout.close()
            def close(self):self.closed=True
        class Thread:
            def __init__(self,**kwargs):pass
            def start(self):pass
            def join(self,**kwargs):pass
        class Process:
            def __init__(self,command,**kwargs):
                commands.append((command,kwargs));self.stdout=io.BytesIO();self.stderr=io.BytesIO();self.code=None
                if fail=='ffmpeg':raise OSError('synthetic-process-failure')
            def poll(self):return self.code
            def kill(self):self.code=-9
            def wait(self,**kwargs):self.code=0;return 0
        modules={'jellyfin_downloads':SimpleNamespace(Downloads=Downloads),'jellyfin_tracks':SimpleNamespace(Tracks=Tracks),
            'bluray_stream':SimpleNamespace(BluRayInput=Reader,BluRayError=type('BluRayError',(OSError,),{})),'media_process':SimpleNamespace(owned_command=lambda argv:argv)}
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules,modules));stack.enter_context(patch.object(m.subprocess,'Popen',Process));stack.enter_context(patch.object(m.threading,'Thread',Thread))
            try:stream=m.LibraryStream(client,IDENTITY,'synthetic-ffmpeg',start_ms=1200)
            except Exception as error:return SimpleNamespace(error=error,readers=readers,commands=commands,requests=requests)
        return SimpleNamespace(stream=stream,readers=readers,commands=commands,requests=requests,path=path,client=client)
    def test_completed_local_disc_uses_same_pid_pipeline_without_server_or_raw_file_demux(self):
        result=self.construct();reader=result.readers[0];command,kwargs=result.commands[0]
        self.assertEqual(result.requests,[]);self.assertEqual(reader.kwargs,{'start_ms':1200,'local_path':result.path})
        self.assertEqual(reader.client.url,'opentivo-local://download');self.assertEqual(reader.client.authorization,'')
        self.assertEqual(command[command.index('-i')+1],'pipe:0');self.assertIn('0:i:4113',command);self.assertIn('0:i:4353',command)
        self.assertNotIn(str(result.path),command);self.assertNotIn('-headers',command);self.assertIs(kwargs['stdin'],reader.stdout)
        result.stream.close();self.assertTrue(reader.closed)
    def test_remote_disc_keeps_exact_authenticated_owner_and_no_local_keyword(self):
        result=self.construct(local=False);reader=result.readers[0]
        self.assertEqual(reader.kwargs,{'start_ms':1200});self.assertIs(reader.client,result.client)
        self.assertEqual(len(result.requests),1);result.stream.close()
    def test_local_open_or_ffmpeg_failure_closes_only_owned_reader(self):
        for failure in ('reader','ffmpeg'):
            with self.subTest(failure=failure):
                result=self.construct(fail=failure);self.assertIsInstance(result.error,OSError);self.assertTrue(result.readers[0].closed)
    def test_unclean_local_eof_is_never_natural_completion(self):
        result=self.construct(clean=False)
        with patch.object(m.LiveStream,'read',return_value=b''),self.assertRaises(m.MediaError):result.stream.read()
        result.stream.close()
if __name__=='__main__':unittest.main(verbosity=2)
