"""Representative Plex HTTP/XML/JSON fixtures; no real media server is required."""
import copy
import json
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
from urllib.request import Request,urlopen

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from plex_client import PlexClient


TOKEN='fixture-plex-token'
MOVIE=dict(ratingKey='42',type='movie',title='Example Film',summary='A proper synopsis.',year=2008,duration=634000,
           contentRating='PG',audienceRating=8.1,thumb='/library/metadata/42/thumb/1',art='/library/metadata/42/art/1',
           addedAt=1700000000,viewOffset=123456,viewCount=2,lastViewedAt=1700000001,librarySectionID='1',
           Guid=[dict(id='tmdb://10378'),dict(id='imdb://tt1254207')],Genre=[dict(tag='Animation')],
           Media=[dict(id='1',container='mkv',duration=634000,bitrate=2500,videoResolution='1080',
                       Part=[dict(id='9',key='/library/parts/9/1/file.mkv',size=58000000,
                                  Stream=[dict(id='1',streamType=1,index=0,codec='h264',width=1920,height=1080),
                                          dict(id='2',streamType=2,index=1,codec='aac',languageCode='eng',channels=2,selected=1),
                                          dict(id='3',streamType=3,index=2,codec='srt',languageCode='eng',key='/library/streams/3',selected=1),
                                          dict(id='4',streamType=3,index=3,codec='pgs'),
                                          dict(id='5',streamType=3,index=4,codec='srt')])])])
EPISODE='<Video ratingKey="45" type="episode" title="Pilot" grandparentTitle="Example Show" grandparentRatingKey="44" parentRatingKey="46" parentIndex="1" index="2" duration="1800000" librarySectionID="2"><Guid id="tvdb://1234"/></Video>'


class PlexTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),Handler);cls.worker=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.worker.start()
        cls.url='http://127.0.0.1:'+str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):cls.server.shutdown();cls.server.server_close();cls.worker.join()

    def setUp(self):
        self.server.calls=[];self.server.movies={42:copy.deepcopy(MOVIE)};self.server.multipage=False;self.client=PlexClient(self.url,TOKEN)

    def test_constructor_is_lazy_and_verification_uses_real_plex_auth(self):
        self.assertEqual(self.server.calls,[]);self.assertEqual(self.client.verify(),self.client.user_id)
        path,query,headers=self.server.calls[0];self.assertEqual(path,'/library/sections');self.assertEqual(headers['X-Plex-Token'],TOKEN)
        self.assertNotIn('X-Plex-Token',query);self.assertEqual(len(self.client.user_id),32)
        policy=self.client.get('Users/'+self.client.user_id)['Policy'];self.assertFalse(policy['EnableLiveTvAccess']);self.assertTrue(policy['EnableContentDownloading'])

    def test_uuid_identities_are_reversible_and_account_server_kind_scoped(self):
        identity=self.client.encode_id('18446744073709551615');self.assertEqual(self.client.decode_id(identity),'18446744073709551615')
        other=PlexClient(self.url,'other-fixture-token');other_server=PlexClient(self.url+'/other',TOKEN)
        same_number=self.client.encode_id(123)
        self.assertNotEqual(same_number,other.encode_id(123));self.assertNotEqual(same_number,other_server.encode_id(123))
        for client in (other,other_server):
            with self.assertRaises(ValueError):client.decode_id(identity)
        with self.assertRaises(ValueError):self.client.decode_id(self.client.encode_id(1,'library'),'item')
        for value in ('0','-1','bad','18446744073709551616'):
            with self.assertRaises(ValueError):self.client.encode_id(value)

    def test_xml_library_sections_and_own_views_are_normalized(self):
        libraries=self.client.get('Users/'+self.client.user_id+'/Views')['Items'];self.assertEqual([row['CollectionType'] for row in libraries],['movies','tvshows'])
        self.assertEqual(self.client.decode_id(libraries[0]['Id'],'library'),'1')
        self.assertEqual(self.client.get('Items',recursive='false')['Items'],libraries)
        with self.assertRaises(ValueError):self.client.get('Users/other/Views')
        before=len(self.server.calls);self.assertEqual(self.client.get('LiveTv/Channels')['Items'],[]);self.assertEqual(len(self.server.calls),before)

    def test_metadata_provider_ids_resume_runtime_and_supported_tracks(self):
        identity=self.client.encode_id(42);item=self.client.get('Users/'+self.client.user_id+'/Items/'+identity)
        self.assertEqual((item['Name'],item['RunTimeTicks'],item['ProviderIds']['Tmdb']),('Example Film',6340000000,'10378'))
        self.assertEqual(item['UserData']['PlaybackPositionTicks'],1234560000);self.assertTrue(item['UserData']['Played'])
        self.assertIn('Primary',item['ImageTags']);source=item['MediaSources'][0]
        self.assertEqual(source['Size'],58000000);self.assertEqual(source['DefaultAudioStreamIndex'],1)
        self.assertEqual([row['Index'] for row in source['MediaStreams'] if row['Type']=='Subtitle'],[2])
        self.assertEqual(source['DefaultSubtitleStreamIndex'],2);self.assertFalse(source['SupportsTranscoding'])

    def test_server_search_paging_sort_and_library_parent_use_native_paths(self):
        self.client.get('Items',userId=self.client.user_id,searchTerm='Example & Film',includeItemTypes='Movie',sortBy='CommunityRating',sortOrder='Descending',startIndex=0,limit=10)
        path,query,headers=self.server.calls[-1];self.assertEqual(path,'/library/all');self.assertEqual(query['title'],['Example & Film']);self.assertEqual(query['sort'],['rating:desc']);self.assertEqual(query['type'],['1'])
        self.assertEqual(headers['X-Plex-Container-Start'],'0');self.assertEqual(headers['X-Plex-Container-Size'],'10')
        self.client.get('Items',parentId=self.client.encode_id(1,'library'),includeItemTypes='Movie',limit=5)
        self.assertEqual(self.server.calls[-1][0],'/library/sections/1/all')
        with self.assertRaises(ValueError):self.client.get('Items',userId='another-user')

    def test_show_season_episode_xml_and_relationships(self):
        page=self.client.get('Shows/'+self.client.encode_id(44)+'/Episodes',startIndex=0,limit=5)
        self.assertEqual(self.server.calls[-1][0],'/library/metadata/44/allLeaves');item=page['Items'][0]
        self.assertEqual((item['Type'],item['ParentIndexNumber'],item['IndexNumber']),('Episode',1,2))
        self.assertEqual(self.client.decode_id(item['SeriesId']),'44');self.assertEqual(self.client.decode_id(item['SeasonId']),'46')
        seasons=self.client.get('Shows/'+self.client.encode_id(44)+'/Seasons')['Items'];self.assertEqual(seasons[0]['Type'],'Season');self.assertEqual(self.client.decode_id(seasons[0]['SeriesId']),'44')
        self.client.get('Shows/'+self.client.encode_id(44)+'/Episodes',seasonId=self.client.encode_id(46))
        self.assertEqual(self.server.calls[-1][0],'/library/metadata/46/allLeaves')

    def test_paged_library_reads_do_not_repeat_the_first_page(self):
        self.server.multipage=True;first=self.client.get('Items',includeItemTypes='Movie',startIndex=0,limit=1)
        second=self.client.get('Items',includeItemTypes='Movie',startIndex=1,limit=1)
        self.assertEqual(first['TotalRecordCount'],2);self.assertNotEqual(first['Items'][0]['Id'],second['Items'][0]['Id'])

    def test_owned_part_and_art_urls_stream_real_bytes_with_ranges(self):
        identity=self.client.encode_id(42);source=self.client.get('Items/'+identity+'/PlaybackInfo')['MediaSources'][0]
        media=self.client.request_url('Videos/'+identity+'/stream?mediaSourceId='+source['Id']+'&static=true')
        self.assertEqual(urlsplit(media).path,'/library/parts/9/1/file.mkv');self.assertEqual(parse_qs(urlsplit(media).query)['X-Plex-Token'],[TOKEN])
        with urlopen(Request(media,headers={'Range':'bytes=2-5'})) as response:self.assertEqual(response.status,206);self.assertEqual(response.read(),b'2345')
        download=self.client.request_url('Items/'+identity+'/Download',mediaSourceId=source['Id']);self.assertEqual(urlsplit(download).path,'/library/parts/9/1/file.mkv')
        art=self.client.request_url('Items/'+identity+'/Images/Primary?maxWidth=640')
        self.assertEqual(urlsplit(art).path,'/photo/:/transcode');self.assertEqual(parse_qs(urlsplit(art).query)['width'],['640'])
        self.assertEqual(parse_qs(urlsplit(art).query)['url'],['/library/metadata/42/thumb/1'])
        with urlopen(art) as response:self.assertEqual(response.read(),b'fixture-image')
        self.assertFalse(any(path.startswith(('/Items/','/Videos/')) for path,_,_ in self.server.calls))

    def test_versions_cannot_cross_item_and_external_paths_cannot_receive_token(self):
        second=copy.deepcopy(MOVIE);second.update(ratingKey='43');second['Media'][0]['Part'][0].update(id='10',key='/library/parts/10/1/file.mkv');self.server.movies[43]=second
        foreign=self.client.get('Items/'+self.client.encode_id(43)+'/PlaybackInfo')['MediaSources'][0]['Id']
        with self.assertRaises(ValueError):self.client.request_url('Videos/'+self.client.encode_id(42)+'/stream',mediaSourceId=foreign)
        for path in ('https://example.invalid/video','//example.invalid/video','Videos/'+self.client.encode_id(42)+'/master.m3u8'):
            with self.assertRaises(ValueError):self.client.request_url(path)
        self.server.movies[42]['Media'][0]['Part'][0]['key']='http://example.invalid/file.mkv'
        with self.assertRaises(ValueError):self.client.get('Items/'+self.client.encode_id(42)+'/PlaybackInfo')

    def test_multipart_is_not_presented_as_one_playable_partial_movie(self):
        self.server.movies[42]['Media'][0]['Part'].append(dict(id='10',key='/library/parts/10/1/part2.mkv'))
        identity=self.client.encode_id(42);self.assertEqual(self.client.get('Items/'+identity+'/PlaybackInfo')['MediaSources'],[])
        with self.assertRaises(ValueError):self.client.request_url('Videos/'+identity+'/stream')

    def test_external_text_subtitles_are_owned_bounded_and_converted_without_url_arguments(self):
        identity=self.client.encode_id(42);source=self.client.get('Items/'+identity+'/PlaybackInfo')['MediaSources'][0]['Id']
        output=b'[Script Info]\n[Events]\n'
        with patch('plex_client.shutil.which',return_value='/fixture/ffmpeg'),patch('plex_client.subprocess.run',return_value=subprocess.CompletedProcess([],0,output)) as run:
            self.assertEqual(self.client.subtitle_ass(identity,source,2),output)
            self.assertIn(b'Example subtitle',run.call_args.kwargs['input']);self.assertNotIn(TOKEN,str(run.call_args))
        with self.assertRaises(ValueError):self.client.subtitle_ass(identity,source,3)

    def test_progress_reports_the_native_plex_timeline_for_owned_item(self):
        self.client.post('Sessions/Playing/Progress',dict(ItemId=self.client.encode_id(42),PositionTicks=120000000,IsPaused=True))
        path,query,_=self.server.calls[-1];self.assertEqual(path,'/:/timeline');self.assertEqual(query['time'],['12000']);self.assertEqual(query['state'],['paused']);self.assertEqual(query['ratingKey'],['42'])

    def test_http_failures_redirects_and_bad_xml_do_not_echo_secrets(self):
        for key in (401,88,89):
            with self.assertRaises(ValueError) as caught:self.client.get('Items/'+self.client.encode_id(key))
            self.assertNotIn(TOKEN,str(caught.exception));self.assertNotIn('example.invalid',str(caught.exception))
        self.assertFalse(any(path=='/never-follow' for path,_,_ in self.server.calls))


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass

    def do_GET(self):
        parsed=urlsplit(self.path);query=parse_qs(parsed.query);headers={key:value for key,value in self.headers.items()};self.server.calls.append((parsed.path,query,headers))
        if self.headers.get('X-Plex-Token')!=TOKEN and query.get('X-Plex-Token')!=[TOKEN]:self.send_error(401);return
        if parsed.path=='/library/sections':return self.reply('<MediaContainer size="2" allowSync="1"><Directory key="1" type="movie" title="Movies"/><Directory key="2" type="show" title="TV"/></MediaContainer>',xml=True)
        if parsed.path in ('/library/all','/library/sections/1/all'):
            if self.server.multipage:
                start=int(self.headers.get('X-Plex-Container-Start','0'));size=int(self.headers.get('X-Plex-Container-Size','100'))
                second=copy.deepcopy(self.server.movies[42]);second['ratingKey']='43'
                return self.reply(dict(MediaContainer=dict(size=min(size,2-start),totalSize=2,offset=start,Metadata=[self.server.movies[42],second][start:start+size])))
            return self.reply(dict(MediaContainer=dict(size=1,totalSize=1,offset=0,Metadata=[self.server.movies[42]])))
        if parsed.path=='/library/metadata/44/allLeaves':return self.reply('<MediaContainer size="1" totalSize="1" offset="0">'+EPISODE+'</MediaContainer>',xml=True)
        if parsed.path=='/library/metadata/46/allLeaves':return self.reply('<MediaContainer size="1" totalSize="1" offset="0">'+EPISODE+'</MediaContainer>',xml=True)
        if parsed.path=='/library/metadata/44/children':return self.reply('<MediaContainer size="1"><Directory ratingKey="46" type="season" title="Season 1" parentRatingKey="44" index="1"/></MediaContainer>',xml=True)
        if parsed.path.startswith('/library/metadata/') and parsed.path.count('/')==3:
            key=int(parsed.path.split('/')[-1])
            if key==88:
                self.send_response(302);self.send_header('Location','http://example.invalid/never-follow?secret='+TOKEN);self.end_headers();return
            if key==89:return self.reply('<!DOCTYPE foo [<!ENTITY secret "'+TOKEN+'">]><MediaContainer/>',xml=True)
            if key in self.server.movies:return self.reply(dict(MediaContainer=dict(size=1,Metadata=[self.server.movies[key]])))
            self.send_response(401);self.end_headers();self.wfile.write(TOKEN.encode());return
        if parsed.path=='/:/timeline':return self.reply('<MediaContainer/>',xml=True)
        if parsed.path=='/library/streams/3':return self.reply(b'1\n00:00:00,000 --> 00:00:01,000\nExample subtitle\n')
        if parsed.path=='/library/metadata/42/thumb/1':return self.reply(b'fixture-image')
        if parsed.path=='/photo/:/transcode' and query.get('url')==['/library/metadata/42/thumb/1']:return self.reply(b'fixture-image')
        if parsed.path=='/library/parts/9/1/file.mkv':
            self.send_response(206);self.send_header('Content-Range','bytes 2-5/10');self.send_header('Content-Length','4');self.end_headers();self.wfile.write(b'2345');return
        self.send_error(404)

    def reply(self,value,xml=False):
        data=value if isinstance(value,bytes) else value.encode() if isinstance(value,str) else json.dumps(value).encode()
        self.send_response(200);self.send_header('Content-Type','application/xml' if xml else 'application/json');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)


if __name__=='__main__':unittest.main()
