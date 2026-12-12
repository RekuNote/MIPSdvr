"""Portable dynamic sources, one atomic import and paired Desktop transfer."""
import copy
import hashlib
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import local_channels_tvlist as tvlist
import local_channels_setup as setup

A,B,C,D=[f'{n:032x}' for n in range(1,5)]
URL='https://fixture.invalid/get.php?user=fixture&password=not-a-secret%2B&output=m3u8&dynamic=true'


def stream(identity=A,url=URL,name='Dynamic playlist'):
    return dict(id=identity,name=name,url=url,kind='playlist',channel_id='')


def document(streams=None,epg=None):
    return dict(format=tvlist.FORMAT,version=1,streams=[stream()] if streams is None else streams,
                epg=[dict(id=B,name='Dynamic guide',url='https://fixture.invalid/guide.xml?live=1')] if epg is None else epg)


class FormatTests(unittest.TestCase):
    def test_utf8_roundtrip_keeps_actual_dynamic_urls_and_tokens_exact(self):
        value=document();value['streams'][0]['name']='Télévision'
        self.assertEqual(tvlist.loads(tvlist.dumps(value)),value)
        self.assertEqual(tvlist.loads(tvlist.dumps(value))['streams'][0]['url'],URL)

    def test_export_contains_sources_only_not_engine_keys_backend_ids_or_cached_data(self):
        values=dict(document(),admin_token='private-fixture',installed=True,channels=[{'Name':'snapshot'}])
        values['streams'][0].update(backend_id='engine-id',engine_secret='private-fixture')
        result=tvlist.export(values)
        self.assertEqual(set(result),{'format','version','streams','epg'})
        self.assertEqual(set(result['streams'][0]),{'id','name','url','kind','channel_id'})
        self.assertNotIn('private-fixture',json.dumps(result))

    def test_unknown_version_boolean_and_snapshot_fields_are_rejected(self):
        for change in ({'version':True},{'version':2},{'format':'other'},{'channels':[]}):
            with self.assertRaises(tvlist.TvListError):tvlist.validate({**document(),**change})

    def test_duplicate_keys_and_duplicate_source_ids_are_rejected(self):
        raw=tvlist.dumps(document()).replace(b'"version": 1',b'"version": 1, "version": 1')
        with self.assertRaises(tvlist.TvListError):tvlist.loads(raw)
        with self.assertRaises(tvlist.TvListError):tvlist.validate(document([stream(),stream()]))

    def test_all_sources_are_validated_before_merge(self):
        value=document([stream(),stream(C,'file:///private/source.m3u')])
        baseline={'streams':[],'epg':[]}
        with self.assertRaises(tvlist.TvListError):tvlist.merge(baseline,value)
        self.assertEqual(baseline,{'streams':[],'epg':[]})

    def test_limits_invalid_ports_control_characters_and_private_fields_are_rejected(self):
        for url in ('https://fixture.invalid:bad/a','https://fixture.invalid/a\nnext','file:///tmp/a','https://fixture.invalid/a#fragment'):
            with self.assertRaises(tvlist.TvListError):tvlist.validate(document([stream(url=url)]))
        value=document();value['streams'][0]['backend_id']='foreign'
        with self.assertRaises(tvlist.TvListError):tvlist.validate(value)
        with self.assertRaises(tvlist.TvListError):tvlist.loads(b' '*(tvlist.MAX_FILE_BYTES+1))

    def test_merge_updates_existing_id_without_replacing_engine_identity_or_unlisted_sources(self):
        before={'streams':[dict(stream(),backend_id='owned-engine'),stream(C,'https://fixture.invalid/other.m3u')],'epg':[]}
        result=tvlist.merge(before,document([stream(url='https://fixture.invalid/new.m3u')],[]))
        self.assertEqual(result['streams'][0]['id'],A)
        self.assertEqual(result['streams'][0]['backend_id'],'owned-engine')
        self.assertEqual(result['streams'][1],before['streams'][1])
        self.assertEqual(before['streams'][0]['url'],URL)

    def test_import_from_another_box_reuses_an_unambiguous_matching_source(self):
        before={'streams':[dict(stream(),backend_id='owned-engine')],'epg':[]}
        result=tvlist.merge(before,document([stream(C,name='Renamed source')],[]))
        self.assertEqual(len(result['streams']),1)
        self.assertEqual(result['streams'][0]['id'],A)
        self.assertEqual(result['streams'][0]['backend_id'],'owned-engine')

    def test_full_configuration_preserves_intentional_duplicate_urls_with_distinct_ids(self):
        value=document([stream(A),stream(C)],[])
        result=tvlist.merge({'streams':[],'epg':[]},value)
        self.assertEqual([row['id'] for row in result['streams']],[A,C])

    def test_merged_source_limit_is_checked_before_any_mutation(self):
        values={'streams':[stream(f'{n:032x}',f'https://fixture.invalid/{n}.m3u') for n in range(1,33)],'epg':[]}
        before=copy.deepcopy(values)
        with self.assertRaises(tvlist.TvListError):tvlist.merge(values,document([stream(f'{100:032x}')],[]))
        self.assertEqual(values,before)


