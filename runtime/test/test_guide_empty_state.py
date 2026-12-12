"""Use the original HD Guide notification path for genuinely empty categories."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from mips_elf import MipsElf
from parse_brf import parse
import appearance_sd


class GuideEmptyState(unittest.TestCase):
    def test_original_notification_background_and_native_text_have_separate_roles(self):
        project=Path(__file__).resolve().parents[1]
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',project/'research/extracted/root'))
        elf=MipsElf((firmware/'tvbin/tivoapp').read_bytes())
        # Original native notification paint: skin+56 feeds FillRect (+76);
        # skin+60 feeds SetForeground (+16). These are not grid-cell colours.
        self.assertEqual(elf.at(0x15d6d68,12).hex(),'8ea301ac8c59004c8c660038')
        self.assertEqual(elf.at(0x15d6e44,8).hex(),'8ea201ac8c50003c')
        self.assertEqual(elf.at(0x15d6e84,8).hex(),'8ec200008c590010')
        for contract,member in ((10,56),(11,60),(14,72)):
            self.assertEqual(struct.unpack('>Hh',elf.at(0x2a3be40+4*contract,4)),(0x4003,member))
        name='atlas_video/lib/mwcontrols/TvGuideHdSkinStandard.brf'
        raw=(firmware/appearance_sd.ROOT/name).read_bytes()
        before={r['contract_index']:r for r in parse(raw)['records']}
        out=appearance_sd.rewrite_colours(raw,appearance_sd.COLOURS[name])
        after={r['contract_index']:r for r in parse(out)['records']}
        self.assertEqual(before[10]['value'],'0xff010101')
        self.assertEqual(after[10]['value'],'0xff30252f')
        self.assertEqual(after[11],before[11]) # Original light notification text.
        self.assertEqual(after[11]['value'],'0xffebebeb')
        self.assertEqual(after[14]['value'],'0xffebebeb') # Selected cell text.
        # Original messages, markup, button images and font stay out of the
        # overlay; fixing contrast must not create replacement UI text.
        self.assertNotIn('atlas_video/lib/mwcontrols/TvGuideHdBaseWidget.brf',appearance_sd.COLOURS)
        messages=parse((firmware/appearance_sd.ROOT/'atlas_video/lib/mwcontrols/TvGuideHdBaseWidget.brf').read_bytes())
        values={r['contract_index']:r['value'] for r in messages['records']}
        self.assertEqual(values[23],'No channels match your filter.')
        self.assertEqual(values[22],'<br/>Press %1$s to choose a different filter.')

    def test_original_firmware_entrypoints_and_hd_virtual_slots(self):
        project=Path(__file__).resolve().parents[1]
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',project/'research/extracted/root'))
        path=firmware/'tvbin/tivoapp'
        self.assertTrue(path.is_file(),'Set OPENTE3_TEST_FIRMWARE to original extracted firmware')
        elf=MipsElf(path.read_bytes())
        self.assertEqual(elf.at(0x15dfa2c,16).hex(),'3c1c0193279ca73c0399e02127bdffc8')
        self.assertEqual(elf.at(0x15dfc88,16).hex(),'27bdffd8afbf0020afb1001cafb00018')
        for slot in (0x2daa508,0x2daa6a8,0x2daa830):
            self.assertEqual(struct.unpack('>I',elf.at(slot,4))[0],0x15dfa2c)
        # HD container +160/+164 own notification visibility. Original grid
        # UpdateContainerNotificationText dispatches these, not adapter fields.
        self.assertEqual(struct.unpack('>I',elf.at(0x2d7c2c8+160,4))[0],0x10d39c4)
        self.assertEqual(struct.unpack('>I',elf.at(0x2d7c2c8+164,4))[0],0x15d7564)
        # Verify the native updater's channel-count load and native bool setter
        # dispatch. The shim never changes the zero count or selected category.
        instructions=struct.unpack('>34I',elf.at(0x15dfc88,136))
        self.assertIn(0x8e0300a8,instructions) # lw v1,168(s0): channel count
        self.assertIn(0x8c5900a0,instructions) # lw t9,160(v0): native setter

    def test_native_empty_sync_and_recovery_without_drawing(self):
        project=Path(__file__).resolve().parents[1]
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').exists():compiler='C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler,'A C compiler is required')
        env=dict(os.environ,PATH=str(Path(compiler).parent)+os.pathsep+os.environ.get('PATH',''))
        with tempfile.TemporaryDirectory(prefix='guide-empty-') as folder:
            target=Path(folder)/('empty.exe' if os.name=='nt' else 'empty')
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror',
                str(project/'test/test_guide_empty_state.c'),'-o',str(target)],env=env,check=True,capture_output=True,text=True)
            result=subprocess.run([str(target)],env=env,check=True,capture_output=True,text=True)
            self.assertIn('Original HD Guide empty notification sync',result.stdout)


if __name__=='__main__':unittest.main()
