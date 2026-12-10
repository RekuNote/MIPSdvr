"""Read-only original contracts, not evidence of rendered Find/Back behaviour."""
import os
from pathlib import Path
import struct
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from mips_elf import MipsElf


class NativeFindFirmware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source=os.environ.get('OPENTE3_TEST_TCDUI')
        if not source:raise unittest.SkipTest('Set OPENTE3_TEST_TCDUI to the original tcdui ELF.')
        cls.elf=MipsElf(Path(source).read_bytes())

    def word(self,address):return struct.unpack('>I',self.elf.at(address,4))[0]
    def gp(self,start):
        first,second,third=struct.unpack('>3I',self.elf.at(start,12))
        self.assertEqual(first>>16,0x3c1c);self.assertEqual(second>>16,0x279c)
        self.assertEqual(third,0x0399e021)
        low=second&65535
        return (start+((first&65535)<<16)+(low-65536 if low&32768 else low))&0xffffffff
    def got(self,start,instruction):
        word=self.word(instruction);self.assertEqual(word>>16,0x8f99)
        low=word&65535
        return self.word(self.gp(start)+(low-65536 if low&32768 else low))
    def pinned(self,pairs):
        for address,value in pairs:self.assertEqual(self.word(address),value,hex(address))

    def test_hook_is_exact_post_transition_after_original_native_plugin_build(self):
        self.pinned(((0x4219e38,0x1e1b9e8),(0x48ba000,0x1e1b9e8)))
        self.assertEqual(self.got(0x1e1b9e8,0x1e1ba24),0x2b349e8)
        # Original post-transition has a shared return, regardless of the
        # mode-specific menu branches; our creator lookup then fails closed
        # if the stock Find menu is absent.
        self.pinned(((0x1e1df50,0x03c01021),(0x1e1df80,0x03e00008)))
        source=(ROOT/'native/find_torrents.c').read_text()
        self.assertLess(source.index('ft_original_post(out,controller,direction);'),
                        source.index('int result=ft_insert(controller,label,&ft_native);'))

    def test_original_find_map_and_native_live_append_are_preserved(self):
        self.pinned(((0x48b71b8+0x3e4,0x1dca4e4),(0x1dca534,0x8cb300f0),
                     (0x1dca54c,0x8c52009c),(0x1dca5b0,0x8c5900b8)))
        self.assertEqual(self.got(0x1dca4e4,0x1dca578),0x1ddb978)
        self.assertEqual(self.got(0x1dca4e4,0x1dca58c),0x1ddba78)
        self.pinned(((0x49d0508+0xb8,0x2835ce4),(0x2835d04,0x8c590098),
                     (0x49d0360+0x98,0x2835050),(0x283526c,0x8c59028c)))

    def test_native_owner_retains_plugin_and_dedupe_reads_only_exact_owned_layout(self):
        # Creator owns an Array<IListPlugin>; append(false) creates the real
        # ComposedPlugin with original plugin+4 and its native parent+8.
        self.pinned(((0x2834874,0x8ca30008),(0x2835240,0x8e640008),
                     (0x2832c64,0xac440004),(0x2832c60,0xac430008)))
        self.assertEqual(self.got(0x2835050,0x2835208),0x2832bf4)
        self.assertEqual(self.word(self.gp(0x2832bf4)-0x6f74)+8,0x49d0080)
        self.assertEqual(self.word(self.gp(0x93e780)-0x6bec)+8,0x46d4778)
        self.pinned(((0x3127980,0xae220004),(0x3127984,0xae230008),
                     (0x940a64,0xae22004c),(0x6a49fc,0x8ca20004),
                     (0x6a4a08,0x8ca2000c)))

    def test_button_uses_original_text_highlighter_data_and_activated_listener(self):
        self.pinned(((0x48b9f50+0x30c,0x1e1426c),(0x48b9f50+0x35c,0x1e10b98),
                     (0x1e142d8,0x8fa20068),(0x1e14310,0x8fa2006c),
                     (0x1e142ec,0x8c5900b4),(0x1e14304,0x8c5900ac),
                     (0x1e14324,0x8c590098)))
        self.assertEqual(self.got(0x1dc8d50,0x1dc8e40),0x300005c)
        self.assertEqual(self.got(0x1e10b98,0x1e10bb8),0x295006c)
        self.assertEqual(self.got(0x1e06b38,0x1e06b54),0x33809b8)
        self.assertEqual(self.word(self.gp(0x1e06b38)-0x62c8),0x1e0e5e4)

    def test_correct_ui_element_listener_keeps_original_model_and_task_handoff(self):
        self.pinned(((0x1e0e5fc,0x8c5902e4),(0x48b9f50+0x2e4,0x1e227c0),
                     (0x1e22868,0x8c5900c0),(0x1e22e54,0x8c5901e8),
                     (0x48b9860+0x1e8,0x1e00e08),(0x1e00e28,0x8c590178),
                     (0x48b9378+0x178,0x1dfcba8),(0x1dfcfe4,0x8c590140),
                     (0x48b7000+0x140,0x1dbc844),(0x1dbc864,0x8c590300),
                     (0x48b3e38+0x300,0x1db0240),(0x1db034c,0x24060024)))
        self.assertEqual(self.word(self.gp(0x1e227c0)+0x6564),0x4d5ba00)
        self.assertEqual(self.word(self.gp(0x1e227c0)+0x6068),0x4d54cb4)
        self.assertEqual(self.got(0x249ec10,0x249eca4),0x249e684)
        self.pinned(((0x249e6dc,0xae020020),))


if __name__=='__main__':unittest.main()
