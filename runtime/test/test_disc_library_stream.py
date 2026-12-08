"""Actual disc LibraryStream lifecycle/argv and authoritative PID fixtures."""
from contextlib import ExitStack
import copy
import hashlib
import importlib.util
import io
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
# No catalog, native session, network or real subprocess is needed by this
# production-constructor fixture. Its only eager external import is catalog.
with patch.dict(sys.modules,{'jellyfin_source':SimpleNamespace(configured_source=None)}):
    spec=importlib.util.spec_from_file_location('fixture_disc_library_media',Path(__file__).resolve().parents[1]/'tools/jellyfin_media.py')
    media=importlib.util.module_from_spec(spec);spec.loader.exec_module(media)
from disc_track_mapping import map_tracks,video_options,enrich_languages,input_options,DiscTrackError

IDENTITY='2'*32


def source(**changes):
    value={'Id':'3'*32,'VideoType':'Iso','IsoType':'Bluray','Container':'ts',
        'RunTimeTicks':90000000000,'DefaultAudioStreamIndex':2,
        'MediaStreams':[{'Index':0,'Type':'Video','Codec':'h264'},
            {'Index':1,'Type':'Audio','Codec':'dts','Language':'jpn'},
            {'Index':2,'Type':'Audio','Codec':'ac3','Language':'eng'},
            {'Index':6,'Type':'Subtitle','Codec':'pgssub','Language':'eng','IsExternal':False}]}
    value.update(changes);return value


def title(**changes):
    value={'duration90k':810000000,'playlist':800,'clips':1,
        'video':[{'pid':4113,'coding_type':0x1b,'lang':''}],
        'audio':[{'pid':4352,'coding_type':0x82,'lang':'jpn'},
                 {'pid':4353,'coding_type':0x81,'lang':'eng'}],
        'pg':[{'pid':4608,'coding_type':0x90,'lang':'eng'}]}
    value.update(changes);return value


