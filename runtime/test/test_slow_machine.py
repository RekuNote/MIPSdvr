"""Two-core machines: steady audio periods and a bounded startup guide import."""
import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import audio_output_policy as audio


class SteadyBuffer(unittest.TestCase):
    def test_two_cores_use_long_periods(self):
        with patch.object(audio.os,'cpu_count',return_value=2),patch.object(audio.subprocess,'run') as run:
            audio.steady_buffer()
        self.assertEqual(run.call_args[0][0][-2:],['clock.force-quantum','2048'])

    def test_faster_machines_are_unchanged(self):
        with patch.object(audio.os,'cpu_count',return_value=8),patch.object(audio.subprocess,'run') as run:
            audio.steady_buffer()
        run.assert_not_called()

    def test_missing_pipewire_tool_is_ignored(self):
        with patch.object(audio.os,'cpu_count',return_value=2),patch.object(audio.subprocess,'run',side_effect=FileNotFoundError):
            audio.steady_buffer()


class MiddleCrop(unittest.TestCase):
    def crop(self,size,low_end):
        import io
        import art_crop
        from PIL import Image
        picture=Image.new('RGB',size,(255,0,0));w,h=size;cw=min(w,h*4//3);ch=cw*3//4
        picture.paste((0,0,255),((w-cw)//2,(h-ch)//2,(w+cw)//2,(h+ch)//2))
        data=io.BytesIO();picture.save(data,'PNG')
        with patch.object(art_crop,'LOW_END',low_end),patch.object(art_crop,'text_boxes',return_value=[]) as reader:
            result=Image.open(io.BytesIO(art_crop.crop_4x3(data.getvalue(),'Title')))
        return result,reader

    def test_low_end_machines_take_the_middle_without_reading_text(self):
        for size in ((1280,720),(600,900)):
            result,reader=self.crop(size,True);reader.assert_not_called()
            self.assertEqual(result.size,(480,360))
            for point in ((12,12),(467,12),(12,347),(467,347),(240,180)):
                red,_,blue=result.getpixel(point);self.assertGreater(blue,200);self.assertLess(red,60)

    def test_other_machines_still_protect_titles(self):
        self.crop((1280,720),False)[1].assert_called_once()


class ForegroundRoles(unittest.TestCase):
    def test_only_the_programs_themselves_are_matched(self):
        from foreground_priority import role
        q=['/.opente3/qemu-mips','-L','/','-0']
        self.assertEqual(role(q+['/tvbin/myworld','-E','A=/b','/tvbin/myworld']),'myworld')
        self.assertEqual(role(q+['/tvbin/haxeapps/tivo_tcdui/tcdui','/tvbin/haxeapps/tivo_tcdui/tcdui']),'tcdui')
        self.assertEqual(role(['/usr/bin/python3','-u','/opt/x/tools/nexus_decoder.py','--output','a']),'nexus_decoder.py')
        self.assertEqual(role(q+['/tvbin/SiHost','/tvbin/SiHost','-name','SiHost_Atlas']),'SiHost')
        for other in (q+['/tvbin/tivosh','/tvbin/tivosh','/etc/guide.tcl'],['runuser','-u','tivo','--','/usr/bin/python3','/opt/x/tools/nexus_decoder.py'],
                      ['/usr/bin/python3','/opt/x/tools/native_epg_refresher.py'],['sh','-c','myworld'],['']):
            self.assertIsNone(role(other),other)

    def test_faster_machines_are_left_alone(self):
        import foreground_priority as f
        with patch.object(f.os,'cpu_count',return_value=8),patch.object(f,'apply') as apply:f.main()
        apply.assert_not_called()


class SlowVideo(unittest.TestCase):
    def kept(self,low,trick,fps):
        import slow_video
        with patch.object(slow_video,'LOW_END',low):return sum(not slow_video.half_rate(trick,1/fps,n) for n in range(100))

    def test_only_high_rate_video_on_low_end_machines_is_halved(self):
        self.assertEqual((self.kept(True,0,50),self.kept(True,0,59.94)),(50,50))
        self.assertEqual((self.kept(True,0,25),self.kept(True,0,30),self.kept(True,2,50),self.kept(False,0,50)),(100,)*4)

    def test_only_normal_live_playback_on_low_end_machines_is_held(self):
        import slow_video
        with patch.object(slow_video,'LOW_END',True):self.assertEqual([slow_video.reserve(*c) for c in (({'id':1},1,0),(None,1,0),({'id':1},0,0),({'id':1},1,2))],[1.0,0,0,0])
        with patch.object(slow_video,'LOW_END',False):self.assertEqual(slow_video.reserve({'id':1},1,0),0)

    def test_menu_service_has_the_menus_priority(self):
        from foreground_priority import role,LEVELS
        self.assertEqual(role(['/usr/bin/python3','/opt/x/tools/mind_bridge.py','--port','1']),'mind_bridge.py')
        self.assertGreaterEqual(LEVELS['mind_bridge.py'],LEVELS['tcdui']);self.assertEqual(LEVELS['tcdui'],LEVELS['nexus_decoder.py']);self.assertGreater(LEVELS['audio_player.py'],LEVELS['mind_bridge.py'])


if __name__=='__main__':unittest.main()
