"""Real local HTTP API fixtures; no Emby account or external media is used."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import unittest
import uuid
from urllib.parse import parse_qs,urlsplit
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from emby_client import EmbyClient,normal_id,raw_id,normalise


class EmbyHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.calls=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):self.do_GET()
            def do_GET(self):
                path=urlsplit(self.path);query=parse_qs(path.query)
                payload=json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'null')
                cls.calls.append((self.command,path.path,query,dict(self.headers),payload))
                if self.headers.get('X-Emby-Token')!='fixture-token':self.send_error(403);return
                if path.path=='/emby/LiveTv/Denied':self.send_error(403);return
                if path.path=='/emby/LiveTv/Unavailable':self.send_error(404);return
                if path.path=='/emby/Users/Me':value={'Id':'7','Name':'Selected account'}
                elif path.path.endswith('/PlaybackInfo'):
                    value={'MediaSources':[{'Id':'456','ItemId':'123','Container':'mp4','RunTimeTicks':600000000,
                        'MediaStreams':[{'Index':0,'Type':'Video','Codec':'h264'}]}],'PlaySessionId':'session-raw'}
                elif path.path=='/emby/Items':
                    value={'Items':[{'Id':'123','Name':'Fixture Film','Type':'Movie','ProviderIds':{'Tmdb':'12345'},
                        'ImageTags':{'Primary':'image-tag'},'UserData':{'PlaybackPositionTicks':10000000}}],'TotalRecordCount':1}
                elif path.path=='/emby/Shows/10/Episodes':
                    value={'Items':[{'Id':'12','SeriesId':'10','SeasonId':'11','Type':'Episode','IndexNumber':2}],'TotalRecordCount':1}
                elif path.path=='/emby/Users/user-a/Items/123':value={'Id':'123','Name':'Fixture Film','Type':'Movie'}
                elif path.path=='/emby/LiveTv/Programs':
                    value={'Items':[{'Id':'33','ChannelId':'32','Name':'Programme'}],'TotalRecordCount':1}
                elif path.path.endswith('/Images/Primary') or path.path.endswith('/stream'):
                    body=b'fixture-media';self.send_response(200);self.send_header('Content-Length',str(len(body)))
                    self.end_headers();self.wfile.write(body);return
                else:value={}
                body=json.dumps(value).encode();self.send_response(200);self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.url='http://127.0.0.1:'+str(cls.server.server_address[1])

    @classmethod
    def tearDownClass(cls):cls.server.shutdown();cls.server.server_close();cls.thread.join(timeout=2)

    def setUp(self):self.calls.clear();self.client=EmbyClient(self.url,'fixture-token','user-a');self.key=self.client.normal_id

    def test_decimal_ids_round_trip_without_process_state(self):
        for value in ('0','1','000123','18446744073709551615','00000000000000000123'):
            self.assertEqual(raw_id(uuid.UUID(normal_id(value)).hex),value)

    def test_related_ids_normalize_but_provider_ids_and_stream_indices_do_not(self):
        value=normalise({'Id':'123','SeriesId':'10','ProviderIds':{'Tmdb':'123'},'MediaStreams':[{'Index':2}]})
        self.assertEqual(raw_id(value['Id']),'123');self.assertEqual(raw_id(value['SeriesId']),'10')
        self.assertEqual(value['ProviderIds'],{'Tmdb':'123'});self.assertEqual(value['MediaStreams'][0]['Index'],2)

    def test_browse_uses_selected_account_and_returns_uuid_keys(self):
        from jellyfin_source import ApiSource
        item=ApiSource(self.client).item(self.key('123'))
        self.assertEqual(item['Id'],self.key('123'));self.assertEqual(self.calls[-1][1],'/emby/Users/user-a/Items/123')
        self.assertEqual(self.calls[-1][3]['X-Emby-Token'],'fixture-token')

    def test_library_and_episode_identifiers_survive_existing_uuid_consumers(self):
        page=self.client.get('Items',userId=self.client.user_id)
        self.assertEqual(uuid.UUID(page['Items'][0]['Id']).hex,self.key('123'))
        episodes=self.client.get('Shows/'+self.key('10')+'/Episodes',UserId='user-a')
        self.assertEqual(raw_id(episodes['Items'][0]['SeriesId']),'10')
        self.assertEqual(self.calls[-1][1],'/emby/Shows/10/Episodes')

    def test_playback_info_reverses_item_source_and_payload_ids(self):
        info=self.client.post('Items/'+self.key('123')+'/PlaybackInfo',{'Id':self.key('123'),'UserId':'user-a'})
        self.assertEqual(self.calls[-1][4]['Id'],'123')
        self.assertEqual(raw_id(info['MediaSources'][0]['Id']),'456')
        self.assertEqual(info['PlaySessionId'],'session-raw')

    def test_raw_image_and_video_transport_reverses_ids_and_keeps_range(self):
        self.assertEqual(self.client.get_bytes('Items/'+self.key('123')+'/Images/Primary'),b'fixture-media')
        with self.client.open('Videos/'+self.key('123')+'/stream',MediaSourceId=self.key('456'),
                              headers={'Range':'bytes=10-20'}) as response:self.assertEqual(response.read(),b'fixture-media')
        self.assertEqual(self.calls[-1][1],'/emby/Videos/123/stream')
        self.assertEqual(self.calls[-1][2]['MediaSourceId'],['456']);self.assertEqual(self.calls[-1][3]['Range'],'bytes=10-20')

    def test_guide_keeps_canonical_uuid_relations_and_raw_channel_query(self):
        page=self.client.get('LiveTv/Programs',ChannelIds=self.key('32'))
        self.assertEqual(page['Items'][0]['ChannelId'],self.key('32'))
        self.assertEqual(self.calls[-1][2]['ChannelIds'],['32'])

    def test_missing_live_plugin_is_empty_but_permission_denial_remains_error(self):
        self.assertEqual(self.client.get('LiveTv/Unavailable'),{'Items':[],'TotalRecordCount':0})
        with self.assertRaisesRegex(ValueError,'HTTP 403'):self.client.get('LiveTv/Denied')

    def test_user_id_is_discovered_on_the_same_token(self):
        client=EmbyClient(self.url,'fixture-token')
        self.assertEqual(raw_id(client.user_id),'7')
        self.assertEqual(self.calls[-1][1],'/emby/Users/Me')

    def test_raw_paths_cannot_select_another_server(self):
        with self.assertRaises(ValueError):self.client.request_url('https://elsewhere.test/private')

    def test_overlapping_numeric_items_are_scoped_to_the_selected_account(self):
        other=EmbyClient(self.url,'fixture-token','user-b')
        other_server=EmbyClient('https://another.test','fixture-token','user-a')
        self.assertNotEqual(self.key('123'),other.normal_id('123'))
        self.assertNotEqual(self.key('123'),other_server.normal_id('123'))
        with self.assertRaisesRegex(ValueError,'different account'):
            other.request_url('Videos/'+self.key('123')+'/stream')


if __name__=='__main__':unittest.main()
