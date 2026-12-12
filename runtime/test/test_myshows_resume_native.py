"""The native recording Resume choice survives the IP transport boundary."""
import hashlib,os,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path


class MyShowsResume(unittest.TestCase):
    def test_original_recording_request_bookmark_offsets_are_verified(self):
        root=Path(__file__).resolve().parents[1]
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',root/'research/extracted/root'))
        app=firmware/'tvbin/tivoapp'
        if not app.is_file():self.skipTest('original firmware fixture not supplied')
        sys.path.insert(0,str(root/'tools'))
        from mips_elf import MipsElf
        raw=app.read_bytes();elf=MipsElf(raw)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'4a75a9460de6d37cb0d41a0d30fc16c84250662b24b92f1844418a03c1764482')
        # Explicit From beginning skips the default last-bookmark branch.
        self.assertEqual(elf.at(0x15319ac,8).hex(),'9242002854400012')
        # Last bookmark.time's 64-bit ns -> request.tOffset; presence at+24.
        self.assertEqual(elf.at(0x15319dc,8).hex(),'8c71001c8c700018')
        self.assertEqual(elf.at(0x15319ec,12).hex(),'ac710024ac700020a0620018')

    def test_original_toffset_controls_exact_ip_start_without_forcing_resume(self):
        root=Path(__file__).resolve().parents[1]
        source=(root/'native/jellyfin_media.c').read_text()
        uri=source[source.index('#define OPENTE3_VOD_BYTES_PER_MS '):source.index('/* The firmware\'s VOD UI sends')]
        adapter=source[source.index('static uint32_t jellyfin_recording_start_ms('):source.index('unsigned long opente3_play_video(')]
        fixture=r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define R_OK 4
static unsigned char client[32],request[80],replacement[64];
static const char identity[]="00000000000000000000000000000001";
static char assigned_uri[320];
static unsigned duration=600,expected_position;
static int mapped=1,plays,releases,clears,published;
static int jellyfin_recording_lookup(unsigned long long wanted,unsigned long *low,char out[33],unsigned *seconds)
{assert(wanted==0x40000001ULL);if(!mapped)return 0;*low=0x40000001UL;memcpy(out,identity,33);*seconds=duration;return 1;}
static void create(void **out,void *pool,unsigned long kind)
{(void)pool;assert(kind==172805);memset(replacement,0,sizeof replacement);*out=replacement;}
static void assign(void *value,const char *text)
{assert(value==replacement+16);snprintf(assigned_uri,sizeof assigned_uri,"%s",text);}
static void release(void *value){assert(value==replacement);releases++;}
static void *firmware_symbol(const char *library,const char *symbol)
{
 (void)library;
 if(!strcmp(symbol,"_ZN14TvIdlStructTmk6CreateEP10TmkMempoolm"))return (void*)create;
 if(!strcmp(symbol,"_ZN9TmkStringaSEPKc"))return (void*)assign;
 if(!strcmp(symbol,"_ZN7TmkCore7DownRefEv"))return (void*)release;
 assert(0);return NULL;
}
static void vod_generation_clear(void){clears++;}
static void vod_generation_publish(const char *id){assert(!strcmp(id,identity));published++;}
static int autoplay_next_vod(const char *id){assert(!strcmp(id,identity));return 0;}
static int fixture_access(const char *path,int mode)
{assert(strstr(path,identity) && mode==R_OK);return 0;}
static unsigned long play(void *self,void *next)
{
 assert(self==client && next==replacement);plays++;
 uint32_t position;memcpy(&position,replacement+0x20,4);
 assert(position==expected_position && replacement[0x1c]==(expected_position?1:0));
 const char *start=strstr(assigned_uri,"&start=");
 if(expected_position){char wanted[32];snprintf(wanted,sizeof wanted,"&start=%u",expected_position);assert(start && !strcmp(start,wanted));}
 else assert(!start);
 assert(strstr(assigned_uri,identity));return 0x1234;
}
#define access fixture_access
'''+uri+adapter+r'''
static void check(unsigned char present,int64_t ns,unsigned seconds,unsigned expected,int known)
{
 unsigned char before[sizeof request];uint64_t id=0x40000001ULL;
 memset(request,0x55,sizeof request);memcpy(request+16,&id,sizeof id);
 request[0x18]=present;memcpy(request+0x20,&ns,sizeof ns);memcpy(before,request,sizeof request);
 duration=seconds;expected_position=expected;mapped=known;
 int old_plays=plays,old_releases=releases,old_clears=clears,old_published=published,handled=-1;
 assert(jellyfin_recording_request(client,request,play,&handled)==(known?0x1234UL:0));
 assert(handled==known && plays==old_plays+known && releases==old_releases+known);
 assert(clears==old_clears+known && published==old_published+known);
 assert(!memcmp(before,request,sizeof request));
}
int main(void)
{
 check(1,334083000000LL,600,334083,1);
 check(1,334083999999LL,600,334083,1);
 check(0,334083000000LL,600,0,1); /* Original From beginning/absent optional. */
 check(1,0,600,0,1);            /* Explicit zero never borrows a saved file. */
 check(1,-1000000,600,0,1);
 check(1,600000000000LL,600,0,1);
 check(1,INT64_MAX,600,0,1);
 check(1,334083000000LL,0,0,1);
 check(2,334083000000LL,600,0,1);
 check(1,334083000000LL,600,0,0);
 puts("My Shows Resume: native tOffset, exact ms, From beginning, bounds, immutable request and original IP route PASS");
 return 0;
}
'''
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        windows=Path('C:/msys64/ucrt64/bin/gcc.exe')
        if not compiler and windows.exists():compiler=str(windows)
        self.assertIsNotNone(compiler,'C compiler required for production adapter fixture')
        with tempfile.TemporaryDirectory(prefix='myshows-resume-') as folder:
            source_path=Path(folder)/'fixture.c';source_path.write_text(fixture)
            output=Path(folder)/('fixture.exe' if os.name=='nt' else 'fixture')
            environment=os.environ.copy();environment['PATH']=str(Path(compiler).parent)+os.pathsep+environment.get('PATH','')
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror',str(source_path),'-o',str(output)],check=True,env=environment)
            subprocess.run([str(output)],check=True,env=environment,capture_output=True)


if __name__=='__main__':unittest.main(verbosity=2)