class MappingTests(unittest.TestCase):
    def test_default_audio_uses_selected_title_pid_and_menu_subtitle_index_is_preserved(self):
        result=map_tracks(source(),title())
        self.assertEqual(result.video_mapping(),['-map','0:i:4113'])
        self.assertEqual(result.audio_mapping(),['-map','0:i:4353'])
        self.assertEqual(result.subtitle_pids,{6:4608})

    def test_metadata_streams_sort_by_index_without_mutating_source(self):
        row=source();row['MediaStreams'].reverse();before=copy.deepcopy(row)
        self.assertEqual(map_tracks(row,title()).audio_pid,4353)
        self.assertEqual(row,before)

    def test_missing_default_chooses_first_audio_and_no_audio_uses_an(self):
        self.assertEqual(map_tracks(source(DefaultAudioStreamIndex=None),title()).audio_pid,4352)
        self.assertEqual(map_tracks(source(DefaultAudioStreamIndex=-1),title()).audio_pid,4352)
        row=source(DefaultAudioStreamIndex=None);row['MediaStreams']=[r for r in row['MediaStreams'] if r['Type']!='Audio']
        self.assertEqual(map_tracks(row,title(audio=[])).audio_mapping(),['-an'])

    def test_mismatched_count_codec_language_pid_or_default_rejected(self):
        for changed in (title(audio=[]),title(audio=[{'pid':4352,'coding_type':0x81,'lang':'jpn'},title()['audio'][1]]),
                title(audio=[{'pid':4352,'coding_type':0x82,'lang':'eng'},title()['audio'][1]]),
                title(pg=[{'pid':4353,'coding_type':0x90,'lang':'eng'}]),title(video=[{'pid':True}])):
            with self.subTest(changed=changed),self.assertRaises(DiscTrackError):map_tracks(source(),changed)
        for invalid in (90,True,-2,'2'):
            with self.subTest(default=invalid),self.assertRaises(DiscTrackError):map_tracks(source(DefaultAudioStreamIndex=invalid),title())

    def test_unknown_language_and_codec_aliases_do_not_reject_equivalent_tracks(self):
        row=source();row['MediaStreams'][1]['Codec']='dts-hd';row['MediaStreams'][1]['Language']='und'
        self.assertEqual(map_tracks(row,title()).audio_pid,4353)

    def test_video_codec_count_and_unclassified_streams_are_rejected(self):
        for codec in ('hevc',None,'unknown'):
            row=source();row['MediaStreams'][0]['Codec']=codec
            with self.subTest(video_codec=codec),self.assertRaises(DiscTrackError):map_tracks(row,title())
        row=source();row['MediaStreams'].append({'Index':10,'Type':'Video','Codec':'h264'})
        with self.assertRaises(DiscTrackError):map_tracks(row,title())
        for changed in (title(video=[{'pid':4113,'coding_type':255,'lang':'und'}]),
                title(audio=[{'pid':4352,'coding_type':0,'lang':'jpn'},title()['audio'][1]]),
                title(pg=[{'pid':4608,'coding_type':None,'lang':'eng'}])):
            with self.subTest(nav=changed),self.assertRaisesRegex(DiscTrackError,'unclassified'):map_tracks(source(),changed)

    def test_external_text_subtitle_keeps_existing_renderer_and_is_not_a_playlist_pid(self):
        row=source();external={'Index':20,'Type':'Subtitle','Codec':'subrip','IsExternal':True}
        row['MediaStreams'].append(external);mapping=map_tracks(row,title());called=[]
        self.assertNotIn(20,mapping.subtitle_pids)
        tracks=SimpleNamespace(selected_stream=lambda:external,text_stream=lambda stream:True,
            server_overlay=lambda:False,video_options=lambda start:called.append(start) or ['-vf','existing-ass-renderer'])
        self.assertEqual(video_options(tracks,mapping,12300),['-vf','existing-ass-renderer'])
        self.assertEqual(called,[12300])

    def test_actual_case_missing_languages_use_validated_order_codecs_and_clpi_labels(self):
        # Safe metadata shape observed in a real metadata-only request. No
        # server language labels existed; this cannot independently prove the
        # order of otherwise indistinguishable Portuguese subtitle entries.
        row=source(DefaultAudioStreamIndex=1)
        row['MediaStreams']=[{'Index':0,'Type':'Video','Codec':'h264'}]+[
            {'Index':index,'Type':'Audio','Codec':'ac3' if index==2 else 'dts',
             'Profile':'DTS-HD MA' if index==1 else 'DTS','DisplayTitle':'Undefined - codec label'}
            for index in range(1,6)]+[
            {'Index':index,'Type':'Subtitle','Codec':'PGSSUB','DisplayTitle':'Undefined - default',
             'IsForced':False,'IsHearingImpaired':False} for index in range(6,10)]
        nav=title(audio=[{'pid':4352+i,'coding_type':coding,'lang':lang} for i,(coding,lang) in enumerate(
            [(134,'eng'),(129,'eng'),(130,'spa'),(130,'por'),(130,'cat')])],
            pg=[{'pid':4608+i,'coding_type':144,'lang':lang} for i,lang in enumerate(['eng','spa','por','por'])])
        before=copy.deepcopy(row);mapped=map_tracks(row,nav);enriched=enrich_languages(row,nav)
        self.assertEqual(mapped.audio_pid,4352);self.assertEqual(row,before)
        audio=[r for r in enriched['MediaStreams'] if r['Type']=='Audio']
        subtitles=[r for r in enriched['MediaStreams'] if r['Type']=='Subtitle']
        self.assertEqual([r['Language'] for r in audio],['eng','eng','spa','por','cat'])
        self.assertEqual(audio[0]['DisplayTitle'],'English AAC')
        self.assertEqual([r['Language'] for r in subtitles],['eng','spa','por','por'])
        self.assertEqual([r['Index'] for r in subtitles],[6,7,8,9])
        self.assertTrue(all('DisplayTitle' not in r and r['IsForced'] is False for r in subtitles))

    def test_provided_titles_and_flags_survive_missing_language_enrichment(self):
        row=source();audio=row['MediaStreams'][1];subtitle=row['MediaStreams'][-1]
        audio.pop('Language');audio.update(DisplayTitle='Director commentary',Title='Commentary',IsDefault=True)
        subtitle.pop('Language');subtitle.update(DisplayTitle='English captions',IsForced=True,IsHearingImpaired=True)
        enriched=enrich_languages(row,title())
        self.assertEqual(enriched['MediaStreams'][1],dict(audio,Language='jpn'))
        self.assertEqual(enriched['MediaStreams'][-1],dict(subtitle,Language='eng'))


