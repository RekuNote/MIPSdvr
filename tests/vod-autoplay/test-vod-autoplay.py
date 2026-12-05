"""Production autoplay decisions with owned files/fake provider and native RPC.

No running client, VHD, firmware database, network service or TV is touched.
"""
import configparser
import ast
import copy
import http.client
import http.server
import json
import os
import re
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'runtime/tools'))
import vod_autoplay as vod
from desktop_device_actions import DeviceActions

CURRENT='1'*32;NEXT='2'*32;SERIES='3'*32;OWNER='4'*32;LIBRARY='5'*32
def episode(identity,season,number):
    return {'Id':identity,'Type':'Episode','Name':'Fixture episode','SeriesId':SERIES,
            'ParentIndexNumber':season,'IndexNumber':number,'RunTimeTicks':300_000_000}

class Client:
    url='https://provider.invalid';user_id='fixture-user'
    def __init__(self):
        self.policy={'EnableMediaPlayback':True};self.items={CURRENT:episode(CURRENT,4,2),NEXT:episode(NEXT,4,3)}
        self.episodes=list(self.items.values());self.requests=[];self.playable=True
    def get(self,path,**kwargs):
        self.requests.append((path,kwargs))
        if path=='Users/'+self.user_id:return {'Policy':dict(self.policy)}
        if path.startswith('Users/'+self.user_id+'/Items/'):return copy.deepcopy(self.items[path.rsplit('/',1)[1]])
        if path==f'Shows/{SERIES}/Episodes':
            if set(kwargs)-{'userId','startIndex','limit','isMissing','_timeout'}:
                raise AssertionError('Unsupported GetEpisodes query; compare official TvShowsController')
            offset=kwargs['startIndex'];limit=kwargs['limit']
            return {'Items':copy.deepcopy(self.episodes[offset:offset+limit]),'TotalRecordCount':len(self.episodes)}
        if path.endswith('/Ancestors'):return [{'Id':LIBRARY}]
        if path.endswith('/PlaybackInfo'):return {'MediaSources':[{'Id':'fixture-source'}] if self.playable else []}
        raise AssertionError('Unexpected provider operation')

