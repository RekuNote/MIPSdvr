"""Expired registered IPTV renewal precedes opening; lease ownership is exact."""
import base64,io,json,sys,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import jellyfin_media as media

CHANNEL='1'*24
def signed(expiry,channel=CHANNEL):
    token=base64.urlsafe_b64encode(json.dumps({'exp':expiry}).encode()).decode().rstrip('=')
    return 'https://ipv4.pluto.tv/v1/stitch/channel/'+channel+'/master.m3u8?jwt=x.'+token+'.x'

class Renewal(unittest.TestCase):
    def setUp(self):
        self.client=SimpleNamespace(url='https://synthetic.invalid',user_id='synthetic-user',post=Mock())
        self.info={'PlaySessionId':'synthetic-session','MediaSources':[{
            'Path':signed(1),'OpenToken':'synthetic-open','RequiresOpening':True,
            'LiveStreamId':'not-owned-by-this-consumer','RequiredHttpHeaders':{'X-Test':'yes'}}]}
    def close_source(self,source):
        stream=media.LiveStream.__new__(media.LiveStream)
        stream.client=self.client;stream.source=source;stream.process=None;stream.manifest_server=None
        stream.close();stream.close()
    def test_renewal_succeeds_before_a_server_open_that_would_fail(self):
        fresh=signed(int(time.time())+3600)
        self.client.post.side_effect=AssertionError('Expired server source must not be opened')
        with patch('signed_live_source.refresh_source',return_value=fresh) as renew:
            source=media.live_media_source(self.client,'2'*32,self.info)
        self.assertEqual(source['Path'],fresh)
        renew.assert_called_once_with(self.info['MediaSources'][0]['Path'],self.client.url)
        self.assertNotIn('LiveStreamId',source);self.assertNotIn('OpenToken',source)
        self.assertEqual(source['RequiredHttpHeaders'],{'X-Test':'yes'})
        self.close_source(source);self.client.post.assert_not_called()
        self.assertIn('LiveStreamId',self.info['MediaSources'][0])
    def normal(self,candidate):
        self.client.post.return_value={'MediaSource':{'Path':'https://synthetic.invalid/live.ts','LiveStreamId':'owned'}}
        with patch('signed_live_source.refresh_source',side_effect=lambda path,server:candidate if path==self.info['MediaSources'][0]['Path'] else path):
            source=media.live_media_source(self.client,'2'*32,self.info)
        self.assertEqual(self.client.post.call_args.args[0],'LiveStreams/Open')
        self.close_source(source)
        self.assertEqual([call.args[0] for call in self.client.post.call_args_list],['LiveStreams/Open','LiveStreams/Close'])
        self.assertEqual(self.client.post.call_args.kwargs,{'liveStreamId':'owned'})
    def test_unregistered_or_failed_renewal_retains_server_open(self):
        self.normal(self.info['MediaSources'][0]['Path'])
    def test_different_channel_candidate_cannot_bypass_open(self):
        self.normal(signed(int(time.time())+3600,channel='3'*24))
    def test_still_expired_candidate_cannot_bypass_open(self):
        self.normal(signed(2))
    def test_non_signed_source_retains_open_and_owned_cleanup(self):
        self.info['MediaSources'][0]['Path']='https://synthetic.invalid/device-resource.ts'
        self.normal(self.info['MediaSources'][0]['Path'])
    def test_unexpired_signed_source_retains_server_resource_contract(self):
        self.info['MediaSources'][0]['Path']=signed(int(time.time())+3600)
        self.normal(self.info['MediaSources'][0]['Path'])
    def test_post_open_resolver_failure_closes_only_the_new_owned_lease(self):
        self.info['MediaSources'][0]['Path']='https://synthetic.invalid/device.ts'
        self.client.post.return_value={'MediaSource':{'Path':'https://synthetic.invalid/live.ts','LiveStreamId':'owned'}}
        with patch('signed_live_source.refresh_source',side_effect=ValueError('Synthetic resolver failure')):
            with self.assertRaises(ValueError):media.live_media_source(self.client,'2'*32,self.info)
        self.assertEqual([call.args[0] for call in self.client.post.call_args_list],['LiveStreams/Open','LiveStreams/Close'])
        self.assertEqual(self.client.post.call_args.kwargs,{'liveStreamId':'owned'})
    def test_actual_live_stream_constructor_feeds_renewed_url_without_open_or_close(self):
        fresh=signed(int(time.time())+3600)
        self.client.get=Mock(return_value=self.info)
        self.client.post.side_effect=AssertionError('No owned server lease')
        process=SimpleNamespace(stdout=io.BytesIO(),stderr=io.BytesIO(),poll=lambda:0,wait=lambda:0)
        with (patch('signed_live_source.refresh_source',return_value=fresh),
              patch('hls_manifest.selected_manifest',return_value=None),
              patch('media_process.owned_command',side_effect=lambda command:command),
              patch.object(media.subprocess,'Popen',return_value=process) as create,
              patch.object(media.threading,'Thread')):
            stream=media.LiveStream(self.client,'2'*32,'synthetic-ffmpeg',best=True,realtime=True)
            command=create.call_args.args[0]
            self.assertEqual(command[command.index('-i')+1],fresh)
            self.assertIn('-re',command)
            stream.close()
        self.client.post.assert_not_called()

if __name__=='__main__':unittest.main()
