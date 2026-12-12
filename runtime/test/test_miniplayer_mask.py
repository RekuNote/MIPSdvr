"""Original transparent video aperture ABI and isolated native Graphics fixture."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'tools'))
from mips_elf import MipsElf


class MiniplayerMask(unittest.TestCase):
    def test_original_video_aperture_and_graphics_slots(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))
        elf=MipsElf((firmware/'tvbin/haxeapps/tivo_tcdui/tcdui').read_bytes())
        words={0x491272c:0x21c0c00,0x4912874:0x21c0c00,
               0x4a9f28c:0x21c0c00,0x4b78b74:0x21c0c00,
               0x46c2110+168:0x71b0ac,0x46c2110+216:0x71ac7c,
               0x46c2110+160:0x71d1b0,0x46c2110+236:0x71ab44,
               0x46c2110+232:0x71abe0,0x46c2110+172:0x71afc0}
        for address,value in words.items():
            self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],value,hex(address))
        # The original boundary gets this same Sprite's Graphics, then
        # dispatches its rectangular transparent fill and its endFill.
        instructions=struct.unpack('>83I',elf.at(0x21c0c00,332))
        self.assertIn(0x8c590154,instructions)  # get_graphics, offset340
        self.assertIn(0x8c5900c4,instructions)  # drawRect, offset196
        self.assertIn(0x8c5900d8,instructions)  # endFill, offset216

    def test_native_corner_path_and_theme_scope(self):
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').exists():
            compiler='C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler,'A C compiler is required')
        env=dict(os.environ,PATH=str(Path(compiler).parent)+os.pathsep+os.environ.get('PATH',''))
        with tempfile.TemporaryDirectory(prefix='miniplayer-mask-') as folder:
            target=Path(folder)/('mask.exe' if os.name=='nt' else 'mask')
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror',
                str(PROJECT/'test/test_miniplayer_mask.c'),'-lm','-o',str(target)],
                env=env,check=True,capture_output=True,text=True)
            result=subprocess.run([str(target)],env=env,check=True,capture_output=True,text=True)
            self.assertIn('circular corner within 0.002px',result.stdout)


if __name__=='__main__':unittest.main()
