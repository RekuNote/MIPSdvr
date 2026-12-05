"""Execute PID maps/filter bindings on tiny authored synthetic TS, not media."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from disc_track_mapping import DiscTrackMap,video_options,input_options


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'Separate FFmpeg/ffprobe required')
class ActualFfmpegPidTests(unittest.TestCase):
    @classmethod
    def run_tool(cls,tool,args,body=None):
        result=subprocess.run([shutil.which(tool),'-v','error',*args],input=body,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode:raise AssertionError('Synthetic '+tool+' fixture failed with code '+str(result.returncode))
        if len(result.stdout)>2*1024*1024:raise AssertionError('Synthetic fixture exceeded output bound')
        return result.stdout

    @classmethod
    def setUpClass(cls):
        cls.ts=cls.run_tool('ffmpeg',['-nostdin','-f','lavfi','-i','color=red:s=16x16:r=5:d=1',
            '-f','lavfi','-i','color=blue:s=16x16:r=5:d=1','-f','lavfi','-i','anullsrc=r=48000:cl=stereo',
            '-t','1','-map','0:v:0','-map','2:a:0','-map','1:v:0','-c:v','mpeg2video','-g','1',
            '-c:a','aac','-b:a','32k','-streamid','0:4113','-streamid','1:4353','-streamid','2:4608',
            '-f','mpegts','pipe:1'])

    def test_actual_pid_maps_remux_selected_video_and_audio_to_native_output_pids(self):
        selected=DiscTrackMap(4113,4353,{6:4608})
        transport=self.run_tool('ffmpeg',['-nostdin',*input_options(),'-i','pipe:0',*selected.video_mapping(),
            *selected.audio_mapping(),'-c','copy','-f','mpegts','pipe:1'],self.ts)
        info=json.loads(self.run_tool('ffprobe',['-show_streams','-of','json','pipe:0'],transport))
        self.assertEqual([(row['codec_type'],row['id']) for row in info['streams']],[('video','0x100'),('audio','0x101')])
        self.assertEqual(info['streams'][1]['codec_name'],'aac')

    def test_actual_pid_filter_inputs_bind_even_when_source_stream_indexes_differ(self):
        # The synthetic second video stands in for a decoded bitmap subtitle.
        # This exercises actual filtergraph PID resolution and overlay binding;
        # it does not claim validation of a PGS decoder or an actual disc.
        tracks=SimpleNamespace(selected_stream=lambda:{'Index':6,'Codec':'pgssub'},text_stream=lambda row:False)
        options=video_options(tracks,DiscTrackMap(4113,4353,{6:4608}),0)
        graph=options[options.index('-filter_complex')+1]
        raw=self.run_tool('ffmpeg',['-nostdin',*input_options(),'-i','pipe:0','-filter_complex',graph,
            '-map','[v]','-frames:v','1','-an','-c:v','rawvideo','-pix_fmt','rgb24','-f','rawvideo','pipe:1'],self.ts)
        self.assertEqual(len(raw),16*16*3)
        self.assertGreater(sum(raw[2::3]),sum(raw[0::3])*4)

    def test_filtered_video_stays_first_and_selected_aac_remains_native_pid257(self):
        # Match LibraryStream's map ordering, including a -map reference before
        # the graph declaration. Both bindings are resolved by real FFmpeg.
        graph='[0:i:4113][0:i:4608]overlay=eof_action=pass[v]'
        output=self.run_tool('ffmpeg',['-nostdin',*input_options(),'-i','pipe:0','-map','[v]','-map','0:i:4353',
            '-filter_complex',graph,'-c:v','mpeg2video','-c:a','aac','-b:a','32k',
            '-t','1','-f','mpegts','pipe:1'],self.ts)
        info=json.loads(self.run_tool('ffprobe',['-show_streams','-of','json','pipe:0'],output))
        self.assertEqual([(r['codec_type'],r['id']) for r in info['streams']],[('video','0x100'),('audio','0x101')])


if __name__=='__main__':unittest.main(verbosity=2)
