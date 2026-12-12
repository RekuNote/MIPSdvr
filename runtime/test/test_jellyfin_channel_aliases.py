"""Private verified channel aliases round-trip through the actual HTTP client."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import os,sys,tempfile,threading,unittest,uuid
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from jellyfin_catalog import Jellyfin
from jellyfin_channel_aliases import for_client
from jellyfin_channel_aliases import Aliases
from media_server_http import request_url

OLD=uuid.UUID(int=11).hex
NEW=uuid.UUID(int=12).hex
PROGRAM=uuid.UUID(int=101).hex


class ChannelAliasHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.calls=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):self.do_GET()
            def do_DELETE(self):self.do_GET()
            def do_GET(self):
                route=urlsplit(self.path)
                payload=json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'null')
                cls.calls.append((self.command,route.path,parse_qs(route.query),payload,self.headers.get('Authorization')))
                if route.path=='/base/Users/Me':value={'Id':'user-a'}
                elif route.path=='/base/LiveTv/Channels':
                    value={'Items':[{'Id':NEW,'Type':'TvChannel','Name':'Fixture channel',
                        'ProviderIds':{'Fixture':NEW},'Path':'https://media.invalid/'+NEW,
                        'DirectStreamUrl':'/Videos/'+NEW+'/stream'}]}
                elif route.path=='/base/LiveTv/Programs':value={'Items':[{'Id':PROGRAM,'ChannelId':NEW}]}
                elif route.path.endswith('/PlaybackInfo'):
                    value={'Id':NEW,'MediaSources':[{'Id':NEW,'ItemId':NEW,'Path':'https://media.invalid/'+NEW}]}
                else:value={'ChannelId':NEW}
                body=json.dumps(value).encode();self.send_response(200);self.send_header('Content-Length',str(len(body)))
                self.end_headers();self.wfile.write(body)
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        cls.worker=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.worker.start()
        cls.url='http://127.0.0.1:'+str(cls.server.server_address[1])+'/base'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.worker.join(timeout=2)

    def setUp(self):
        self.calls.clear();self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'aliases.json'
        self.row=dict(section='jellyfin.fixture',endpoint=self.url,user_id='user-a',
                      aliases=[dict(stable_id=OLD,raw_id=NEW,verified=True)])
        self.save()
        stub=patch('jellyfin_channel_aliases.CONFIG',self.path);stub.start();self.addCleanup(stub.stop)
        self.client=self.client_for()

    def save(self):
        pending=self.path.with_suffix('.new')
        pending.write_text(json.dumps(dict(version=1,accounts=[self.row])))
        pending.replace(self.path)

    def client_for(self,section='jellyfin.fixture',user='user-a',url=None):
        client=Jellyfin(url or self.url,'fixture-token',user,server_type='jellyfin')
        client.provider_section=section;return client

    def test_channel_and_guide_relations_keep_old_identity_without_changing_metadata_or_urls(self):
        channel=self.client.get('LiveTv/Channels')['Items'][0]
        self.assertEqual(channel['Id'],OLD)
        self.assertEqual(channel['ProviderIds'],{'Fixture':NEW})
        self.assertEqual(channel['Path'],'https://media.invalid/'+NEW)
        self.assertEqual(channel['DirectStreamUrl'],'/Videos/'+NEW+'/stream')
        guide=self.client.get('LiveTv/Programs',channelIds=OLD)['Items'][0]
        self.assertEqual(guide,dict(Id=PROGRAM,ChannelId=OLD))
        self.assertEqual(self.calls[-1][2]['channelIds'],[NEW])

    def test_api_paths_query_lists_and_timer_bodies_reverse_only_channel_identity_fields(self):
        payload=dict(ChannelId=OLD,Name=OLD,ProviderIds={'Fixture':OLD},Nested=[dict(ItemId=OLD)],
                     Path='https://media.invalid/'+OLD)
        result=self.client.post('Items/'+OLD+'/PlaybackInfo',payload,channelIds=OLD+','+PROGRAM,userId='user-a')
        call=self.calls[-1]
        self.assertEqual(call[1],'/base/Items/'+NEW+'/PlaybackInfo')
        self.assertEqual(call[2]['channelIds'],[NEW+','+PROGRAM]);self.assertEqual(call[2]['userId'],['user-a'])
        self.assertEqual(call[3],{**payload,'ChannelId':NEW,'Nested':[dict(ItemId=NEW)]})
        self.assertEqual(result['Id'],OLD)
        self.assertEqual(result['MediaSources'][0]['Id'],NEW)
        self.assertEqual(result['MediaSources'][0]['Path'],'https://media.invalid/'+NEW)
        self.assertIn('fixture-token',call[4])
        self.assertEqual(self.client.delete('LiveTv/Channels/'+OLD)['ChannelId'],OLD)
        self.assertEqual(self.calls[-1][1],'/base/LiveTv/Channels/'+NEW)

    def test_existing_image_and_video_transport_helpers_use_raw_channel_without_touching_media_source(self):
        for route in ('Items/'+OLD+'/Images/Primary','Videos/'+OLD+'/stream.ts'):
            address=request_url(self.client,route,mediaSourceId=OLD,ChannelId=OLD)
            parsed=urlsplit(address)
            self.assertIn(NEW,parsed.path);self.assertNotIn(OLD,parsed.path)
            self.assertEqual(parse_qs(parsed.query)['mediaSourceId'],[OLD])
            self.assertEqual(parse_qs(parsed.query)['ChannelId'],[NEW])

    def test_wrong_endpoint_user_section_or_provider_never_gets_an_alias(self):
        clients=[self.client_for(user='user-b'),self.client_for(section='jellyfin.other'),
                 self.client_for(url=self.url+'/other'),self.client_for(section=None)]
        clients.append(SimpleNamespace(url=self.url,user_id='user-a',provider_section='jellyfin.fixture',server_type='emby'))
        for client in clients:
            with self.subTest(scope=vars(client).get('provider_section')):
                self.assertEqual(for_client(client).identity(NEW),NEW)
        self.assertNotEqual(self.client.connection_stats_key,None)

    def test_missing_unverified_ambiguous_and_chained_pairs_fail_closed(self):
        invalid=[dict(stable_id=OLD,raw_id=NEW),dict(stable_id='invalid',raw_id=NEW,verified=True),
                 dict(stable_id=OLD,raw_id=OLD,verified=True)]
        for row in invalid:
            self.row['aliases']=[row];self.save()
            self.assertEqual(self.client.get('LiveTv/Channels')['Items'][0]['Id'],NEW)
        self.row['aliases']=[dict(stable_id=OLD,raw_id=NEW,verified=True),
                             dict(stable_id=NEW,raw_id=PROGRAM,verified=True)]
        self.save();self.assertEqual(for_client(self.client).identity(NEW),NEW)
        self.path.unlink();self.assertEqual(for_client(self.client).identity(NEW),NEW)

    def test_private_file_changes_activate_and_remove_without_changing_client_or_account_cache_key(self):
        before=self.client.connection_stats_key
        self.assertEqual(self.client.get('LiveTv/Channels')['Items'][0]['Id'],OLD)
        self.row['aliases']=[];self.save()
        self.assertEqual(self.client.get('LiveTv/Channels')['Items'][0]['Id'],NEW)
        self.row['aliases']=[dict(stable_id=OLD,raw_id=NEW,verified=True)];self.save()
        self.assertEqual(self.client.get('LiveTv/Channels')['Items'][0]['Id'],OLD)
        self.assertEqual(self.client.connection_stats_key,before)
        self.assertEqual(self.client.url,self.url);self.assertEqual(self.client.user_id,'user-a')

    def test_account_discovery_and_user_paths_are_not_channel_ids(self):
        client=Jellyfin(self.url,'fixture-token',server_type='jellyfin')
        client.provider_section='jellyfin.fixture'
        self.assertEqual(client.user_id,'user-a')
        address=client.request_url('Users/'+OLD+'/Items/'+OLD)
        self.assertIn('/Users/'+OLD+'/Items/'+NEW,address)
        with self.assertRaises(ValueError):client.request_url('https://another.invalid/Items/'+OLD)

    def test_no_alias_fast_paths_preserve_objects_and_repeated_query_values(self):
        aliases=Aliases();value={'Items':[{'Id':NEW,'ChannelId':NEW}]}
        self.assertIs(aliases.response(value),value);self.assertIs(aliases.request(value),value)
        address=aliases.url(self.url,'LiveTv/Programs?fields=Genres,Tags&ids=one&ids=two',dict(ChannelIds=[OLD,PROGRAM]))
        query=parse_qs(urlsplit(address).query)
        self.assertEqual(query['ChannelIds'],[OLD,PROGRAM]);self.assertEqual(query['fields'],['Genres,Tags'])
        self.assertEqual(query['ids'],['one','two'])

    def test_private_configuration_follows_runtime_data_root_and_isolates_other_roots(self):
        data=Path(self.temp.name)/'isolated';(data/'jellyfin').mkdir(parents=True)
        (data/'jellyfin/channel-identity-aliases.json').write_bytes(self.path.read_bytes())
        with patch('jellyfin_channel_aliases.CONFIG',None), \
             patch.dict(os.environ,{'OPENTE3_TRANSLATION_DATA':str(data)}):
            self.assertEqual(for_client(self.client).identity(NEW),OLD)
        with patch('jellyfin_channel_aliases.CONFIG',None), \
             patch.dict(os.environ,{'OPENTE3_TRANSLATION_DATA':str(data/'other')}):
            self.assertEqual(for_client(self.client).identity(NEW),NEW)


if __name__=='__main__':unittest.main(verbosity=2)