class ConstructorTests(unittest.TestCase):
    def construct(self,row=None,*,start=0,choice=(False,-1),fail=None,clean=True,local=None,metadata=None):
        row=row or source();events=[];commands=[];readers=[];tracks=[];requests=[]
        client=SimpleNamespace(url='https://owning-server.invalid/base',authorization='private-fixture-token',user_id='fixture-user')
        def get(path,**kwargs):requests.append((path,kwargs));return {'MediaSources':[copy.deepcopy(row)]}
        client.get=get
        class Downloads:
            def file(self,identity):return local
            def read(self,identity):return {'media_source':copy.deepcopy(row)}
        class Tracks:
            def __init__(self,c,identity,value,**kwargs):
                self.choice=choice;self.media_source=value;tracks.append(value);events.append('tracks-created')
                self.subtitles=[r for r in value['MediaStreams'] if r['Type']=='Subtitle']
            def selected_stream(self):return next((r for r in self.subtitles if choice[0] and r['Index']==choice[1]),None)
            def server_overlay(self):return bool((self.selected_stream() or {}).get('IsExternal') and not self.text_stream(self.selected_stream()))
            def text_stream(self,row):return row.get('Codec') in ('ass','srt','subrip')
            def video_options(self,start):return ['-c:v','copy']
            def video_mapping(self):return ['-map','0:v:0?']
        class Reader:
            def __init__(self,c,identity,value,**kwargs):
                self.client=c;self.identity=identity;self.source=value;self.kwargs=kwargs
                self.stdout=io.BytesIO(b'private-disc-pipe');self.metadata=metadata or title();self.closed=False;self.clean_eof=clean
                readers.append(self);events.append('reader-created')
            def open(self):
                events.append('reader-open')
                if fail=='reader':raise ValueError('safe fixture failure')
                return self
            def release_stdout(self):events.append('release-parent-stdout');self.stdout.close()
            def close(self):
                if not self.closed:events.append('reader-close');self.closed=True
        class Thread:
            def __init__(self,**kwargs):pass
            def start(self):pass
            def join(self,**kwargs):pass
        class Process:
            def __init__(self,command,**kwargs):
                commands.append((command,kwargs));events.append('ffmpeg-created')
                if fail=='ffmpeg':raise OSError('safe fixture failure')
                self.stdout=io.BytesIO();self.stderr=io.BytesIO();self.code=None
            def poll(self):return self.code
            def kill(self):events.append('ffmpeg-kill');self.code=-9
            def wait(self,**kwargs):self.code=0 if self.code is None else self.code;return self.code
        modules={'read_ahead':SimpleNamespace(ReadAhead=None,BufferedFile=lambda url,*_:SimpleNamespace(address=url,close=lambda:None)),
            'jellyfin_downloads':SimpleNamespace(Downloads=Downloads),'jellyfin_tracks':SimpleNamespace(Tracks=Tracks),
            'bluray_stream':SimpleNamespace(BluRayInput=Reader,BluRayError=type('BluRayError',(OSError,),{})),'media_process':SimpleNamespace(owned_command=lambda argv:argv)}
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules,modules))
            stack.enter_context(patch.object(media.subprocess,'Popen',Process))
            stack.enter_context(patch.object(media.threading,'Thread',Thread))
            try:stream=media.LibraryStream(client,IDENTITY,'owned-ffmpeg',start_ms=start)
            except Exception as error:return SimpleNamespace(error=error,readers=readers,events=events,commands=commands)
        return SimpleNamespace(stream=stream,client=client,commands=commands,readers=readers,events=events,tracks=tracks,requests=requests)

    def test_actual_constructor_owns_exact_client_and_pipe_without_credentials_or_raw_iso_in_ffmpeg(self):
        result=self.construct();reader=result.readers[0];command,kwargs=result.commands[0]
        self.assertIs(reader.client,result.client);self.assertEqual(reader.identity,IDENTITY)
        self.assertEqual(result.requests,[('Items/'+IDENTITY+'/PlaybackInfo',{'userId':'fixture-user'})])
        self.assertEqual(command[command.index('-i')+1],'pipe:0')
        self.assertIs(kwargs['stdin'],reader.stdout);self.assertTrue(reader.stdout.closed)
        self.assertNotIn('-headers',command);self.assertNotIn('private-fixture-token',' '.join(command))
        self.assertNotIn('https://',' '.join(command));self.assertNotIn('static=true',' '.join(command))
        self.assertLess(result.events.index('reader-open'),result.events.index('ffmpeg-created'))
        self.assertLess(result.events.index('reader-open'),result.events.index('tracks-created'))
        self.assertLess(result.events.index('ffmpeg-created'),result.events.index('release-parent-stdout'))
        self.assertIn('0:i:4353',command);self.assertNotIn('0:a?',command)
        self.assertEqual(command[command.index('-c:a')+1],'aac');self.assertIn('192k',command)
        self.assertEqual([r['Codec'] for r in result.tracks[0]['MediaStreams'] if r['Type']=='Audio'],['aac'])
        self.assertEqual(command[command.index('-i')-len(input_options()):command.index('-i')],input_options())
        result.stream.close();self.assertTrue(reader.closed)

    def test_seek_is_applied_only_by_title_reader_and_output_timeline_is_preserved(self):
        result=self.construct(start=23400);command=result.commands[0][0]
        self.assertEqual(result.readers[0].kwargs,{'start_ms':23400})
        self.assertNotIn('-ss',command)
        self.assertEqual(command[command.index('-output_ts_offset')+1],'23.400')
        result.stream.close()

    def test_pgs_menu_index_maps_to_pid_and_has_one_filtered_video_output(self):
        result=self.construct(choice=(True,6));command=result.commands[0][0]
        self.assertEqual(command[command.index('-filter_complex')+1],'[0:i:4113][0:i:4608]overlay=eof_action=pass[v]')
        self.assertIn('[v]',command);self.assertNotIn('0:i:4113',command)
        self.assertNotIn('[0:6]',' '.join(command));self.assertEqual(command[command.index('-c:v')+1],'libx264')
        self.assertLess(command.index('[v]'),command.index('0:i:4353'))
        result.stream.close()

    def test_stop_close_and_read_timeout_cancel_only_owned_reader_and_ffmpeg(self):
        for action in ('close','_read_timeout'):
            with self.subTest(action=action):
                result=self.construct();getattr(result.stream,action)()
                self.assertTrue(result.readers[0].closed);self.assertIn('ffmpeg-kill',result.events)
                result.stream.close();self.assertEqual(result.events.count('reader-close'),1)

    def test_reader_or_ffmpeg_open_failure_closes_reader_without_server_retry(self):
        for failure in ('reader','ffmpeg'):
            with self.subTest(failure=failure):
                result=self.construct(fail=failure)
                self.assertTrue(result.readers[0].closed);self.assertIsInstance(result.error,(OSError,ValueError))
                self.assertEqual(len(result.readers),1)

    def test_pid_mismatch_closes_reader_before_ffmpeg_creation(self):
        result=self.construct(metadata=title(audio=[]))
        self.assertIsInstance(result.error,DiscTrackError)
        self.assertTrue(result.readers[0].closed);self.assertFalse(result.commands)

    def test_truncated_disc_eof_cannot_be_natural_completion(self):
        result=self.construct(clean=False)
        with patch.object(media.LiveStream,'read',return_value=b''):
            with self.assertRaises(media.MediaError):result.stream.read()
        result.stream.close()
        clean=self.construct(clean=True)
        with patch.object(media.LiveStream,'read',return_value=b''):
            self.assertEqual(clean.stream.read(),b'')
        clean.stream.close()

    def test_normal_remote_file_keeps_existing_static_seek_and_all_audio_path(self):
        result=self.construct(source(VideoType='VideoFile',IsoType=None),start=2500)
        command,kwargs=result.commands[0]
        self.assertFalse(result.readers);self.assertIn('static=true',command[command.index('-i')+1])
        self.assertEqual([command[k+1] for k,w in enumerate(command) if w=='-map'],['0:v:0?','0:2?','0:1?'])  # English first, all kept
        self.assertEqual(command[command.index('-ss')+1],'2.500')
        self.assertNotIn('-headers',command);self.assertEqual(kwargs['stdin'],media.subprocess.DEVNULL)
        self.assertNotIn('-probesize',command);self.assertNotIn('-analyzeduration',command)
        result.stream.close()

    def test_completed_downloaded_bluray_uses_validated_playlist_pipe_without_server(self):
        path=Path('/owned/completed-download/media');result=self.construct(local=path)
        reader=result.readers[0];command,options=result.commands[0]
        self.assertEqual(reader.kwargs,{'start_ms':0,'local_path':path})
        self.assertEqual(result.requests,[])
        self.assertEqual(reader.client.url,'opentivo-local://download')
        self.assertEqual(reader.client.authorization,'')
        self.assertEqual(command[command.index('-i')+1],'pipe:0')
        self.assertIn('0:i:4353',command);self.assertNotIn(str(path),command)
        self.assertNotIn('-headers',command);result.stream.close();self.assertTrue(reader.closed)


if __name__=='__main__':unittest.main(verbosity=2)
