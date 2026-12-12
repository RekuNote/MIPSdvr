"""Pin the original replay-bar ABI and execute its scoped dispatch adapter."""
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'tools'))
from mips_elf import MipsElf


class FullscreenTrickBar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))
        cls.elf=MipsElf((cls.firmware/'tvbin/tivoapp').read_bytes())

    def word(self,address):return struct.unpack('>I',self.elf.at(address,4))[0]

    def test_constructor_symbol_pins_match_original_dynamic_symbols(self):
        tags={}
        for kind,offset,_,_,size,_,_,_ in self.elf.headers:
            if kind==2:
                for tag,value in struct.iter_unpack('>II',self.elf.from_file(offset,size-size%8)):
                    if not tag:break
                    tags[tag]=value
        strings=self.elf.at(tags[5],tags[10]);symbols={}
        for index in range(tags[0x70000011]):
            name,value,_,_,_,_=struct.unpack('>IIIBBH',self.elf.at(tags[6]+index*tags[11],16))
            if name:symbols[strings[name:strings.index(0,name)].decode()]=value
        source=(PROJECT/'native/fullscreen_trick_bar.c').read_text()
        pins=re.findall(r'\{"(_Z[^"]+)",(0x[0-9a-f]+),',source)
        self.assertEqual(len(pins),10)
        for name,address in pins:self.assertEqual(symbols.get(name),int(address,16),name)

    def test_original_transport_key_names_are_exact(self):
        # IrDevice::EventToString21ddf38 indexes this table with key+1.
        self.assertEqual(self.word(0x21ddf48),0x24420001)
        self.assertEqual(self.word(0x21ddf5c),0x24429434)
        names={28:'PLAY',29:'PAUSE',30:'SLOW',31:'FORWARD',32:'REVERSE',35:'REPLAY',36:'ADVANCE'}
        for key,name in names.items():
            address=self.word(0x2d39434+4*(key+1))
            self.assertEqual(self.elf.at(address,24).split(b'\0')[0].decode(),name)

    def test_original_widget_visibility_and_fadeout_path(self):
        # SetActive reads/writes byte210, not the adjacent ordering flag211.
        for address,word in {0x157bdb8:0x90820210,0x157bde0:0xa2110210,
                             0x1590e20:0x24050001,0x1590e24:0x8c5900a0,
                             0x1590e30:0x92300210,0x1590e50:0x8f99b0c0,
                             0x1590e64:0x2407ffff}.items():
            self.assertEqual(self.word(address),word)
        self.assertEqual(self.word(49324392-0x4f40),0x158d314)
        # SD, HD and playlist variants all retain original ForceDisplay.
        for table in (0x2da7bd8,0x2da7ea8,0x2dab390,0x2dab500):
            self.assertEqual(self.word(table+8+0xb0),0x1590cf0)

    def test_original_current_screen_reference_and_dispatch_calls(self):
        # GetCurrentScreen passes the caller's output to the native host
        # virtual GetScreen and returns NULL if that host is unavailable.
        for address,word in {0x2496bf8:0x02402021,0x2496c00:0x8c59000c,
                             0x2496c08:0x02002821,0x2496c58:0xae400000}.items():
            self.assertEqual(self.word(address),word)
        # Live, recording and VOD each call this same base dispatcher.
        for slot in (0x2d6a954,0x2d844c4,0x2da5d04,0x2da6074,
                     0x2e22b68,0x2f06c60,0x2f26854):
            self.assertEqual(self.word(slot),0x1530668)
        self.assertEqual(self.word(49324392-0x3508),0x1530668)
        self.assertEqual(self.word(48402416-0x6488),0x1530668)

    def test_original_play_dismisses_only_unchanged_normal_playback(self):
        # Native replay handling hides only an already visible widget when
        # both old and resulting speeds are normal (100). Paused->Play is
        # a speed transition and therefore retains the native visible bar.
        for address,word in {0x159448c:0x12a0ffc6,
                             0x1594494:0x24020064,0x1594498:0x16e2ffc3,
                             0x15944a0:0x1697ffc1,0x15944b0:0x8c5900a0,
                             0x15944b8:0x00002821}.items():
            self.assertEqual(self.word(address),word)

    def test_retained_playback_screen_is_not_the_active_hd_menu_root(self):
        # GetScreen may retain host+20 after exit. The active key root instead
        # becomes screen on EnterScreen and NULL on ExitScreen.
        for address,word in {0x235ad14:0x8ca20020,
                             0x235b384:0x8e250020,0x235b388:0x8f994204,
                             0x235b390:0x8e240018,
                             0x235b284:0x8f994204,0x235b288:0x8c840018,
                             0x235b290:0x00002821,
                             0x249d104:0x8c920020,0x249d164:0xae330020}.items():
            self.assertEqual(self.word(address),word)
        self.assertEqual(self.word(49064116+0x4204),0x249d0dc)

    def test_actual_c_adapter_preserves_controls_and_scope(self):
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and os.name=='nt':
            candidate=Path('C:/msys64/ucrt64/bin/gcc.exe')
            if candidate.is_file():compiler=str(candidate)
        self.assertTrue(compiler,'a C compiler is required')
        with tempfile.TemporaryDirectory(prefix='fullscreen-trick-bar-') as folder:
            output=Path(folder)/('controls.exe' if os.name=='nt' else 'controls')
            args=[compiler,'-std=c11','-O1','-g','-Wall','-Wextra','-Werror']
            if os.name!='nt':args+=['-fsanitize=address,undefined','-fno-omit-frame-pointer']
            env=dict(os.environ,ASAN_OPTIONS='detect_leaks=1')
            if os.name=='nt':env['PATH']=str(Path(compiler).parent)+os.pathsep+env.get('PATH','')
            subprocess.run(args+[str(PROJECT/'test/test-fullscreen-trick-bar.c'),'-o',str(output)],check=True,capture_output=True,text=True,env=env)
            result=subprocess.run([str(output)],check=True,capture_output=True,text=True,env=env)
            self.assertIn('fullscreen original replay-bar controls: PASS',result.stdout)


if __name__=='__main__':unittest.main()
