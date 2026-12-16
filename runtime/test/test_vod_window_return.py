"""WINDOW restores both native VOD screens without reusing retired playback."""
from pathlib import Path
import hashlib,os,shutil,subprocess,sys,tempfile,unittest

ROOT=Path(__file__).resolve().parents[1]

class VodWindowReturn(unittest.TestCase):
    def test_original_recording_screen_argument_abi(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',ROOT/'research/extracted/root'))
        app=firmware/'tvbin/tivoapp'
        if not app.is_file():self.skipTest('original firmware fixture not supplied')
        sys.path.insert(0,str(ROOT/'tools'))
        from mips_elf import MipsElf
        raw=app.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'4a75a9460de6d37cb0d41a0d30fc16c84250662b24b92f1844418a03c1764482')
        elf=MipsElf(raw)
        # Genuine My Shows argument constructor: lui a1,1; ori a1,a1,0x6760.
        self.assertEqual(elf.at(0x11abb74,4).hex(),'3c050001')
        self.assertEqual(elf.at(0x11abb7c,4).hex(),'34a56760')
        self.assertEqual(elf.at(0x15490d0,4).hex(),'3c1c019c')

    def test_native_arguments_and_exact_playback_generation(self):
        generation=(ROOT/'native/live_playback_transition.h').read_text().split('struct LivePlaybackTransition {')[0]
        window=(ROOT/'native/vod_return.h').read_text().split('__attribute__((constructor))')[0]
        fixture=r'''
#define _GNU_SOURCE
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/stat.h>
static char generation_path[80],lock_path[80];
#define VOD_GENERATION_PATH generation_path
#define VOD_GENERATION_LOCK lock_path
'''+generation+r'''
'''+window+r'''
static int attached=1,sets,fallbacks,released,ready_calls;
static unsigned char screen[340],teleport[160],model;
static uint32_t vod[16]={172167},recording[16]={0x16760},other[16]={1};
static void *expected;
static unsigned long kind(const void *p){return *(const uint32_t*)p;}
static int identity(char out[34]){
 struct VodGenerationSnapshot s;vod_generation_capture(&s);
 if(s.fd<0)return 0;
 memcpy(out,s.identity,33);vod_generation_release(&s);return 1;
}
static void release(void *p){assert(((uint32_t*)p)[2]);((uint32_t*)p)[2]--;released++;}
static int current(void){return attached;}
static void set(void *p,void *args){assert(p==&model && args==expected);sets++;}
static void fallback(void *p){assert(p==teleport);fallbacks++;}
static int ready(void *p,unsigned char value){assert(p==screen);ready_calls++;return value?17:18;}
static void args(void *p){memcpy(screen+316,&p,sizeof p);expected=p;}
int main(int argc,char **argv){
 assert(argc==2);snprintf(generation_path,sizeof generation_path,"%s/active",argv[1]);
 snprintf(lock_path,sizeof lock_path,"%s/lock",argv[1]);
 void *p=&model;memcpy(teleport+132,&p,sizeof p);
 vod_return_ops=(struct VodReturnOps){kind,identity,vod_return_retain,release,set,current};
 original_vod_return_exit=fallback;original_vod_recording_ready=ready;
 const char *id="00000000000000000000000000000001";
 vod_generation_publish(id);args(recording);
 assert(vod_recording_ready(screen,0)==18 && !vod_return_arguments);
 assert(vod_recording_ready(screen,1)==17 && recording[2]==1);
 vod_return_exit(teleport);assert(sets==1 && !fallbacks);
 /* Pressing TiVo leaves the same generation; repeated ZOOM reuses it. */
 vod_return_exit(teleport);assert(sets==2 && recording[2]==1);
 /* A new launch of the SAME title must not reuse old native arguments. */
 vod_generation_publish(id);vod_return_exit(teleport);
 assert(sets==2 && fallbacks==1 && !vod_return_arguments && !recording[2]);
 args(vod);vod_return_capture(screen);vod_return_exit(teleport);
 assert(sets==3 && vod[2]==1);
 attached=0;vod_return_exit(teleport);assert(sets==3 && fallbacks==2);
 vod_return_capture(screen);assert(!vod_return_arguments && !vod[2]);attached=1;
 args(other);vod_return_capture(screen);vod_return_exit(teleport);
 assert(sets==3 && fallbacks==3 && !other[2]);
 args(recording);vod_return_capture(screen);vod_generation_clear();vod_return_exit(teleport);
 assert(sets==3 && fallbacks==4 && !recording[2]);
 assert(ready_calls==2 && released==3);
 unlink(lock_path);puts("My Shows/WatchVod WINDOW return, native ownership and stale generation isolation PASS");
}
'''
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        self.assertIsNotNone(compiler,'C compiler required')
        with tempfile.TemporaryDirectory(prefix='vod-window-') as folder:
            source=Path(folder)/'window.c';exe=Path(folder)/'window'
            source.write_text(fixture)
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Wno-unused-function',str(source),'-o',str(exe)],check=True)
            subprocess.run([str(exe),folder],check=True)

if __name__=='__main__':unittest.main()
