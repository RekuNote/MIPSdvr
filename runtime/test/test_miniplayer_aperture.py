"""Original Graphics ABI and actual video-plane expansion into Wine's rim."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from PIL import Image

PROJECT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(PROJECT/'tools'))
from mips_elf import MipsElf
from video_plane import presentation_rect,transparent_bounds

class MiniplayerAperture(unittest.TestCase):
    def test_original_square_graphics_methods_and_only_original_render_slots(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))
        elf=MipsElf((firmware/'tvbin/haxeapps/tivo_tcdui/tcdui').read_bytes())
        for address,value in {0x491272c:0x21c0c00,0x4912874:0x21c0c00,0x4a9f28c:0x21c0c00,0x4b78b74:0x21c0c00,
            0x46c2110+168:0x71b0ac,0x46c2110+160:0x71d1b0,0x46c2110+196:0x71acd0,0x46c2110+216:0x71ac7c}.items():
            self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],value,hex(address))
        instructions=struct.unpack('>83I',elf.at(0x21c0c00,332))
        self.assertIn(0x8c590154,instructions);self.assertIn(0x8c5900c4,instructions)
        script=(PROJECT/'tools/build_linux_user_adapter.sh').read_text()
        self.assertNotIn('native/miniplayer_mask.c',script);self.assertEqual(script.count('native/miniplayer_aperture.c'),1)

    def test_enlarged_native_aperture_scales_real_video_to_the_filled_rim(self):
        video={'rect':(0,0,1280,720)}
        for bounds,expected in (((909,1,1277,208),(909,1,368,207)),
                                ((908,0,1279,209),(908,0,371,209)),
                                ((910,0,1280,209),(910,0,370,209))):
            osd=Image.new('RGBA',(1280,720),(54,25,37,255));osd.paste((0,0,0,0),bounds)
            r,g,b,a=osd.split();argb=Image.merge('RGBA',(a,r,g,b)).tobytes()
            actual=transparent_bounds(argb,osd.size,1280*4)
            self.assertEqual(actual,bounds);self.assertEqual(presentation_rect(video,actual,osd.size),expected)
        self.assertEqual(presentation_rect(video,(0,0,1280,720),(1280,720)),(0,0,1280,720))

    def test_actual_native_graphics_fixture(self):
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and os.name=='nt':compiler='C:/msys64/ucrt64/bin/gcc.exe'
        self.assertTrue(compiler);env=dict(os.environ,PATH=str(Path(compiler).parent)+os.pathsep+os.environ.get('PATH',''))
        with tempfile.TemporaryDirectory(prefix='mini-aperture-') as folder:
            target=Path(folder)/('aperture.exe' if os.name=='nt' else 'aperture')
            flags=['-std=c11','-O1','-g','-Wall','-Wextra','-Werror']
            if os.name!='nt':flags+=['-fsanitize=address,undefined','-fno-omit-frame-pointer']
            subprocess.run([compiler,*flags,str(PROJECT/'test/test-miniplayer-aperture.c'),'-o',str(target)],env=env,check=True,capture_output=True,text=True)
            result=subprocess.run([str(target)],env=env,check=True,capture_output=True,text=True)
            self.assertIn('Blue/fullscreen unchanged',result.stdout)

if __name__=='__main__':unittest.main()
