"""Editing owned Local Channels sources preserves backend scopes and headers."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import local_channels_setup as setup


class Backend:
    def __init__(self,config=None,fail=False):
        self.config=config or dict(TunerHosts=[],ListingProviders=[])
        self.calls=[];self.fail=fail;self.new=0

    def call(self,path,method='GET',body=None,**query):
        self.calls.append((path,method,deepcopy(body)))
        if path=='System/Configuration/livetv':
            if self.fail:raise setup.LocalChannelsError('Fixture backend unavailable')
            # Return the backend cache itself to detect accidental in-place edits.
            return self.config
        if path=='ScheduledTasks':return [dict(Key='RefreshGuide',Id='guide-task',State='Idle')]
        if path=='ScheduledTasks/Running/guide-task':return {}
        if path in ('LiveTv/TunerHosts','LiveTv/ListingProviders'):
            if method=='DELETE':return {}
            if method!='POST':raise AssertionError('Unexpected source operation')
            field='TunerHosts' if path.endswith('TunerHosts') else 'ListingProviders'
            saved=deepcopy(body)
            if not saved.get('Id'):
                self.new+=1;saved['Id']='new-source-'+str(self.new)
            values=self.config[field]
            prior=next((index for index,row in enumerate(values) if row['Id']==saved['Id']),None)
            if prior is None:values.append(saved)
            else:values[prior]=saved
            return dict(Id=saved['Id'])
        raise AssertionError('Unexpected backend endpoint')


class SourceOptionsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.data=root/'data';self.patch=patch.object(setup,'DATA',self.data);self.patch.start();self.addCleanup(self.patch.stop)
        self.manager=setup.Manager(state=root/'state',public=root/'public',cache=root/'cache',start_worker=False)
        self.manager.values.update(installed=True,revision=2,applied_revision=1)
        self.manager._update_active=lambda:False
        self.manager._wait_for_guide=lambda *args:None
        self.manager._stream_url=lambda row:row['url']
        self.stream=dict(id='stream-row',backend_id='host-id',kind='playlist',name='Renamed stream',url='https://stream.example.invalid/live.m3u')
        self.epg=dict(id='epg-row',backend_id='guide-id',name='Renamed guide',url='https://guide.example.invalid/current.xml')
        self.host=dict(Id='host-id',Type='m3u',Url='https://stream.example.invalid/old.m3u',FriendlyName='Old stream',
            UserAgent='Fixture Agent',HttpHeaders={'X-Fixture':'preserve'},AllowStreamSharing=False,IgnoreDts=False,
            AllowHWTranscoding=True,ReadAtNativeFramerate=True,TunerCount=3,OpaqueOption={'values':[1,2]})
        self.guide=dict(Id='guide-id',Type='xmltv',Path='https://guide.example.invalid/old.xml',EnableAllTuners=False,
            EnabledTuners=['host-id'],ChannelMappings=[dict(Name='fixture-channel',Value='fixture-epg')],
            PreferredLanguage='en',Country='GB',UserAgent='Fixture EPG Agent',MovieCategories=['film'],OpaqueOption={'values':[3,4]})

    def configure(self,backend,streams=None,epg=None):
        self.manager.values['streams']=deepcopy(streams if streams is not None else [self.stream])
        self.manager.values['epg']=deepcopy(epg if epg is not None else [self.epg])
        self.manager._apply(backend)

    def posts(self,backend):return [(path,body) for path,method,body in backend.calls if method=='POST' and path.startswith('LiveTv/')]

    def test_first_run_keeps_native_setup_open_until_owner_finishes(self):
        self.data.mkdir(parents=True);(self.data/'first-run-active').touch()
        (self.data/'first-run-input.json').write_text('{"source_selection":true}')
        backend=Backend(dict(TunerHosts=[deepcopy(self.host)],ListingProviders=[deepcopy(self.guide)]))
        self.configure(backend)
        self.assertFalse((self.data/'debian-service-stop.flag').exists())
        self.assertEqual(self.manager.values['applied_revision'],self.manager.values['revision'])
        (self.data/'first-run-active').unlink()
        self.configure(backend)
        self.assertTrue((self.data/'debian-service-stop.flag').exists())

    def test_ordinary_settings_keyboard_does_not_claim_first_run_restart(self):
        self.data.mkdir(parents=True);(self.data/'first-run-active').touch()
        (self.data/'first-run-input.json').write_text('{"phase":"local-url","active":true}')
        backend=Backend(dict(TunerHosts=[deepcopy(self.host)],ListingProviders=[deepcopy(self.guide)]))
        self.configure(backend)
        self.assertTrue((self.data/'debian-service-stop.flag').exists())

    def test_existing_guide_scope_and_stream_headers_options_survive_one_config_read(self):
        original=dict(TunerHosts=[deepcopy(self.host)],ListingProviders=[deepcopy(self.guide)])
        backend=Backend(original);before=deepcopy(original)
        cached_host=original['TunerHosts'][0];cached_guide=original['ListingProviders'][0]
        self.configure(backend)
        self.assertEqual(sum(path=='System/Configuration/livetv' for path,_,_ in backend.calls),1)
        posts=dict(self.posts(backend))
        expected_host={**self.host,'Type':'m3u','Url':self.stream['url'],'FriendlyName':self.stream['name']}
        expected_guide={**self.guide,'Path':self.epg['url']}
        self.assertEqual(posts['LiveTv/TunerHosts'],expected_host)
        self.assertEqual(posts['LiveTv/ListingProviders'],expected_guide)
        # Objects handed out by a backend cache were copied, including children.
        self.assertEqual(cached_host,before['TunerHosts'][0]);self.assertEqual(cached_guide,before['ListingProviders'][0])
        self.assertEqual(before['ListingProviders'][0]['Path'],'https://guide.example.invalid/old.xml')
        self.assertEqual(self.manager.values['epg'][0]['backend_id'],'guide-id')

    def test_new_sources_keep_defaults_without_reading_or_inheriting_unowned_config(self):
        backend=Backend(fail=True)
        stream={key:value for key,value in self.stream.items() if key!='backend_id'}
        guide={key:value for key,value in self.epg.items() if key!='backend_id'}
        self.configure(backend,[stream],[guide])
        self.assertFalse(any(path=='System/Configuration/livetv' for path,_,_ in backend.calls))
        posts=dict(self.posts(backend))
        self.assertEqual(posts['LiveTv/ListingProviders'],dict(Type='xmltv',Path=guide['url'],EnableAllTuners=True))
        self.assertEqual(posts['LiveTv/TunerHosts'],dict(Type='m3u',Url=stream['url'],FriendlyName=stream['name'],TunerCount=0,
            AllowStreamSharing=True,AllowHWTranscoding=False,IgnoreDts=True))

    def test_missing_owned_host_or_guide_fails_before_any_delete_or_write(self):
        for missing in ('TunerHosts','ListingProviders'):
            with self.subTest(missing=missing):
                config=dict(TunerHosts=[deepcopy(self.host)],ListingProviders=[deepcopy(self.guide)]);config[missing]=[]
                backend=Backend(config);self.manager.values['pending_delete']=[dict(kind='streams',id='old-host')]
                with self.assertRaises(setup.LocalChannelsError):self.configure(backend)
                self.assertTrue(all(method=='GET' for _,method,_ in backend.calls))
                self.assertFalse((self.data/'debian-service-stop.flag').exists())

    def test_duplicate_owned_ids_fail_before_any_delete_or_write(self):
        for duplicated in ('TunerHosts','ListingProviders'):
            with self.subTest(duplicated=duplicated):
                config=dict(TunerHosts=[deepcopy(self.host)],ListingProviders=[deepcopy(self.guide)])
                config[duplicated].append(deepcopy(config[duplicated][0]));backend=Backend(config)
                self.manager.values['pending_delete']=[dict(kind='epg',id='old-guide')]
                with self.assertRaises(setup.LocalChannelsError):self.configure(backend)
                self.assertTrue(all(method=='GET' for _,method,_ in backend.calls))

    def test_config_read_failure_never_falls_back_to_global_scope_or_default_headers(self):
        backend=Backend(fail=True);self.manager.values['pending_delete']=[dict(kind='epg',id='old-guide')]
        with self.assertRaises(setup.LocalChannelsError):self.configure(backend)
        self.assertTrue(all(method=='GET' for _,method,_ in backend.calls))
        self.assertFalse((self.data/'debian-service-stop.flag').exists())

    def test_duplicate_owned_manager_rows_do_not_update_one_backend_twice(self):
        for kind in ('streams','epg'):
            with self.subTest(kind=kind):
                backend=Backend(dict(TunerHosts=[deepcopy(self.host)],ListingProviders=[deepcopy(self.guide)]))
                streams=[self.stream];guides=[self.epg]
                if kind=='streams':streams.append({**self.stream,'id':'duplicate-row'})
                else:guides.append({**self.epg,'id':'duplicate-row'})
                with self.assertRaises(setup.LocalChannelsError):self.configure(backend,streams,guides)
                self.assertTrue(all(method=='GET' for _,method,_ in backend.calls))

    def test_mixed_new_provider_does_not_inherit_other_provider_scope(self):
        backend=Backend(dict(TunerHosts=[deepcopy(self.host)],ListingProviders=[deepcopy(self.guide)]))
        new_guide=dict(id='new-guide-row',name='New guide',url='https://other.example.invalid/dynamic.xml')
        self.configure(backend,epg=[self.epg,new_guide])
        posts=[body for path,body in self.posts(backend) if path=='LiveTv/ListingProviders']
        self.assertFalse(posts[0]['EnableAllTuners']);self.assertEqual(posts[0]['EnabledTuners'],['host-id'])
        self.assertEqual(posts[1],dict(Type='xmltv',Path=new_guide['url'],EnableAllTuners=True))
        self.assertEqual(sum(path=='System/Configuration/livetv' for path,_,_ in backend.calls),1)

    def test_later_name_url_save_keeps_same_backend_ids_and_repaired_options(self):
        backend=Backend(dict(TunerHosts=[deepcopy(self.host)],ListingProviders=[deepcopy(self.guide)]))
        self.configure(backend)
        self.manager.values['streams'][0].update(name='Second name',url='https://stream.example.invalid/newest.m3u')
        self.manager.values['epg'][0]['url']='https://guide.example.invalid/newest.xml'
        self.manager._apply(backend)
        self.assertEqual(backend.config['ListingProviders'][0]['EnabledTuners'],['host-id'])
        self.assertEqual(backend.config['ListingProviders'][0]['ChannelMappings'],self.guide['ChannelMappings'])
        self.assertEqual(backend.config['TunerHosts'][0]['UserAgent'],'Fixture Agent')
        self.assertEqual(backend.config['TunerHosts'][0]['HttpHeaders'],{'X-Fixture':'preserve'})
        self.assertEqual(backend.config['TunerHosts'][0]['Id'],'host-id')
        self.assertEqual(backend.config['ListingProviders'][0]['Id'],'guide-id')


if __name__=='__main__':unittest.main()
