"""Legacy server-plan helpers and ordinary-file gateway regression fixtures.

Primary Blu-ray ISO playback is covered by test_disc_library_stream.py and its
joint reader/FFmpeg fixtures; it no longer uses the server-conversion URL plan.
"""
from contextlib import ExitStack
import copy
import io
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from library_transport import disc_image,disc_tracks,disc_url,DiscTransportError
with patch.dict(sys.modules,{'jellyfin_source':SimpleNamespace(configured_source=None)}):
    spec=importlib.util.spec_from_file_location('fixture_legacy_library_media',Path(__file__).resolve().parents[1]/'tools/jellyfin_media.py')
    media=importlib.util.module_from_spec(spec);spec.loader.exec_module(media)

IDENTITY='2'*32
SOURCE='3'*32


def source(**changes):
    value={'Id':SOURCE,'VideoType':'Iso','IsoType':'Bluray','Container':'ts','Protocol':'File',
        'Path':'/private/source/disc.iso','RunTimeTicks':90000000000,'SupportsTranscoding':True,
        'SupportsDirectStream':True,'DefaultAudioStreamIndex':2,'DefaultSubtitleStreamIndex':None,
        'MediaStreams':[{'Index':0,'Type':'Video','Codec':'h264'},
            {'Index':1,'Type':'Audio','Codec':'dts','Language':'jpn'},
            {'Index':2,'Type':'Audio','Codec':'ac3','Language':'eng'},
            {'Index':6,'Type':'Subtitle','Codec':'pgssub','IsExternal':False}]}
    value.update(changes);return value


class PlanTests(unittest.TestCase):
    def setUp(self):self.client=SimpleNamespace(url='https://us.invalid/base',authorization='private-fixture-header',user_id='fixture-user')

    def test_video_type_and_iso_type_detect_disc_but_ts_container_alone_does_not(self):
        for row in (source(),source(VideoType='BLURAY',IsoType=None),source(VideoType='Dvd',IsoType=None),source(VideoType=None,IsoType='Bluray')):
            self.assertTrue(disc_image(row))
        self.assertFalse(disc_image(source(VideoType='VideoFile',IsoType=None)))

    def test_same_owner_dynamic_endpoint_never_static_iso_or_private_file_path(self):
        value=disc_url(self.client,IDENTITY,source(),0,(False,-1));parsed=urlsplit(value);query=parse_qs(parsed.query)
        self.assertEqual(parsed.netloc,'us.invalid');self.assertEqual(parsed.path,'/base/Videos/'+IDENTITY+'/stream.ts')
        self.assertEqual(query['static'],['false']);self.assertEqual(query['mediaSourceId'],[SOURCE])
        self.assertEqual(query['videoCodec'],['h264']);self.assertEqual(query['audioCodec'],['aac'])
        self.assertNotIn('private',value);self.assertNotIn('userId',query);self.assertNotIn('api_key',query)

    def test_disc_seek_occurs_on_server_and_has_bounded_compatible_stream_settings(self):
        query=parse_qs(urlsplit(disc_url(self.client,IDENTITY,source(),23400,(False,-1))).query)
        self.assertEqual(query['startTimeTicks'],['234000000'])
        self.assertEqual(query['copyTimestamps'],['false']);self.assertEqual(query['enableMpegtsM2TsMode'],['false'])
        self.assertEqual(query['videoBitRate'],['12000000']);self.assertEqual(query['maxAudioChannels'],['2'])
        self.assertEqual(query['enableAutoStreamCopy'],['true'])

    def test_disc_subtitle_choice_requests_server_rendering_and_invalid_choice_is_off(self):
        enabled=parse_qs(urlsplit(disc_url(self.client,IDENTITY,source(),0,(True,6))).query)
        self.assertEqual(enabled['subtitleStreamIndex'],['6']);self.assertEqual(enabled['subtitleMethod'],['Encode'])
        self.assertEqual(enabled['allowVideoStreamCopy'],['false'])
        disabled=parse_qs(urlsplit(disc_url(self.client,IDENTITY,source(),0,(True,99))).query)
        self.assertEqual(disabled['subtitleStreamIndex'],['-1']);self.assertEqual(disabled['allowVideoStreamCopy'],['true'])

    def test_projected_audio_matches_single_selected_server_aac_stream_and_preserves_subtitle_indices(self):
        original=source();before=copy.deepcopy(original);projected=disc_tracks(original)
        audio=[r for r in projected['MediaStreams'] if r['Type']=='Audio']
        self.assertEqual(len(audio),1);self.assertEqual(audio[0]['Index'],2)
        self.assertEqual(audio[0]['Codec'],'aac');self.assertEqual(audio[0]['Channels'],2);self.assertEqual(audio[0]['Language'],'eng')
        self.assertEqual([r['Index'] for r in projected['MediaStreams'] if r['Type']=='Subtitle'],[6])
        self.assertEqual(original,before)
        self.assertEqual(parse_qs(urlsplit(disc_url(self.client,IDENTITY,original,0,(False,-1))).query)['audioStreamIndex'],['2'])

    def test_no_raw_disc_fallback_when_server_capability_or_local_owner_is_unavailable(self):
        for row in (source(SupportsTranscoding=False,SupportsDirectStream=False),source(_local_path='/owned/disc.iso'),source(Id='bad\nsource')):
            with self.assertRaises(DiscTransportError):disc_url(self.client,IDENTITY,row,0,(False,-1))