class Backend:
    def __init__(self,config):self.config=copy.deepcopy(config);self.calls=[];self.fail_post=False
    def call(self,path,method='GET',body=None,**query):
        self.calls.append((path,method,copy.deepcopy(body)))
        if path=='System/Configuration/livetv':
            if method=='GET':return copy.deepcopy(self.config)
            self.config=copy.deepcopy(body)
            if self.fail_post:self.fail_post=False;raise setup.LocalChannelsError('Fixture interrupted response')
            return {}
        if path=='ScheduledTasks':return [{'Id':'guide','Key':'RefreshGuide','State':'Idle'}]
        if path=='ScheduledTasks/Running/guide':return {}
        raise AssertionError('Unexpected fixture endpoint')


class ManagedPlaylistTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'managed';self.root.mkdir()
        self.path=self.root/'curated.m3u'
        self.text='#EXTM3U\n#EXTINF:-1 tvg-id="fixture" tvg-logo="https://fixture.invalid/logo.png",Fixture\n'+URL+'\n'
        self.path.write_bytes(self.text.encode('utf-8'))
        self.values={'streams':[dict(stream(url=str(self.path)),backend_id='owned-host')],'epg':[]}

    def test_managed_authored_playlist_exports_actual_urls_and_no_machine_path(self):
        value=tvlist.export(self.values,self.root)
        self.assertEqual(value['streams'][0]['playlist'],self.text)
        self.assertEqual(value['streams'][0]['url'],'')
        self.assertNotIn(str(self.root),tvlist.dumps(value).decode())
        self.assertIn(URL,value['streams'][0]['playlist'])

    def test_managed_roundtrip_preserves_exact_local_path_backend_id_and_has_no_files_to_write(self):
        value=tvlist.export(self.values,self.root);result=tvlist.merge(self.values,value,self.root)
        self.assertEqual(result,self.values);self.assertEqual(tvlist.playlist_plan(self.root,value,result),{})

    def test_proven_origin_exports_remote_and_import_retains_current_local_inputs(self):
        self.values['streams'][0]['origin_url']=URL
        self.values['epg']=[dict(id=B,name='Guide',url=str(self.root/'cached.xml'),origin_url=URL,backend_id='guide')]
        value=tvlist.export(self.values,self.root)
        self.assertEqual(value['streams'][0]['url'],URL);self.assertNotIn('playlist',value['streams'][0])
        self.assertEqual(value['epg'][0]['url'],URL)
        self.assertEqual(tvlist.merge(self.values,value,self.root),self.values)

    def test_local_epg_snapshot_without_proven_remote_origin_is_never_bundled(self):
        self.values['epg']=[dict(id=B,name='Guide',url=str(self.root/'cached.xml'))]
        with self.assertRaises(tvlist.TvListError):tvlist.export(self.values,self.root)

    def test_external_path_and_symlink_escape_are_never_read(self):
        other=Path(self.temp.name)/'other.m3u';other.write_text(self.text)
        self.values['streams'][0]['url']=str(other)
        with self.assertRaises(tvlist.TvListError):tvlist.export(self.values,self.root)
        link=self.root/'link.m3u'
        try:link.symlink_to(other)
        except OSError:return
        self.values['streams'][0]['url']=str(link)
        with self.assertRaises(tvlist.TvListError):tvlist.export(self.values,self.root)

    def test_import_only_materializes_validated_content_inside_controlled_folder_and_rolls_back(self):
        value=tvlist.export(self.values,self.root)
        target=self.root/'another-box';target.mkdir()
        merged=tvlist.merge({'streams':[],'epg':[]},value,target)
        path=Path(merged['streams'][0]['url'])
        self.assertTrue(path.is_relative_to(target/'tvlist-playlists'));self.assertFalse(path.exists())
        plan=tvlist.playlist_plan(target,value,merged)
        with patch.dict(sys.modules,{'pwd':None}):tvlist.playlist_files(target,plan)
        self.assertEqual(path.read_text(),self.text)
        tvlist.playlist_files(target,plan,restore=True);self.assertFalse(path.exists())

    def test_local_logo_paths_are_replaced_by_separate_uuid_assets_and_streams_are_exact(self):
        self.path.write_text(self.text.replace('https://fixture.invalid/logo.png','file:///private/logo.png'))
        value=tvlist.export(self.values,self.root)
        self.assertNotIn('file:',value['streams'][0]['playlist'])
        self.assertIn(URL,value['streams'][0]['playlist'])
        self.assertEqual(tvlist.merge(self.values,value,self.root),self.values)

    def test_inline_rejects_local_paths_playable_directives_hls_and_snapshot_xml(self):
        for text in ('<tv><channel/></tv>','#EXTM3U\nfile:///etc/passwd\n',
                     '#EXTM3U\n#EXTINF:-1 tvg-logo="/etc/passwd",Bad\n'+URL,
                     '#EXTM3U\n#EXTINF:-1 tvg-logo=/etc/passwd,Bad\n'+URL,
                     '#EXTM3U\n#EXTVLCOPT:input-slave=/etc/passwd\n'+URL,
                     '#EXTM3U\n#EXT-X-MEDIA:URI="/etc/passwd"\n'+URL):
            with self.subTest(text=text[:35]):
                value=document([dict(stream(url=''),playlist=text)],[])
                with self.assertRaises(tvlist.TvListError):tvlist.validate(value)

    def test_changed_inline_source_drops_stale_origin_and_preserves_engine_identity(self):
        self.values['streams'][0]['origin_url']=URL
        value=document([dict(stream(url=''),playlist=self.text)],[])
        merged=tvlist.merge(self.values,value,self.root)
        self.assertNotIn('origin_url',merged['streams'][0]);self.assertEqual(merged['streams'][0]['backend_id'],'owned-host')
        self.assertNotEqual(merged['streams'][0]['url'],str(self.path))


class AtomicImportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name);self.data=root/'data'
        self.p=patch.object(setup,'DATA',self.data);self.p.start();self.addCleanup(self.p.stop)
        self.host=dict(Id='host-id',Type='m3u',Url=URL,FriendlyName='Dynamic playlist',
                       HttpHeaders={'X-Fixture':'preserve'},AllowStreamSharing=False)
        self.guide=dict(Id='guide-id',Type='xmltv',Path='https://fixture.invalid/guide.xml?live=1',
                        EnableAllTuners=False,EnabledTuners=['host-id'],ChannelMappings=[{'Name':'a','Value':'b'}])
        self.backend=Backend(dict(TunerHosts=[self.host],ListingProviders=[self.guide],OtherOption={'preserve':True}))
        self.manager=setup.Manager(root/'state',root/'public',root/'cache',api_factory=lambda token:self.backend,start_worker=False)
        self.manager.values.update(installed=True,revision=2,applied_revision=2,
            streams=[dict(stream(),backend_id='host-id')],epg=[dict(document()['epg'][0],backend_id='guide-id')])
        self.manager._persist();self.manager._publish('ready',False,'Ready')
        self.manager._wait_for_guide=lambda *args:None
        self.manager._update_active=lambda:False
        setup.atomic(self.manager.root/'credentials.json',{'admin_token':'fixture-admin'})
        self.before=copy.deepcopy(self.manager.values);self.engine_before=copy.deepcopy(self.backend.config)
        self.changed=document([stream(url='https://fixture.invalid/new.m3u')])

    def run_job(self):self.manager._run_tvlist(self.manager.tvlist_job)

    def test_validation_and_queue_do_not_mutate_sources_or_engine(self):
        raw=self.manager.path.read_bytes();result=self.manager.import_tvlist(self.changed)
        self.assertTrue(result['pending']);self.assertEqual(self.manager.values,self.before)
        self.assertEqual(self.manager.path.read_bytes(),raw);self.assertEqual(self.backend.calls,[])

    def test_success_is_one_revision_preserves_backend_options_and_queues_normal_reload(self):
        result=self.manager.import_tvlist(self.changed);self.run_job()
        self.assertEqual(self.manager.tvlist_status(result['id'])['state'],'complete')
        self.assertEqual(self.manager.values['revision'],3)
        self.assertEqual(self.manager.values['applied_revision'],3)
        self.assertEqual(self.manager.values['streams'][0]['id'],A)
        self.assertEqual(self.manager.values['streams'][0]['backend_id'],'host-id')
        host=self.backend.config['TunerHosts'][0];guide=self.backend.config['ListingProviders'][0]
        self.assertEqual(host['Url'],self.changed['streams'][0]['url'])
        self.assertEqual(host['HttpHeaders'],self.host['HttpHeaders'])
        self.assertEqual(guide,self.guide);self.assertEqual(self.backend.config['OtherOption'],{'preserve':True})
        self.assertTrue((self.data/'debian-service-stop.flag').exists())
        self.assertFalse(self.manager.tvlist_path.exists())

    def test_artwork_is_compacted_into_one_recoverable_journal_plan(self):
        import tvlist_channel_assets as assets
        plan={'version':1,'before':{'fixture':'before'},'after':{'fixture':'after'}}
        value={**self.changed,'assets':{'version':1,'logos':[]}}
        atomic=setup.atomic;prepared=[]
        def capture(path,job,*args,**kwargs):
            if Path(path)==self.manager.tvlist_path and job.get('phase')=='prepared':
                prepared.append(copy.deepcopy(job))
            return atomic(path,job,*args,**kwargs)
        with (patch.object(assets,'prepare_assets',return_value=plan) as prepare,
              patch.object(assets,'apply_assets'),patch.object(setup,'atomic',side_effect=capture)):
            result=self.manager.import_tvlist(value)
            queued=json.loads(self.manager.tvlist_path.read_text())
            self.assertNotIn('assets',queued['document'])
            self.assertEqual(queued['assets_plan'],plan)
            self.run_job()
        self.assertEqual(prepare.call_count,1)
        self.assertEqual(len(prepared),1)
        self.assertNotIn('assets',prepared[0]['document'])
        self.assertEqual(prepared[0]['assets_plan'],plan)
        self.assertEqual(self.manager.tvlist_status(result['id'])['state'],'complete')

    def test_identical_roundtrip_is_a_noop_with_exact_source_ids_and_no_restart(self):
        raw=self.manager.path.read_bytes();result=self.manager.import_tvlist(self.manager.export_tvlist())
        self.assertFalse(result['pending']);self.assertEqual(result['state'],'complete')
        self.assertEqual(self.manager.values,self.before);self.assertEqual(self.manager.path.read_bytes(),raw)
        self.assertEqual(self.backend.calls,[]);self.assertFalse((self.data/'debian-service-stop.flag').exists())

    def test_ambiguous_engine_post_failure_rolls_back_entire_configuration(self):
        result=self.manager.import_tvlist(self.changed);self.backend.fail_post=True;self.run_job()
        self.assertEqual(self.manager.tvlist_status(result['id'])['state'],'failed')
        self.assertEqual(self.backend.config,self.engine_before);self.assertEqual(self.manager.values,self.before)
        self.assertEqual(json.loads(self.manager.path.read_text()),self.before)
        self.assertFalse((self.data/'debian-service-stop.flag').exists())

    def test_new_inline_playlist_file_is_written_before_engine_apply_and_removed_on_failed_apply(self):
        text='#EXTM3U\n#EXTINF:-1,Fixture\n'+URL+'\n'
        self.changed['streams'][0].update(url='',playlist=text)
        self.manager._wait_for_guide=Mock(side_effect=setup.LocalChannelsError('Fixture guide failed'))
        result=self.manager.import_tvlist(self.changed)
        proposed=tvlist.merge(self.before,self.changed,self.manager.root)
        path=Path(proposed['streams'][0]['url']);original=self.backend.call
        def checked(path_name,method='GET',body=None,**query):
            if path_name=='System/Configuration/livetv' and method=='POST' and body['TunerHosts'][0]['Url']!=URL:
                self.assertTrue(path.is_file());self.assertEqual(path.read_bytes(),text.encode())
            return original(path_name,method,body,**query)
        self.backend.call=checked
        with patch.dict(sys.modules,{'pwd':None}):self.run_job()
        self.assertEqual(self.manager.tvlist_status(result['id'])['state'],'failed')
        self.assertFalse(path.exists());self.assertEqual(self.backend.config,self.engine_before)
        self.assertEqual(self.manager.values,self.before)

    def test_logo_application_failure_restores_prepared_assets_and_entire_source_configuration(self):
        import tvlist_channel_assets as assets
        changed={**self.changed,'assets':{'version':1,'logos':[]}}
        plan={'version':1,'before':{'fixed':'old'},'after':{'fixed':'new'}}
        self.data.mkdir();marker=self.data/'test-asset';marker.write_text('old')
        def failed_apply(data,prepared):
            self.assertEqual(prepared,plan);marker.write_text('new');raise OSError('Fixture interrupted asset write')
        def recover(data,prepared):
            self.assertEqual(prepared,plan);marker.write_text('old')
        with patch.object(assets,'prepare_assets',return_value=plan),patch.object(assets,'apply_assets',side_effect=failed_apply),patch.object(assets,'recover_assets',side_effect=recover):
            result=self.manager.import_tvlist(changed);self.run_job()
        self.assertEqual(marker.read_text(),'old')
        self.assertEqual(self.manager.tvlist_status(result['id'])['state'],'failed')
        self.assertEqual(self.manager.values,self.before);self.assertEqual(self.backend.config,self.engine_before)
        self.assertFalse((self.data/'debian-service-stop.flag').exists())

    def test_guide_apply_failure_restores_engine_sources_and_private_stream_wrappers(self):
        self.changed['streams'][0]['kind']='stream'
        wrappers=self.manager.root/'streams';wrappers.mkdir();path=wrappers/(A+'.m3u');path.write_text('original wrapper')
        def wrapper(row):path.write_text('new wrapper');return str(path)
        self.manager._stream_url=wrapper
        self.manager._wait_for_guide=Mock(side_effect=setup.LocalChannelsError('Fixture guide failed'))
        result=self.manager.import_tvlist(self.changed);self.run_job()
        self.assertEqual(path.read_text(),'original wrapper')
        self.assertEqual(self.backend.config,self.engine_before);self.assertEqual(self.manager.values,self.before)
        self.assertFalse(self.manager.tvlist_status(result['id'])['ok'])

    def test_source_persistence_failure_rolls_back_engine_before_reporting_failure(self):
        self.manager.import_tvlist(self.changed);persist=self.manager._persist;calls=[]
        def fail_once():
            calls.append(1)
            if len(calls)==1:raise OSError('Fixture disk failure')
            persist()
        self.manager._persist=fail_once;self.run_job()
        self.assertEqual(self.manager.values,self.before);self.assertEqual(self.backend.config,self.engine_before)
        self.assertEqual(self.manager.tvlist_result['state'],'failed')

    def test_concurrent_source_edits_cannot_mix_into_a_pending_import(self):
        self.manager.import_tvlist(self.changed)
        with self.assertRaises(setup.LocalChannelsError):self.manager.save('streams','Other',URL)
        with self.assertRaises(setup.LocalChannelsError):self.manager.remove('streams',A)
        self.assertEqual(self.manager.values,self.before)

    def test_invalid_last_source_never_creates_a_job_or_partial_import(self):
        invalid=copy.deepcopy(self.changed);invalid['epg'].append(dict(id=D,name='Bad',url='file:///tmp/epg'))
        with self.assertRaises(tvlist.TvListError):self.manager.import_tvlist(invalid)
        self.assertFalse(self.manager.tvlist_path.exists());self.assertEqual(self.manager.values,self.before)

    def test_crash_recovery_restores_a_prepared_transaction_instead_of_reapplying_it(self):
        result=self.manager.import_tvlist(self.changed);job=copy.deepcopy(self.manager.tvlist_job)
        job.update(phase='prepared',before=self.before,backend_before=self.engine_before,stream_files={})
        self.backend.config['OtherOption']={'changed':True};self.manager._run_tvlist(job)
        self.assertEqual(self.backend.config,self.engine_before);self.assertEqual(self.manager.values,self.before)
        self.assertEqual(self.manager.tvlist_status(result['id'])['state'],'failed')

    def test_new_sources_get_new_backend_ids_without_changing_existing_or_unowned_sources(self):
        foreign={'Id':'foreign-host','Type':'m3u','Url':'https://fixture.invalid/foreign.m3u','PrivateOption':'keep'}
        self.backend.config['TunerHosts'].append(copy.deepcopy(foreign))
        self.changed['streams'].append(stream(C,'https://fixture.invalid/added.m3u'))
        self.changed['epg'].append(dict(id=D,name='Added guide',url='https://fixture.invalid/added.xml'))
        self.manager.import_tvlist(self.changed);self.run_job()
        self.assertEqual(self.manager.values['streams'][0]['backend_id'],'host-id')
        self.assertEqual(self.manager.values['epg'][0]['backend_id'],'guide-id')
        self.assertNotEqual(self.manager.values['streams'][1]['backend_id'],'host-id')
        self.assertNotEqual(self.manager.values['epg'][1]['backend_id'],'guide-id')
        self.assertIn(foreign,self.backend.config['TunerHosts'])
        self.assertEqual(self.manager.values['streams'][1]['url'],'https://fixture.invalid/added.m3u')

    def test_failed_engine_recovery_retains_private_journal_and_never_claims_success(self):
        result=self.manager.import_tvlist(self.changed)
        original=self.backend.call
        def unavailable(path,method='GET',body=None,**query):
            if path=='System/Configuration/livetv' and method=='POST':raise OSError('Fixture private URL unavailable')
            return original(path,method,body,**query)
        self.backend.call=unavailable;self.run_job()
        status=self.manager.tvlist_status(result['id'])
        self.assertFalse(status['ok']);self.assertFalse(status['pending'])
        self.assertEqual(status['state'],'recovery-needed')
        self.assertNotIn(URL,json.dumps(status));self.assertTrue(self.manager.tvlist_path.exists())
        self.assertEqual(self.manager.values,self.before)
        # A subsequent helper recovery can restore the saved complete state.
        self.backend.call=original;self.manager._run_tvlist(self.manager.tvlist_job)
        self.assertEqual(self.manager.tvlist_status(result['id'])['state'],'failed')
        self.assertFalse(self.manager.tvlist_path.exists())

    def test_status_file_failure_after_commit_cannot_roll_back_committed_sources(self):
        result=self.manager.import_tvlist(self.changed);atomic=setup.atomic;failed=[]
        def fail_complete_status(path,value,*args,**kwargs):
            if Path(path).name=='tvlist-result.json' and value.get('state')=='complete' and not failed:
                failed.append(1);raise OSError('Fixture progress-file error')
            return atomic(path,value,*args,**kwargs)
        with patch.object(setup,'atomic',side_effect=fail_complete_status):self.run_job()
        self.assertEqual(self.manager.values['streams'][0]['url'],self.changed['streams'][0]['url'])
        self.assertEqual(self.backend.config['TunerHosts'][0]['Url'],self.changed['streams'][0]['url'])
        self.assertEqual(self.manager.tvlist_status(result['id'])['state'],'complete')
        self.assertEqual(json.loads(self.manager.tvlist_path.read_text())['phase'],'committed')
        self.manager._run_tvlist(self.manager.tvlist_job)
        self.assertFalse(self.manager.tvlist_path.exists())
        self.assertTrue((self.data/'debian-service-stop.flag').exists())


