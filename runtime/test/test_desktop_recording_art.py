"""Notification art stays native-owned, account-fenced and authenticated."""
import copy
import hashlib
import http.client
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import desktop_api
from desktop_recording_art import RecordingArt,jpeg


def picture():
    output=io.BytesIO();Image.new('RGB',(32,24),(180,30,40)).save(output,'JPEG');return output.getvalue()


class RecordingImages(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.data=Path(folder.name)
        self.channel='1'*32;self.client=SimpleNamespace(url='http://provider.invalid',user_id='test',authorization='private-test-token')
        self.source=SimpleNamespace(client=self.client,provider_section='jellyfin',client_for=Mock(return_value=self.client))
        self.media=SimpleNamespace(source=Mock(return_value=self.source),generation=Mock(return_value=('owner',1)),remember=Mock(return_value={'id':'2'*32}))
        self.service=SimpleNamespace(data=self.data,media=self.media)
        self.art=RecordingArt(self.service)
        self.value={'available':True,'items':[{'id':'tivo:rc.11','state':'recording','title':'A show'}]}
        self.private={'tivo:rc.11':{'state':'recording','title':'A show','channel_number':'7','start_time':100}}
        self.art.channels=Mock(return_value={'7':self.channel})
        self.service.recording_status=lambda:self.art.decorate(copy.deepcopy(self.value),self.private)

    def test_matching_decoder_is_the_frame_and_never_opens_transport(self):
        with patch('desktop_media.player_frame',return_value=picture()) as capture,patch('media_thumbnail.thumbnail',side_effect=AssertionError('No independent stream needed')):
            data,kind=self.art.image('tivo:rc.11','frame')
            self.assertEqual(kind,'image/jpeg');self.assertEqual(data,picture())
            capture.assert_called_once_with(self.channel,data=self.data)
        self.media.remember.assert_not_called()

    def test_other_channel_uses_only_existing_authenticated_independent_gateway(self):
        with patch('desktop_media.player_frame',return_value=None),patch('media_thumbnail.thumbnail',return_value=picture()) as capture:
            self.art.image('tivo:rc.11','frame','Bearer private-test-token',12345)
            capture.assert_called_once_with({'source':'http://127.0.0.1:12345/v1/media/'+'2'*32+'/stream','authorization':'Bearer private-test-token'})
            self.assertEqual(self.media.remember.call_args.args[0]['Id'],self.channel)
            self.assertEqual(self.media.remember.call_args.args[1],'live')

    def test_cache_rechecks_native_ownership_state_and_provider_generation(self):
        with patch('desktop_media.player_frame',return_value=picture()) as capture:
            self.art.image('tivo:rc.11','frame');self.art.image('tivo:rc.11','frame')
            self.assertEqual(capture.call_count,1)
            self.media.generation.return_value=('owner',2);self.art.image('tivo:rc.11','frame')
            self.assertEqual(capture.call_count,2)
            self.value['items']=[];self.private={}
            with self.assertRaises(KeyError):self.art.image('tivo:rc.11','frame')
            self.assertEqual(capture.call_count,2)

    def test_invalid_ids_unmapped_channels_wrong_states_and_bad_bytes_fail_closed(self):
        for identity in ('tivo:rc.0','tivo:rc.2147483648','http://private.invalid','../11'):
            with self.subTest(identity=identity),self.assertRaises(KeyError):self.art.image(identity,'frame')
        self.private['tivo:rc.11']['channel_number']='8'
        with self.assertRaises(KeyError):self.art.image('tivo:rc.11','frame')
        for raw in (b'not an image',b'\xff\xd8'+b'x'*(2*1024*1024)+b'\xff\xd9'):
            with self.assertRaises(KeyError):jpeg(raw)

    def test_capture_concurrency_is_bounded(self):
        self.art.capture.acquire()
        try:
            with patch('desktop_media.player_frame',side_effect=AssertionError('Busy capture must not run')):
                with self.assertRaises(KeyError):self.art.image('tivo:rc.11','frame')
        finally:self.art.capture.release()

    def test_channel_uuid_requires_the_current_original_native_index(self):
        path=self.data/'viewer-session.json';path.write_text(json.dumps({'session_id':'current'}))
        path=self.data/'jellyfin/jellyfin-channel-map.tsv';path.parent.mkdir(parents=True);path.write_text('7 0 '+self.channel+'\n')
        path=self.data/'linuxfs/sessions/current/run/opente3-channel-index.tsv';path.parent.mkdir(parents=True)
        with patch('live_selection.snapshot',return_value=([(7,0,self.channel),(8,0,'3'*32)],set(),set())):
            path.write_text('');self.assertEqual(RecordingArt.channels(self.art),{})
            path.write_text('100 7 0 2\n');self.assertEqual(RecordingArt.channels(self.art),{'7':self.channel})
            path.write_text('100 7 0 2\n101 7 0 2\n');self.assertEqual(RecordingArt.channels(self.art),{})

    def test_saved_poster_reuses_original_native_prepared_account_cache(self):
        from native_recording_metadata import title_key
        from jellyfin_library_cache import account_key
        from art_crop import VERSION
        account=account_key(self.client)
        metadata_key=hashlib.sha256(json.dumps((account,'Movie',title_key('Saved Film'),2001)).encode()).hexdigest()
        path=self.data/'jellyfin/native-recording-metadata'/(metadata_key+'.json');path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'metadata':{'Name':'Saved Film','ImageUrl':'https://private.invalid/never-requested'}}))
        key=hashlib.md5((VERSION+':native-provider:'+metadata_key).encode()).hexdigest()
        revision={field:None for field in ('ImageTags','SeriesPrimaryImageTag','ParentPrimaryImageTag','DateLastSaved','Name','SeriesName')}
        digest=hashlib.sha256((key+json.dumps(revision,sort_keys=True)).encode()).hexdigest()
        path=self.data/'jellyfin/library-cache'/account/'artwork'/(digest+'.jpg');path.parent.mkdir(parents=True);path.write_bytes(picture())
        self.value={'available':True,'items':[{'id':'tivo:rc.12','state':'saved','title':'Saved Film'}]}
        self.private={'tivo:rc.12':{'state':'saved','detail':{'title':'Saved Film','collectionType':'movie','movieYear':2001}}}
        with patch.dict('os.environ',{},clear=True),patch('urllib.request.urlopen',side_effect=AssertionError('No metadata or image network query')):
            value=self.service.recording_status();self.assertEqual(value['items'][0]['art_url'],'/v1/notification-recordings/tivo:rc.12/art')
            self.assertEqual(self.art.image('tivo:rc.12','art')[0],picture())
            self.client.user_id='different-account'
            self.assertNotIn('art_url',self.service.recording_status()['items'][0])

    def test_native_prepared_art_account_must_still_be_configured(self):
        from native_recording_metadata import title_key
        from jellyfin_library_cache import account_key
        from art_crop import VERSION
        artwork_client=SimpleNamespace(url='http://art-account.invalid',user_id='art',authorization='private-art-token')
        self.source.sources=[('live',SimpleNamespace(client=self.client)),('art',SimpleNamespace(client=artwork_client))]
        self.source.live_tv={'live'}
        key=hashlib.sha256(json.dumps((account_key(self.client),'Series',title_key('A show'),None)).encode()).hexdigest()
        path=self.data/'jellyfin/native-recording-metadata'/(key+'.json');path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'metadata':{'Name':'A show'}}))
        image=hashlib.md5((VERSION+':native-provider:'+key).encode()).hexdigest()
        revision={field:None for field in ('ImageTags','SeriesPrimaryImageTag','ParentPrimaryImageTag','DateLastSaved','Name','SeriesName')}
        digest=hashlib.sha256((image+json.dumps(revision,sort_keys=True)).encode()).hexdigest()
        path=self.data/'jellyfin/library-cache'/account_key(artwork_client)/'artwork'/(digest+'.jpg');path.parent.mkdir(parents=True);path.write_bytes(picture())
        with patch.dict('os.environ',{},clear=True):
            self.assertEqual(self.art.poster({'title':'A show'}),path)
            self.source.sources.pop()
            self.assertIsNone(self.art.poster({'title':'A show'}))

    def test_http_image_route_requires_pairing_and_uses_fixed_native_path(self):
        art=Mock();art.image.return_value=(picture(),'image/jpeg')
        service=SimpleNamespace(recording_art=art,pairing=SimpleNamespace(authorized=lambda h:h=='Bearer test'))
        server=ThreadingHTTPServer(('127.0.0.1',0),desktop_api.Service.handler(service));self.addCleanup(server.server_close)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();self.addCleanup(server.shutdown)
        def get(path,token=''):
            connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=2)
            try:
                connection.request('GET',path,headers={'Authorization':token});response=connection.getresponse();return response.status,response.read()
            finally:connection.close()
        path='/v1/notification-recordings/tivo:rc.11/frame'
        self.assertEqual(get(path)[0],401);art.image.assert_not_called()
        self.assertEqual(get(path,'Bearer test'),(200,picture()))
        self.assertEqual(art.image.call_args.args,('tivo:rc.11','frame'))
        self.assertEqual(get('/v1/notification-recordings/http://private.invalid/frame','Bearer test')[0],404)


if __name__=='__main__':unittest.main(verbosity=2)