class ConstructorTests(unittest.TestCase):
    def construct(self,row,*,start=0,choice=(False,-1),local=None,**options):
        commands=[];track_sources=[];requests=[]
        class Client:
            url='https://us.invalid/base';authorization='private-fixture-header';user_id='fixture-user'
            def get(self,path,**kwargs):requests.append(path);return {'MediaSources':[copy.deepcopy(row)]}
            def post(self,*args,**kwargs):raise AssertionError('No negotiation or side-effect request required')
        class Downloads:
            def file(self,identity):return local
            def read(self,identity):return {'media_source':copy.deepcopy(row)}
        class Tracks:
            def __init__(self,client,identity,value,**kwargs):self.choice=choice;self.value=value;track_sources.append(value)
            def server_overlay(self):return bool(choice[0] and self.value.get('ExternalSubtitleFixture'))
            def video_mapping(self):
                if disc_image(row):raise AssertionError('Server-rendered disc cannot use original local subtitle mapping')
                return ['-map','0:v:0?']
            def video_options(self,start_ms):
                if disc_image(row):raise AssertionError('Server-rendered disc cannot burn subtitles twice')
                return ['-c:v','copy']
        class Thread:
            def __init__(self,**kwargs):pass
            def start(self):pass
            def join(self,**kwargs):pass
        class Process:
            def __init__(self,command,**kwargs):commands.append(command);self.stdout=io.BytesIO();self.stderr=io.BytesIO()
            def poll(self):return 0
            def wait(self,**kwargs):return 0
        # The buffer passes this exact upstream address on (test_buffered_film.py).
        modules={'read_ahead':SimpleNamespace(ReadAhead=None,BufferedFile=lambda url,*_:SimpleNamespace(address=url,close=lambda:None)),
                 'jellyfin_downloads':SimpleNamespace(Downloads=Downloads),'jellyfin_tracks':SimpleNamespace(Tracks=Tracks),
                 'media_process':SimpleNamespace(owned_command=lambda command:command)}
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules,modules));stack.enter_context(patch.object(media.subprocess,'Popen',Process))
            stack.enter_context(patch.object(media.threading,'Thread',Thread))
            stream=media.LibraryStream(Client(),IDENTITY,'owned-ffmpeg-fixture',start_ms=start,**options)
            stream.close()
        return commands[0],track_sources,requests

    def test_actual_constructor_ordinary_ts_file_keeps_static_url_input_seek_and_all_source_audio(self):
        command,tracks,_=self.construct(source(VideoType='VideoFile',IsoType=None),start=2500)
        query=parse_qs(urlsplit(command[command.index('-i')+1]).query)
        self.assertEqual(query['static'],['true']);self.assertEqual(command[command.index('-ss')+1],'2.500')
        self.assertEqual([command[k+1] for k,w in enumerate(command) if w=='-map'],['0:v:0?','0:2?','0:1?'])  # English first, all kept
        self.assertEqual(len([r for r in tracks[0]['MediaStreams'] if r['Type']=='Audio']),2)

    def test_actual_constructor_existing_external_bitmap_server_overlay_route_is_preserved(self):
        command,_,_=self.construct(source(VideoType='VideoFile',IsoType=None,ExternalSubtitleFixture=True),start=2500,choice=(True,6))
        query=parse_qs(urlsplit(command[command.index('-i')+1]).query)
        self.assertEqual(query['static'],['false']);self.assertEqual(query['allowVideoStreamCopy'],['false'])
        self.assertNotIn('-ss',command)

    def test_track_change_asks_the_server_nothing_again(self):
        row=source(VideoType='VideoFile',IsoType=None,Size=40_000_000_000,RunTimeTicks=60_000_000_000)
        with patch.object(media,'too_fast_for_link',side_effect=AssertionError('No second speed test')):
            command,_,requests=self.construct(row,start=2500,like=([copy.deepcopy(row)],False))
        self.assertEqual(requests,[]);self.assertEqual(parse_qs(urlsplit(command[command.index('-i')+1]).query)['static'],['true'])

    def test_unsupported_downloaded_dvd_is_rejected_without_raw_demux_fallback(self):
        with self.assertRaisesRegex(OSError,'disc_kind_unsupported'):
            self.construct(source(VideoType='Dvd',IsoType='Dvd'),local=Path('/owned/fixture.iso'))


if __name__=='__main__':unittest.main(verbosity=2)
