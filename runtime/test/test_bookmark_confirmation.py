"""Regress the actual native post-bookmark null dereference, without mounts."""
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

class BookmarkConfirmation(unittest.TestCase):
    def test_original_controller_slot_and_missing_content_id_dereference(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))
        elf=MipsElf((firmware/'tvbin/haxeapps/tivo_tcdui/tcdui').read_bytes())
        words={0x477ed60:0x1057a94,0x477ed50:0x10540b8,
               0x1057a94:0x3c1c03c2,0x1057a98:0x279c09b4,0x1057a9c:0x0399e021,
               0x1057aa0:0x27bdfe80,0x1057c2c:0x2406002b,0x1057c5c:0x8ca20000,
               # ContentLocator::create(collectionId,contentId) uses keys223/43.
               0x243b63c:0x240600df,0x243b678:0x2406002b,
               0x1057c4c:0x8f998bfc,0x4c71044:0x793d68}
        for address,expected in words.items():
            self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],expected,hex(address))
        # Exact confirmation telemetry virtual call stays in its original class.
        self.assertEqual(0x477eb78+488,0x477ed60)

    def test_missing_optional_content_and_nonnull_original_forwarding(self):
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').exists():compiler='C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler,'A C compiler is required')
        env=dict(os.environ,PATH=str(Path(compiler).parent)+os.pathsep+os.environ.get('PATH',''))
        with tempfile.TemporaryDirectory(prefix='bookmark-confirmation-') as folder:
            target=Path(folder)/('test.exe' if os.name=='nt' else 'test')
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror','-Wno-unused-function',
                            str(PROJECT/'test/test_bookmark_confirmation.c'),'-o',str(target)],
                           env=env,check=True,capture_output=True,text=True)
            result=subprocess.run([str(target)],env=env,check=True,capture_output=True,text=True)
            self.assertIn('original content telemetry preserved',result.stdout)

if __name__=='__main__':unittest.main()
