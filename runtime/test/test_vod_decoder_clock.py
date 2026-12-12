"""Resume/trick coordinates from original decoder observations; no device calls."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]


class VodDecoderClock(unittest.TestCase):
    def test_original_provider_layout_and_first_decoder_anchor(self):
        firmware = Path(os.environ.get('OPENTE3_TEST_FIRMWARE', PROJECT / 'research/extracted/root'))
        library = firmware / 'lib/plugins/mediacontrol/dynTvFfMpegPluginMediaControlProvider.so'
        self.assertTrue(library.is_file(), 'Set OPENTE3_TEST_FIRMWARE to the extracted original firmware for this ABI check')
        sys.path.insert(0, str(PROJECT / 'tools'))
        from mips_elf import MipsElf
        raw = library.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), '277a242dc15004b972f877d59deaaa56c3b11055a324e13ac8eabc33ad83ceb0')
        elf = MipsElf(raw)
        self.assertEqual(elf.at(0x1a368, 16).hex(), '3c1c0005279cd3c80399e02127bdffc0')
        # Original GetDecoderPts accesses base at+16/+20 and seek offset+32/+36.
        code = elf.at(0x1a368, 0x1c4)
        self.assertIn(bytes.fromhex('8e420010'), code)
        self.assertIn(bytes.fromhex('8e420014'), code)
        self.assertIn(bytes.fromhex('8e440024'), code)
        self.assertIn(bytes.fromhex('8e480020'), code)

    def test_resumed_absolute_clock_pause_trick_return_and_seek_zero(self):
        fixture = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "vod_decoder_clock.h"
static unsigned char object[64];
static int64_t decoder_pts;
static int fail,calls;
static void put64(unsigned offset,int64_t value){memcpy(object+offset,&value,8);}
static int64_t get64(unsigned offset){int64_t value;memcpy(&value,object+offset,8);return value;}
static void put32(unsigned offset,uint32_t value){memcpy(object+offset,&value,4);}
/* Original 0x1a368's measured timestamp/base/offset calculation. No elapsed
 * time is supplied, and a failed decoder sample cannot establish an anchor. */
static long long original(void *self){
 assert(self==object);calls++;
 if(fail)return -1;
 int64_t base=get64(16);
 if(base==-1){base=decoder_pts-90*get64(32);put64(16,base);}
 if(decoder_pts<base){base=decoder_pts;put64(16,base);}
 return decoder_pts-base;
}
static void begin(void){
 memset(object,0,sizeof object);put32(0,1);put64(8,5757803);put64(16,-1);put32(52,3);
}
static long long observe(int64_t ms){decoder_pts=126000+90*ms;return vod_decoder_clock(object,1,original);}
int main(void){
 const int64_t starts[]={0,3384384,5750000};
 for(unsigned i=0;i<sizeof starts/sizeof *starts;i++){
  begin();int64_t start=starts[i];
  assert(observe(start)==90*start && get64(16)==126000 && get64(32)==0);
  assert(observe(start+79)==90*(start+79)); /* Actual next decoded picture. */
 }
 begin();fail=1;assert(observe(3384384)==-1 && get64(16)==-1);fail=0;
 int64_t paused=observe(3384384);assert(paused==304594560);
 /* Pause holds the last actual decoder PTS, with no wall-clock extrapolation. */
 assert(vod_decoder_clock(object,1,original)==paused);
 assert(vod_decoder_clock(object,1,original)==paused);
 /* Original GetPts trick arithmetic starts at that measured media position;
 * SetTrickMode's return-to-play target adds only the original offset field. */
 int64_t forward=paused+90*3000,reverse=paused-90*3000;
 assert(get64(32)+forward/90==3387384);
 assert(get64(32)+reverse/90==3381384);
 begin();assert(observe(3387384)==forward); /* Normal play after FF seek. */
 begin();assert(observe(3381384)==reverse); /* Normal play after REW seek. */
 begin();assert(observe(0)==0 && observe(1000)==90000); /* From beginning. */
 /* Unowned, live, non-zero original-offset and wrong-mode contexts retain
 * precisely the original provider result and its original anchor. */
 begin();decoder_pts=90*3384384+126000;
 assert(vod_decoder_clock(object,0,original)==0 && get64(16)==decoder_pts);
 begin();put64(8,0);assert(vod_decoder_clock(object,1,original)==0 && get64(16)==decoder_pts);
 begin();put32(0,0);assert(vod_decoder_clock(object,1,original)==0 && get64(16)==decoder_pts);
 begin();put32(52,4);assert(vod_decoder_clock(object,1,original)==0 && get64(16)==decoder_pts);
 begin();put64(32,1000);assert(vod_decoder_clock(object,1,original)==90000 && get64(16)==decoder_pts-90000);
 begin();decoder_pts=100;assert(vod_decoder_clock(object,1,original)==0 && get64(16)==100);
 puts("VOD absolute resume, measured pause, FF/REW return targets, seek zero and provider isolation passed.");
 return 0;
}
'''
        compiler = os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').exists():
            compiler = 'C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler)
        env = dict(os.environ, PATH=str(Path(compiler).parent) + os.pathsep + os.environ.get('PATH', ''))
        with tempfile.TemporaryDirectory(prefix='vod-clock-') as folder:
            source = Path(folder) / 'clock.c'
            target = Path(folder) / ('clock.exe' if os.name == 'nt' else 'clock')
            source.write_text(fixture)
            subprocess.run([compiler, '-std=c11', '-Wall', '-Wextra', '-Werror', '-I', str(PROJECT / 'native'),
                            str(source), '-o', str(target)], env=env, check=True)
            subprocess.run([str(target)], env=env, check=True)


if __name__ == '__main__':
    unittest.main()