class Downloads:
    def item(self,*unused):return None
    def read(self,*unused):return None
    def file(self,*unused):return None

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.config=self.root/'settings.ini';self.config.write_text('[unrelated]\nkeep = owned-sentinel\n')
        self.env=patch.dict(os.environ,{'OPENTE3_CONFIG':str(self.config)});self.env.start()
        self.clock=patch.object(vod.time,'monotonic',return_value=200.);self.clock.start()
        self.folder=self.root/'linuxfs/sessions/fixture/run';self.folder.mkdir(parents=True)
        (self.root/'jellyfin').mkdir()
        (self.root/'viewer-session.json').write_text(json.dumps({'session_id':'fixture','running':True}))
        self.media={'session':'fixture','kind':'vod','id':CURRENT,'owner':OWNER};self.write_media()
        (self.folder/'opente3-vod-active').write_text(CURRENT)
        self.client=Client()
        self.owner=SimpleNamespace(client=self.client,provider_section='jellyfin.us2')
        self.owner.item=lambda identity:self.client.get(f'Users/{self.client.user_id}/Items/{identity}')
        self.source=SimpleNamespace(sources=[('jellyfin.us2',self.owner)])
        self.remembered=[]
        def remember(item):self.remembered.append(item);return 0x40000001
        self.adapter=SimpleNamespace(source=self.source,lock=threading.RLock(),remember=remember,
            on_demand=SimpleNamespace(lock=threading.RLock(),items={},numbers={},bookmarks={},titles=SimpleNamespace(remote={})))
        self.actions=DeviceActions(lambda:self.adapter,downloads_factory=lambda *_:Downloads(),play_verified=True)
        self.coordinator=vod.Coordinator(self.root)
    def tearDown(self):self.clock.stop();self.env.stop();self.temp.cleanup()
    def write_media(self):(self.root/'jellyfin/current-media.json').write_text(json.dumps(self.media))
    def write(self,name,value):
        (self.folder/(vod.PREFIX+name)).write_text(json.dumps(value))
    def state(self):return json.loads((self.folder/(vod.PREFIX+'state.json')).read_text())
    def ready(self):
        vod.set_enabled(True,self.config)
        proof=vod.begin(self.root,CURRENT,OWNER,self.client,30000)
        value=self.state();value['started']=180.;self.write('state.json',value)
        self.assertTrue(vod.transport_finished(self.root,proof,reason='eof',exit_code=0,read_timeout=False,progress={'out_time_us':'30000000'}))
        self.write('presented.json',{'owner':OWNER,'position_ms':30000,'observed':199.})
        path=self.folder/(vod.PREFIX+'eos');path.write_text(OWNER+' '+CURRENT+'\n')
        stamp=time.time()-1.5;os.utime(path,(stamp,stamp))
        return proof
    def test_default_off_and_persistence_preserves_other_settings(self):
        self.assertFalse(vod.enabled());self.assertIsNotNone(vod.begin(self.root,CURRENT,OWNER,self.client,30000))
        self.assertFalse((self.folder/(vod.PREFIX+'enabled')).exists())
        self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions));self.assertFalse(self.client.requests)
        vod.set_enabled(True,self.config);self.assertTrue(vod.enabled())
        vod.set_enabled(False,self.config);self.assertFalse(vod.enabled())
        self.assertIn('owned-sentinel',self.config.read_text())
        with self.assertRaises(ValueError):vod.set_enabled('yes',self.config)
    def test_invalid_boolean_fails_closed(self):
        self.config.write_text('[playback]\nautoplay_next_episode = maybe\n');self.assertFalse(vod.enabled())
    def test_all_proofs_use_existing_native_route_and_exact_provider_map(self):
        self.ready();native=self.coordinator.prepare(self.adapter,self.actions)
        self.assertEqual(native,{'type':'uiNavigate','uri':'x-tivo:classicui:playback','parameters':{'recordingId':'tivo:rc.1073741825'}})
        self.assertEqual(self.remembered[0]['Id'],NEXT);self.assertEqual(self.remembered[0]['_server'],'jellyfin.us2')
        pending=(self.folder/(vod.PREFIX+'next')).read_text().split()
        self.assertEqual(pending[0],NEXT);self.assertEqual(pending[2],OWNER)
    def test_repeated_eos_is_suppressed_even_after_coordinator_restart(self):
        self.ready();self.assertIsNotNone(self.coordinator.prepare(self.adapter,self.actions))
        self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
        self.assertIsNone(vod.Coordinator(self.root).prepare(self.adapter,self.actions));self.assertEqual(len(self.remembered),1)
    def test_http_eof_without_native_eof_does_not_advance(self):
        self.ready();(self.folder/(vod.PREFIX+'eos')).unlink();self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
    def test_unpresented_or_old_decoder_tail_does_not_advance(self):
        self.ready();self.write('presented.json',{'owner':OWNER,'position_ms':10000,'observed':199.})
        self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
        self.write('presented.json',{'owner':OWNER,'position_ms':30000,'observed':100.})
        self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
    def test_stop_error_timeout_or_truncated_source_is_never_clean(self):
        for values in ({'reason':'connection','exit_code':0,'read_timeout':False,'progress':{'out_time_us':'30000000'}},
                       {'reason':'MediaError','exit_code':1,'read_timeout':False,'progress':{'out_time_us':'30000000'}},
                       {'reason':'eof','exit_code':0,'read_timeout':True,'progress':{'out_time_us':'30000000'}},
                       {'reason':'eof','exit_code':None,'read_timeout':False,'progress':{'out_time_us':'30000000'}},
                       {'reason':'eof','exit_code':0,'read_timeout':False,'progress':{'out_time_us':'1000000'}}):
            proof=self.ready();self.assertFalse(vod.transport_finished(self.root,proof,**values))
            self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
    def test_recent_user_stop_or_seek_cancels_even_with_full_tail(self):
        self.ready();(self.folder/(vod.PREFIX+'key')).write_text(OWNER+' '+CURRENT)
        self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
    def test_pause_or_trick_does_not_advance(self):
        for fields in ({'paused':True,'trick':False},{'paused':False,'trick':True}):
            self.ready();self.write('decoder-control.json',{'owner':OWNER,**fields})
            self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
    def test_native_dvr_has_no_vod_ownership_and_live_switch_cancels(self):
        vod.set_enabled(True,self.config);(self.folder/'opente3-vod-active').unlink()
        self.assertIsNone(vod.begin(self.root,CURRENT,OWNER,self.client,30000))
        (self.folder/'opente3-vod-active').write_text(CURRENT);self.ready()
        self.media['kind']='live';self.write_media();self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
    def test_seek_replacement_generation_rejects_old_eof(self):
        self.ready();self.media['owner']='6'*32;self.write_media()
        vod.begin(self.root,CURRENT,'6'*32,self.client,30000,start_ms=29000)
        self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
    def test_movie_and_last_episode_do_not_start_anything(self):
        self.ready();self.client.items[CURRENT]['Type']='Movie'
        self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions));self.assertFalse(self.remembered)
        self.client.items[CURRENT]['Type']='Episode';self.client.episodes=[self.client.items[CURRENT]]
        self.assertIsNone(vod.next_episode(self.source,CURRENT,vod.fingerprint(self.client)))
    def test_disabled_or_unplayable_next_episode_is_rejected(self):
        self.client.policy['IsDisabled']=True
        self.assertIsNone(vod.next_episode(self.source,CURRENT,vod.fingerprint(self.client)))
        self.client.policy.clear();self.client.playable=False
        self.assertIsNone(vod.next_episode(self.source,CURRENT,vod.fingerprint(self.client)))
    def test_provider_match_is_exact_and_cannot_fall_through(self):
        other=Client();other.url='https://other.invalid';other.requests=[]
        self.source.sources.insert(0,('jellyfin',SimpleNamespace(client=other)))
        result=vod.next_episode(self.source,CURRENT,vod.fingerprint(self.client))
        self.assertEqual(result['section'],'jellyfin.us2');self.assertFalse(other.requests)
        self.assertIsNone(vod.next_episode(self.source,CURRENT,'0'*64))
    def test_cross_series_and_ambiguous_numbering_are_rejected(self):
        self.client.episodes[1]['SeriesId']='7'*32
        self.assertIsNone(vod.next_episode(self.source,CURRENT,vod.fingerprint(self.client)))
        self.client.episodes[1]['SeriesId']=SERIES
        duplicate=episode('8'*32,4,3);self.client.episodes.append(duplicate)
        self.assertIsNone(vod.next_episode(self.source,CURRENT,vod.fingerprint(self.client)))
    def test_actual_episode_order_crosses_season_and_honors_double_episode(self):
        self.client.items[CURRENT]['IndexNumberEnd']=3
        following=episode('8'*32,5,1);self.client.items['8'*32]=following
        self.client.episodes=[following,*self.client.items.values()][:3]
        self.client.episodes=[self.client.items[CURRENT],self.client.items[NEXT],following]
        result=vod.next_episode(self.source,CURRENT,vod.fingerprint(self.client));self.assertEqual(result['identity'],'8'*32)
    def test_library_selection_pending_or_removed_prevents_continuation(self):
        self.owner.selected_libraries=lambda:None
        self.assertIsNone(vod.next_episode(self.source,CURRENT,vod.fingerprint(self.client)))
        self.owner.selected_libraries=lambda:[]
        self.assertIsNone(vod.next_episode(self.source,CURRENT,vod.fingerprint(self.client)))
        self.owner.selected_libraries=lambda:[{'Id':LIBRARY}]
        self.assertIsNotNone(vod.next_episode(self.source,CURRENT,vod.fingerprint(self.client)))
    def test_next_episode_also_must_belong_to_selected_library(self):
        self.owner.selected_libraries=lambda:[{'Id':LIBRARY}]
        original=self.client.get
        def request(path,**kwargs):
            if path==f'Items/{NEXT}/Ancestors':return [{'Id':'9'*32}]
            return original(path,**kwargs)
        self.client.get=request
        self.assertIsNone(vod.next_episode(self.source,CURRENT,vod.fingerprint(self.client)))
    def test_short_or_repeated_rapid_completion_cannot_run_away(self):
        self.ready();value=self.state();value['started']=199.;self.write('state.json',value)
        self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
        value['started']=180.;self.write('state.json',value);self.coordinator.last_dispatch=195.
        self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
    def test_decoder_witness_only_accepts_displayed_normal_tail(self):
        self.ready();path=self.folder/(vod.PREFIX+'presented.json');path.unlink()
        witness=vod.DecoderWitness(self.root)
        witness.presented(30,paused=True);witness.presented(30,trick_mode=2);witness.presented(10)
        self.assertFalse(path.exists());witness.presented(30);self.assertTrue(path.exists())
    def test_session_change_and_expired_candidate_are_rejected(self):
        self.ready();value=self.state();value['finished']=150.;self.write('state.json',value)
        self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
        self.ready();(self.root/'viewer-session.json').write_text(json.dumps({'session_id':'other','running':True}))
        self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
    def test_enabling_during_current_episode_arms_native_proof_without_restart(self):
        vod.begin(self.root,CURRENT,OWNER,self.client,30000)
        self.assertFalse((self.folder/(vod.PREFIX+'enabled')).exists())
        vod.set_enabled(True,self.config);self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
        self.assertTrue((self.folder/(vod.PREFIX+'enabled')).exists())
        vod.set_enabled(False,self.config);self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
        self.assertFalse((self.folder/(vod.PREFIX+'enabled')).exists())
    def test_new_recording_after_provider_lookup_still_cancels_before_navigation(self):
        self.ready();actions=self.actions
        class Changed:
            def prepare(inner,request):
                result=actions.prepare(request);(self.folder/'opente3-vod-active').unlink();return result
        self.assertIsNone(self.coordinator.prepare(self.adapter,Changed()))
        self.assertFalse((self.folder/(vod.PREFIX+'next')).exists())
    def test_provider_failure_does_not_retry_or_skip_to_another_series(self):
        self.ready();calls=[]
        def fail(*args,**kwargs):calls.append(args);raise OSError('owned fixture unavailable')
        self.client.get=fail
        self.assertIsNone(self.coordinator.prepare(self.adapter,self.actions))
        self.assertIsNone(vod.Coordinator(self.root).prepare(self.adapter,self.actions));self.assertEqual(len(calls),1)
    def test_native_settings_menu_limit_and_visible_toggle(self):
        import opente3_menu
        with patch.dict(sys.modules,{
            'local_channels':SimpleNamespace(status=lambda:{'installed':True}),
            'battery_info':SimpleNamespace(snapshot=lambda:{'available':True},enabled=lambda config:True),
            'uhd':SimpleNamespace(enabled=lambda config:False)}),patch(
                'debian_config.managed_jellyfin_servers',return_value=[{'section':'jellyfin'},{'section':'jellyfin.2'}]):
            rows=opente3_menu.items()
        self.assertEqual(len(rows),len(opente3_menu.ITEMS)+opente3_menu.MAX_EXTRA)
        self.assertIn(('TvSettings:OpenTE3Autoplay','Autoplay Next Episode: Off'),rows)
    def test_original_settings_control_saves_without_restart_or_hardware_access(self):
        tools=ROOT/'runtime/tools'
        tree=ast.parse((tools/'jellyfin_media.py').read_text())
        node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='opente3_control')
        namespace={'re':re};exec(compile(ast.Module(body=[node],type_ignores=[]),'actual-opente3-control','exec'),namespace)
        menus=[]
        with patch.dict(sys.modules,{'setup_linux_translation':SimpleNamespace(data_root=lambda:self.root),
                                    'opente3_menu':SimpleNamespace(show=lambda *args:menus.append(args))}):
            self.assertTrue(namespace['opente3_control']('/control/opente3/autoplay-next'))
        self.assertTrue(vod.enabled());self.assertEqual(len(menus),1)
        self.assertFalse((self.root/'debian-service-stop.flag').exists())
    def test_actual_decoder_witness_occurs_only_after_accepted_surface_commit(self):
        tools=ROOT/'runtime/tools'
        tree=ast.parse((tools/'nexus_decoder.py').read_text())
        pump=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Pump')
        method=next(n for n in pump.body if isinstance(n,ast.FunctionDef) and n.name=='present_video')
        namespace={};exec(compile(ast.Module(body=[method],type_ignores=[]),'actual-present-video','exec'),namespace)
        events=[]
        class Plane:
            accepted=False;visible=True
            def prepare(inner,frame):events.append('prepare');return frame
            def begin(inner,pump):events.append('begin')
            def publish_prepared(inner,*args):events.append('commit');return inner.accepted
        plane=Plane()
        subject=SimpleNamespace(plane=plane,video_enabled=True,stopped=False,trick_mode=0,
            speed=1,paused=False,presented_frames=0,metrics={},condition=threading.Condition(),
            pace=lambda stamp,**kw:events.append('pace') or True,
            autoplay=SimpleNamespace(presented=lambda *a,**k:events.append('witness')))
        frame=SimpleNamespace(time=30.)
        self.assertFalse(namespace['present_video'](subject,frame,(25,1),(1,1)))
        self.assertEqual(events,['prepare','pace','begin','commit']);self.assertEqual(subject.presented_frames,0)
        plane.accepted=True;events.clear()
        self.assertTrue(namespace['present_video'](subject,frame,(25,1),(1,1)))
        self.assertEqual(events,['prepare','pace','begin','commit','witness']);self.assertEqual(subject.presented_frames,1)
        plane.visible=False;events.clear()
        self.assertTrue(namespace['present_video'](subject,frame,(25,1),(1,1)))
        self.assertEqual(events,['prepare','pace','commit']);self.assertEqual(subject.presented_frames,2)
        self.assertEqual(subject.metrics['presented_by_trick_mode']['0'],2)
        subject.stopped=True;events.clear()
        self.assertFalse(namespace['present_video'](subject,frame,(25,1),(1,1)))
        self.assertEqual(events,['prepare'])
    def test_actual_http_post_route_toggles_setting_and_rejects_unknown_suffix(self):
        tools=ROOT/'runtime/tools'
        tree=ast.parse((tools/'jellyfin_media.py').read_text())
        control=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='opente3_control')
        gateway=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='MediaGateway')
        factory=next(n for n in gateway.body if isinstance(n,ast.FunctionDef) and n.name=='handler')
        namespace={'re':re,'BaseHTTPRequestHandler':http.server.BaseHTTPRequestHandler}
        exec(compile(ast.Module(body=[control,factory],type_ignores=[]),'actual-media-http-handler','exec'),namespace)
        handler=namespace['handler'](SimpleNamespace());menus=[]
        with patch.dict(sys.modules,{'setup_linux_translation':SimpleNamespace(data_root=lambda:self.root),
                                    'opente3_menu':SimpleNamespace(show=lambda *args:menus.append(args))}),patch('builtins.print'):
            with http.server.HTTPServer(('127.0.0.1',0),handler) as server:
                server.timeout=2
                def post(path):
                    thread=threading.Thread(target=server.handle_request,daemon=True);thread.start()
                    client=http.client.HTTPConnection(*server.server_address,timeout=2)
                    try:
                        client.request('POST',path,body=b'');response=client.getresponse()
                        return response.status,response.read()
                    finally:
                        client.close();thread.join(timeout=3);self.assertFalse(thread.is_alive())
                self.assertFalse(vod.enabled())
                self.assertEqual(post('/control/opente3/autoplay-next'),(200,b'ok\n'));self.assertTrue(vod.enabled())
                self.assertEqual(post('/control/opente3/autoplay-next/arbitrary')[0],404);self.assertTrue(vod.enabled())
                self.assertEqual(post('/control/opente3/autoplay-next'),(200,b'ok\n'));self.assertFalse(vod.enabled())
        self.assertEqual(len(menus),2);self.assertFalse((self.root/'debian-service-stop.flag').exists())

if __name__=='__main__':unittest.main()