class PairedHttpTests(unittest.TestCase):
    def test_file_routes_require_pairing_preserve_urls_and_handle_more_than_8kb(self):
        import desktop_api
        with tempfile.TemporaryDirectory() as folder:
            service=desktop_api.Service(state=Path(folder)/'state',data=Path(folder)/'data',media=Mock(),
                version=lambda:{'version':'fixture'},activity=Mock(),pc_libraries=Mock(),display=Mock())
            server=desktop_api.Server(('127.0.0.1',0),service.handler())
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def request(method,path,value=None,token=True):
                headers={'Content-Type':'application/json'}
                if token:headers['Authorization']='Bearer fixture'
                body=None if value is None else json.dumps(value).encode()
                connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
                try:
                    connection.request(method,path,body,headers);response=connection.getresponse()
                    return response.status,dict(response.getheaders()),json.loads(response.read())
                finally:connection.close()
            root='/v1/local-channels/tvlist'
            try:
                with patch('local_channels.export_tvlist',return_value=document()) as export, \
                     patch('local_channels.import_tvlist',return_value={'ok':True,'pending':True,'id':A}) as imported, \
                     patch('local_channels.tvlist_status',return_value={'ok':True,'pending':False,'id':A,'state':'complete'}):
                    for method,path in (('GET',root),('POST',root),('GET',root+'/status?id='+A)):
                        self.assertEqual(request(method,path,document() if method=='POST' else None,False)[0],401)
                    export.assert_not_called();imported.assert_not_called()
                    service.pairing.clients[hashlib.sha256(b'fixture').hexdigest()]={}
                    status,headers,value=request('GET',root)
                    self.assertEqual(status,200);self.assertEqual(value,document())
                    self.assertEqual(headers['Cache-Control'],'no-store')
                    self.assertIn('LocalChannels.TVLIST',headers['Content-Disposition'])
                    large=document([stream(f'{n:032x}','https://fixture.invalid/'+('a'*3000)+str(n)) for n in range(1,6)],[])
                    self.assertEqual(request('POST',root,large)[0],202)
                    self.assertEqual(imported.call_args.args[0],large)
                    self.assertEqual(request('GET',root+'/status?id='+A)[2]['state'],'complete')
            finally:
                server.shutdown();server.server_close();thread.join();service.pool.shutdown(wait=True)


if __name__=='__main__':unittest.main()
