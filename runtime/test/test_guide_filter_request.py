"""Native private Guide handoff fixture; Linux also exercises actual file IO."""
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

class GuideFilterRequest(unittest.TestCase):
    def test_owned_session_protocol(self):
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').is_file():compiler='C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler)
        env=dict(os.environ,PATH=str(Path(compiler).parent)+os.pathsep+os.environ.get('PATH',''))
        with tempfile.TemporaryDirectory(prefix='guide-session-') as folder:
            exe=Path(folder)/('fixture.exe' if os.name=='nt' else 'fixture')
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror','-Wno-unused-function',
                            str(PROJECT/'test/test_guide_filter_request.c'),'-o',str(exe)],env=env,check=True,capture_output=True,text=True)
            result=subprocess.run([str(exe)],cwd=folder,env=env,check=True,capture_output=True,text=True,timeout=10)
            self.assertIn('Guide handoff packet age/session/genre/ownership and one-shot file protocol passed',result.stdout)

    def test_target_reader_imports_and_original_libc_exports(self):
        compiler=shutil.which('mips-linux-gnu-gcc')
        if not compiler:self.skipTest('MIPS cross compiler runs this target-import regression on Linux')
        symbols=shutil.which('mips-linux-gnu-nm');self.assertIsNotNone(symbols)
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))
        elf=MipsElf((firmware/'lib/libc.so.6').read_bytes())
        dynamic=next(header for header in elf.headers if header[0]==2)
        tags={}
        for tag,value in struct.iter_unpack('>II',elf.from_file(dynamic[1],dynamic[4]-dynamic[4]%8)):
            if not tag:break
            tags[tag]=value
        names=elf.at(tags[5],tags[10]);exports=set()
        for index in range(tags[0x70000011]):
            name,value,size,info,other,section=struct.unpack('>IIIBBH',elf.at(tags[6]+index*tags[11],16))
            if section:exports.add(names[name:names.index(b'\0',name)].decode('ascii'))
        self.assertNotIn('lstat',exports) # Actual firmware reproducer boundary.
        self.assertTrue({'open','fdopen','fread','fclose','close','__fxstat'}<=exports)
        with tempfile.TemporaryDirectory(prefix='guide-target-imports-') as folder:
            probe=Path(folder)/'probe.c';target=Path(folder)/'probe.o';shim=Path(folder)/'disk.o'
            header=(PROJECT/'native/guide_filter_request.h').as_posix()
            probe.write_text('#define _GNU_SOURCE\n#include "'+header+'"\n'
                'int probe(int *genre){return guide_request_pending()?guide_request_take(genre):guide_request_write(*genre);}\n')
            flags=['-D_TIME_BITS=32','-D_FILE_OFFSET_BITS=32','-mips32','-mabi=32','-mfp32','-O2','-fPIC','-Wall','-Wextra','-Werror']
            subprocess.run([compiler,*flags,'-c',str(probe),'-o',str(target)],check=True,capture_output=True,text=True)
            imported=subprocess.run([symbols,'-u',str(target)],check=True,capture_output=True,text=True).stdout
            undefined={line.split()[-1] for line in imported.splitlines() if line.split()}
            self.assertTrue({'open','fstat','fdopen'}<=undefined)
            self.assertTrue({'lstat','lstat64','__lxstat','__lxstat64'}.isdisjoint(undefined))
            # The final adapter defines fstat; its existing shim invokes the
            # original libc's supported __fxstat rather than a modern import.
            subprocess.run([compiler,*flags,'-c',str(PROJECT/'native/linux_user_disk.c'),'-o',str(shim)],check=True,capture_output=True,text=True)
            defined=subprocess.run([symbols,'-g','--defined-only',str(shim)],check=True,capture_output=True,text=True).stdout
            self.assertIn('fstat',{line.split()[-1] for line in defined.splitlines() if line.split()})

if __name__=='__main__':unittest.main(verbosity=2)
