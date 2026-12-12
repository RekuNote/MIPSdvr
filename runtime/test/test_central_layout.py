"""Original Central ABI and native factory/lifecycle fixture; no mounts or device calls."""
import os
from pathlib import Path
import shutil
import re
import struct
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'tools'))
from mips_elf import MipsElf


class CentralLayout(unittest.TestCase):
    def test_original_guide_and_home_title_boundaries(self):
        firmware = Path(os.environ.get('OPENTE3_TEST_FIRMWARE', PROJECT / 'research/extracted/root'))
        path = firmware / 'tvbin/haxeapps/tivo_tcdui/tcdui'
        self.assertTrue(path.is_file(), 'Set OPENTE3_TEST_FIRMWARE to the extracted original firmware')
        elf = MipsElf(path.read_bytes())
        source=(PROJECT/'native/central_layout.c').read_text()
        aliases=source.split('static const uintptr_t layout_bounds_got_slots[]={',1)[1].split('};',1)[0]
        pinned=[int(value,16) for value in re.findall(r'0x([0-9a-f]+)u',aliases)]
        original=[address for address in range(0x4a7f640,0x4ced0dc,4)
                  if struct.unpack('>I',elf.at(address,4))[0]==0x3251354]
        self.assertEqual(pinned,original)
        self.assertEqual(len(pinned),35)
        # Independently read the original words; the production declaration
        # cannot make a wrong neighbouring method pass this check.
        words = {
            0x48b9f50 + 864: 0x1e12c98, 0x48b9f50 + 868: 0x1e12cb8,
            0x48b9f50 + 880: 0x1e181a8, 0x48b9f50 + 812: 0x1e11494,
            0x48b9f50 + 520: 0x1e183fc,
            0x48b71b8 + 768: 0x2ad61b4, 0x48b71b8 + 156: 0x1dd0a3c,
            0x48b71b8 + 172: 0x32480c0, 0x48b71b8 + 180: 0x324edbc,
            0x49f6a98 + 172: 0x32480c0, 0x49f6a98 + 180: 0x324edbc,
            # The tracked title text's own class, not every Component table.
            0x49e8918 + 180: 0x324edbc, 0x49e8918 + 220: 0x324eb60,
            0x49e8918 + 184: 0x324ed74, 0x49e9020 + 344: 0x29067ac,
            0x49e8918 + 276: 0x3251354, 0x4a76750 + 152: 0x3279474,
            0x49e9020 + 192: 0x290630c, 0x49e9020 + 336: 0x2906754,
            # The host adapter's controller lifecycle slots remain separate.
            0x48b9f50 + 184: 0x2b3d4a8, 0x48b9f50 + 172: 0x2b3e32c,
        }
        for address, expected in words.items():
            self.assertEqual(struct.unpack('>I', elf.at(address, 4))[0], expected, hex(address))
        # Original PanelScreenView::preTransition dispatches appendTitleWidget
        # virtually, passing its stored mPanelTitle rather than a Home literal.
        caller = {
            0x2ad8588: 0x8c790300,  # lw t9, 768(v1): the view's virtual slot
            0x2ad8590: 0x8ea300a0,  # lw v1, 160(s5): mPanelTitle data
            0x2ad8594: 0x8ea2009c,  # lw v0, 156(s5): mPanelTitle length
            0x2ad859c: 0x02a02821,  # move a1, s5: concrete view
            0x2ad85b4: 0x0320f809,  # jalr t9
            0x1e18454: 0x8c59009c,  # selected GuideItem getter +156
            0x1e18464: 0x00403021,  # original goGuide receives that exact genre
            # Native IText setters unwrap the child and dispatch its concrete
            # virtual setters. setPosition writes x directly, bypassing set_x.
            0x2906314: 0x8c5900b4,  # lw t9, 180(v0)
            0x2906774: 0x8c5900dc,  # lw t9, 220(v0)
            # Actual HBox pass uses the separate output/self/double layout
            # setter; it bypasses ALL three earlier placement boundaries.
            0x2819c48: 0x8c590158,  # HBox child interface+344
            0x2819c50: 0x02202821,  # a1=self, a0=output
            0x2819c54: 0x44070000,  # double low in a3
            0x2819c5c: 0x44060800,  # double high in a2
            0x29067bc: 0x8ca50004,  # IText unwraps self
            0x29067c4: 0x8c5900b8,  # concrete+184
            0x324ed88: 0xaca7000c,  # layout setter directly writes x low
            0x324ed8c: 0xaca60008,  # and x high, then native DisplayObject
            0x324ebac: 0xf6020008,  # sdc1 f2, 8(s0): native x in setPosition
            0x32513b0: 0xf6200008,  # setBounds directly replaces native x
            0x32513b4: 0x8c620000,  # then dispatches the original DisplayObject
            0x32513bc: 0x8c5901c8,  # x setter, bypassing Component set_x
            # Both attachment wrappers reach ComposingMenuCreator, whose
            # append path always pushes another wrapper into its array.
            0x1dd063c: 0x0320f809,
            0x2835d04: 0x8c590098,  # IComposingMenuCreator -> concrete+152
            0x2835240: 0x8e640008,  # creator's plugin array at+8
            0x2835250: 0x0320f809,  # unconditional array push
            0x2835278: 0x0320f809,  # append to its live List when present
            0x906fc8: 0x26050001,   # push grows previous length by one
            0x906fe8: 0xae020000,   # then stores at the previous end
        }
        for address, expected in caller.items():
            self.assertEqual(struct.unpack('>I', elf.at(address, 4))[0], expected, hex(address))
        field_code = elf.at(0x2a9d8ac, 0xc68)
        instructions = struct.unpack('>' + str(len(field_code) // 4) + 'I', field_code)
        self.assertTrue(any(word >> 26 == 9 and word & 0xffff == 144 for word in instructions))

    def test_native_guide_cache_and_shared_title_lifecycle(self):
        compiler = os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').exists():
            compiler = 'C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler, 'A C compiler is required')
        env = dict(os.environ, PATH=str(Path(compiler).parent) + os.pathsep + os.environ.get('PATH', ''))
        with tempfile.TemporaryDirectory(prefix='central-layout-') as folder:
            target = Path(folder) / ('central.exe' if os.name == 'nt' else 'central')
            subprocess.run([compiler, '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function',
                            str(PROJECT / 'test/test_central_layout.c'), '-o', str(target)],
                           env=env, check=True, capture_output=True, text=True)
            result = subprocess.run([str(target)], env=env, check=True, capture_output=True, text=True)
            self.assertIn('cached Guide callbacks and isolated title lifecycle passed', result.stdout)


if __name__ == '__main__':
    unittest.main()
