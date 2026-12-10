"""Run the production VOD request adapter against an original-layout fixture."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import sys


class NativeVodResume(unittest.TestCase):
    def test_original_ffmpeg_provider_parses_start_before_reader_launch(self):
        root=Path(__file__).resolve().parents[1]
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',root/'research/extracted/root'))
        library=firmware/'lib/plugins/mediacontrol/dynTvFfMpegPluginMediaControlProvider.so'
        if not library.is_file():self.skipTest('original firmware fixture not supplied')
        sys.path.insert(0,str(root/'tools'))
        from mips_elf import MipsElf
        raw=library.read_bytes();elf=MipsElf(raw)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'277a242dc15004b972f877d59deaaa56c3b11055a324e13ac8eabc33ad83ceb0')
        self.assertEqual(elf.at(0x1c0a8,6),b'start\0')
        # Initialize's query table binds start to self+0x78 (OpenParams+0xc).
        self.assertEqual(elf.at(0xcc94,4).hex(),'26e20078')
        self.assertEqual(elf.at(0xccac,4).hex(),'afa20074')
        # Open checks that string, parses decimal, then calls existing
        # SeekInternal(milliseconds, mode3) before starting the reader.
        self.assertEqual(elf.at(0x17568,4).hex(),'2650000c')
        self.assertEqual(elf.at(0x176b4,28).hex(),'8f99826c00403821000237c302202021240200030320f809afa20010')

    def test_original_resume_flag_controls_exact_millisecond_start(self):
        root=Path(__file__).resolve().parents[1]
        source=(root/'native/jellyfin_media.c').read_text()
        start=source.index('#define OPENTE3_VOD_BYTES_PER_MS ')
        end=source.index('/* The provider publishes one row per Jellyfin DVR item:',start)
        fixture=r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static unsigned char client[32],request[64],channel[128],vod[96],replacement[64];
static unsigned char before_request[64],before_channel[128],before_vod[96];
static const char identity[]="00000000000000000000000000000001";
static const char *asset="tivo:of.536870913";
static FILE *map_file;
static int plays,stores,generations,releases;
static uint32_t expected_position;
static char assigned_uri[320];
static unsigned long kind(const void *object)
{uint32_t value;memcpy(&value,object,4);return value;}
static const char *utf8(const void *value)
{assert(value==vod+16);return asset;}
static void create(void **value,void *pool,unsigned long id)
{(void)pool;assert(id==172805);memset(replacement,0,sizeof replacement);*value=replacement;}
static void assign(void *value,const char *text)
{assert(value==replacement+16);snprintf(assigned_uri,sizeof assigned_uri,"%s",text);}
static void release(void *value)
{assert(value==replacement);releases++;}
static void *firmware_symbol(const char *library,const char *name)
{
    (void)library;
    if(!strcmp(name,"_ZNK9TmkString4Utf8Ev"))return (void*)utf8;
    if(!strcmp(name,"_ZN14TvIdlStructTmk6CreateEP10TmkMempoolm"))return (void*)create;
    if(!strcmp(name,"_ZN9TmkStringaSEPKc"))return (void*)assign;
    if(!strcmp(name,"_ZN7TmkCore7DownRefEv"))return (void*)release;
    assert(0);return NULL;
}
static int vod_channel_store(const void *value,const char *id)
{assert(value==channel && !strcmp(id,identity));stores++;return 1;}
static int vod_generation_publish(const char *id)
{assert(!strcmp(id,identity));generations++;return 1;}
static void verify_uri(void)
{
    const char prefix[]="ipasset://ffmpeg?";
    assert(!strncmp(assigned_uri,prefix,sizeof prefix-1));
    char outer[320];snprintf(outer,sizeof outer,"%s",assigned_uri+sizeof prefix-1);
    unsigned fields=0;
    for(char *token=strtok(outer,"&");token;token=strtok(NULL,"&")) {
        char *value=strchr(token,'=');assert(value);*value++=0;unsigned field=0;
        if(!strcmp(token,"url")) {
            field=1;assert(!strcmp(value,"http%3A%2F%2F10.0.2.2%3A11408%2Fvod%2F00000000000000000000000000000001.ts"));
        } else if(!strcmp(token,"format")){field=2;assert(!strcmp(value,"ts"));}
        else if(!strcmp(token,"protocol")){field=4;assert(!strcmp(value,"http"));}
        else if(!strcmp(token,"seekmode")){field=8;assert(!strcmp(value,"byte-range"));}
        else if(!strcmp(token,"bitrate")){field=16;assert(!strcmp(value,"4000"));}
        else if(!strcmp(token,"duration")){field=32;assert(!strcmp(value,"600000"));}
        else if(!strcmp(token,"start")) {
            char wanted[16];snprintf(wanted,sizeof wanted,"%u",expected_position);
            field=64;assert(expected_position && !strcmp(value,wanted));
        } else assert(0);
        assert(!(fields&field));fields|=field;
    }
    assert(fields==(63u|(expected_position?64u:0u)));
}
static unsigned long play(void *value,void *next)
{
    assert(value==client && next==replacement);plays++;
    uint32_t position;memcpy(&position,replacement+0x20,4);
    assert(position==expected_position);
    assert(replacement[0x1c]==(expected_position?1:0));
    assert(replacement[0x14]==0 && replacement[0x24]==0);
    verify_uri();
    return 0x1234;
}
static FILE *fixture_fopen(const char *path,const char *mode)
{assert(!strcmp(path,"/etc/opente3-jellyfin-vod-map.tsv") && !strcmp(mode,"r"));if(map_file)rewind(map_file);return map_file;}
static int fixture_fclose(FILE *value){assert(value==map_file);return 0;}
#define fopen fixture_fopen
#define fclose fixture_fclose
'''+source[start:end]+r'''
#undef fopen
#undef fclose
static void mapping(const char *row)
{if(map_file)fclose(map_file);map_file=tmpfile();assert(map_file);fputs(row,map_file);rewind(map_file);}
static void check(unsigned char present,unsigned char value,const char *row,
                  uint32_t wanted,unsigned long status,int handled)
{
    mapping(row);vod[0x2c]=present;vod[0x2d]=value;
    memcpy(before_request,request,sizeof request);memcpy(before_channel,channel,sizeof channel);
    memcpy(before_vod,vod,sizeof vod);
    int previous=plays,was_stores=stores,was_generations=generations,was_releases=releases,result=-1;
    expected_position=wanted;
    assert(jellyfin_vod_request(client,request,play,kind,&result)==status && result==handled);
    int dispatched=status==0x1234;
    assert(plays==previous+dispatched && stores==was_stores+dispatched);
    assert(generations==was_generations+dispatched && releases==was_releases+dispatched);
    assert(!memcmp(before_request,request,sizeof request));
    assert(!memcmp(before_channel,channel,sizeof channel));
    assert(!memcmp(before_vod,vod,sizeof vod));
}
int main(void)
{
    void *pointer=channel;memcpy(request+16,&pointer,sizeof pointer);
    pointer=vod;memcpy(channel+96,&pointer,sizeof pointer);
    uint32_t type=0x280a0;memcpy(channel,&type,4);type=172225;memcpy(vod,&type,4);
    const char *saved="536870913 00000000000000000000000000000001 600 334083\n";
    check(1,1,saved,334083,0x1234,1);
    check(1,0,saved,0,0x1234,1); /* Explicit From beginning preserves the bookmark. */
    check(0,1,saved,0,0x1234,1); /* Absent optional does not borrow the stale value. */
    check(0,0,"536870913 00000000000000000000000000000001 600\n",0,0x1234,1);
    const char *bad[]={"0","-4294966296","600000","2147483648","99999999999999999999999","334083x","334083 extra"};
    for(unsigned i=0;i<sizeof bad/sizeof bad[0];i++) {
        char row[160];snprintf(row,sizeof row,"536870913 %s 600 %s\n",identity,bad[i]);
        check(1,1,row,0,0x1234,1); /* Stock Watch Now also sets true without a valid bookmark. */
        check(1,0,row,0,0x1234,1);
    }
    check(1,1,"536870913 00000000000000000000000000000001 600\n",0,0x1234,1);
    check(1,1,"536870914 00000000000000000000000000000001 600 334083\n",0,0,0);
    char longrow[512];size_t prefix=strlen(saved)-1;
    memcpy(longrow,saved,prefix);memset(longrow+prefix,' ',220-prefix);
    strcpy(longrow+220,"extra\n");
    check(1,1,longrow,0,0,0); /* A token beyond the read buffer is not invisible. */
    memset(longrow,' ',159);strcpy(longrow+159,saved);
    check(1,1,longrow,0,0,0); /* A continuation is not a new allowed identity. */
    memset(longrow,' ',220);longrow[220]='\n';strcpy(longrow+221,saved);
    check(1,1,longrow,334083,0x1234,1); /* Drain only the oversized row. */
    asset="tivo:as.536870913";check(1,1,saved,334083,0x1234,1);
    fclose(map_file);
    puts("Native VOD Resume: original optional flag, exact milliseconds, From beginning, no-bookmark Watch Now and malformed bookmark fallback PASS");
    return 0;
}
'''
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        windows=Path('C:/msys64/ucrt64/bin/gcc.exe')
        if not compiler and windows.exists():compiler=str(windows)
        self.assertIsNotNone(compiler,'C compiler required for production adapter fixture')
        with tempfile.TemporaryDirectory(prefix='vod-resume-native-') as folder:
            c=Path(folder)/'fixture.c';output=Path(folder)/('fixture.exe' if os.name=='nt' else 'fixture')
            c.write_text(fixture)
            env=os.environ.copy();env['PATH']=str(Path(compiler).parent)+os.pathsep+env.get('PATH','')
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror',str(c),'-o',str(output)],check=True,env=env)
            subprocess.run([str(output)],check=True,env=env)


if __name__=='__main__':unittest.main(verbosity=2)
