import json,sys,threading,time,unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import live_formats as live

class Formats(unittest.TestCase):
    def setUp(self):
        live._cache.clear();live._pending.clear()
        self.client=SimpleNamespace(url='http://example.invalid',user_id='account')
    def test_compatible_video_is_copied_and_hevc_converted_without_rate_change(self):
        for codec in ('h264','mpeg2video'):
            self.assertEqual(live.options({'MediaStreams':[dict(Type='Video',Codec=codec)]}),[])
        options=live.options({'MediaStreams':[dict(Type='Video',Codec='hevc')]})
        self.assertIn('libx264',options);self.assertIn('ultrafast',options)
        self.assertNotIn('-r',options);self.assertNotIn('-s',options)
    def test_unsupported_sound_and_high_depth_convert(self):
        result=live.options({'MediaStreams':[dict(Type='Video',Codec='h264',BitDepth='10'),dict(Type='Audio',Codec='eac3')]})
        self.assertIn('libx264',result);self.assertIn('aac',result)
    def test_known_formats_need_no_network_probe(self):
        source={'MediaStreams':[dict(Type='Video',Codec='h264')]}
        with patch.object(live.subprocess,'run') as probe:
            self.assertIs(live.formats(source,'http://example.invalid/live',{},self.client,'id','ffmpeg'),source)
        probe.assert_not_called()
    def test_simultaneous_tuners_share_one_account_scoped_bounded_probe(self):
        def probe(*args,**kwargs):
            self.assertEqual(kwargs['timeout'],7);time.sleep(.03)
            return SimpleNamespace(returncode=0,stdout=json.dumps({'streams':[dict(codec_type='video',codec_name='hevc')]}).encode())
        def read(_):return live.formats({},'http://example.invalid/live',{},self.client,'id','ffmpeg')
        with patch.object(live.subprocess,'run',side_effect=probe) as call:
            with ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(read,range(4)))
            self.assertEqual(call.call_count,1)
            self.assertTrue(all(live.options(row) for row in rows))
            live.formats({},'http://example.invalid/live',{},SimpleNamespace(url=self.client.url,user_id='another'),'id','ffmpeg')
            self.assertEqual(call.call_count,2)
    def test_failed_probe_keeps_unknown_source_and_releases_waiters(self):
        with patch.object(live.subprocess,'run',side_effect=OSError):
            self.assertEqual(live.formats({},'http://example.invalid/live',{},self.client,'id','ffmpeg')['MediaStreams'],[])
        self.assertEqual(live._pending,{})

if __name__=='__main__':unittest.main()
