"""Execute actual observer and exported STC functions from nexus_decode.h.

The fixture stubs decoder status/transport only. It includes nexus_clock.h
unchanged and extracts the currently integrated function bodies from source.
"""
import argparse
from pathlib import Path
import subprocess
import tempfile


def function(source, signature):
    start = source.index(signature + '\n{')
    end = source.index('{', start) + 1
    depth = 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


PREFIX = r'''
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <assert.h>
#include <dlfcn.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
_Static_assert(sizeof(void*)==4,"Production MIPS o32 integration fixture");
enum {stc_handle=0x100,invalid_parameter=2};
static double now;
static uint32_t decoded_status[16];
static uint32_t legacy_stc_value[2],legacy_stc_decoded_at[2];
static uint8_t legacy_stc_frozen[2],legacy_stc_valid[2];
static pthread_mutex_t decoder_lifecycle_lock=PTHREAD_MUTEX_INITIALIZER;
struct Playpump {uint32_t token,decoder_generation;};
static struct Playpump first={77,1},second={88,2},*video_pump;
static unsigned poll_calls,control_calls,last_operation,last_rate;
static double pcm_now(void) {return now;}
static void decoder_poll_status(void) {++poll_calls;}
static uint32_t decoder_token(struct Playpump *pump) {return pump->token;}
static int decoder_send(struct Playpump *pump,unsigned operation,const void *data,unsigned size,int reply)
{
    assert(pump==video_pump && operation==5 && size==4 && reply==0);
    ++control_calls;last_operation=operation;last_rate=ntohl(*(const uint32_t*)data);return 0;
}
static int fixture_access(const char *path,int mode)
{assert(!strcmp(path,"/dev/nim0") && mode==F_OK);return -1;}
static void *fixture_dlsym(void *handle,const char *symbol)
{(void)handle;(void)symbol;return NULL;}
#define access fixture_access
#define dlsym fixture_dlsym
#include "nexus_clock.h"
'''

SUFFIX = r'''
static void reset(int native)
{
    setenv("OPENTE3_NATIVE_TUNERS",native?"1":"0",1);
    memset(opente3_stc_clocks,0,sizeof opente3_stc_clocks);
    memset(legacy_stc_value,0,sizeof legacy_stc_value);
    memset(legacy_stc_decoded_at,0,sizeof legacy_stc_decoded_at);
    memset(legacy_stc_frozen,0,sizeof legacy_stc_frozen);
    memset(legacy_stc_valid,0,sizeof legacy_stc_valid);
    memset(decoded_status,0,sizeof decoded_status);
    now=0;video_pump=NULL;poll_calls=control_calls=last_operation=last_rate=0;
}
static void status(uint32_t pts45,uint32_t token,unsigned flags,unsigned frames)
{
    uint64_t pts90=(uint64_t)pts45*2;
    decoded_status[2]=flags;decoded_status[7]=(uint32_t)(pts90>>32);
    decoded_status[8]=(uint32_t)pts90;decoded_status[9]=frames;decoded_status[13]=token;
}
static uint32_t get(double seconds)
{
    now=seconds;uint32_t value=0xbad;
    NEXUS_StcChannel_GetStc(stc_handle,&value);return value;
}
int main(void)
{
    reset(0);assert(!NEXUS_StcChannel_SetStc(stc_handle,100));
    assert(get(10)==100 && get(100)==100); /* legacy predecode clock is flat */
    status(45000,0,0,0);assert(get(101)==45100);
    assert(!NEXUS_StcChannel_Freeze(stc_handle,1));status(90000,0,0,0);
    assert(get(200)==45100);
    assert(!NEXUS_StcChannel_Freeze(stc_handle,0));status(135000,0,0,0);
    assert(get(201)==90100);
    assert(!opente3_stc_clocks[0].initialized && control_calls==0);
    puts("PASS actual legacy exports retain PTS-only predecode, pause and resume behavior with native off");
    reset(1);assert(!NEXUS_StcChannel_SetStc(stc_handle,100));
    assert(get(1)==45100);
    assert(!NEXUS_StcChannel_Freeze(stc_handle,1));assert(get(100)==45100);
    assert(!NEXUS_StcChannel_Freeze(stc_handle,0));assert(get(101)==90100);
    video_pump=&first;now=101;assert(!NEXUS_StcChannel_Freeze(stc_handle,1));
    assert(control_calls==1 && last_operation==5 && last_rate==0);
    now=102;assert(!NEXUS_StcChannel_Freeze(stc_handle,0));
    assert(control_calls==2 && last_rate==1000);
    assert(!NEXUS_StcChannel_SetRate(stc_handle,1000,999));assert(control_calls==2);
    puts("PASS actual native exports advance before decode, freeze continuously and retain existing Freeze control");
    reset(1);video_pump=&first;status(900000,77,2,999);
    assert(!opente3_clock_observe().decoded_valid);
    assert(!NEXUS_StcChannel_SetStc(stc_handle,0));
    status(950000,77,2,999);assert(get(1)==45000); /* stale global frame count is not a valid owner */
    status(1000000,88,8,1000);assert(!opente3_clock_observe().decoded_valid);
    assert(get(2)==90000);
    status(1500000,77,8,1001);
    struct Opente3ClockObservation observation=opente3_clock_observe();
    assert(observation.decoded_valid && observation.generation==1 && observation.pts45==1500000);
    assert(get(3)==135000); /* first valid source anchors without importing absolute PTS */
    status(1545000,77,8,1002);assert(get(4)==180000);
    video_pump=&second;status(50000,88,8,1003);assert(get(5)==225000);
    status(95000,88,8,1004);assert(get(6)==270000);
    video_pump=NULL;assert(!opente3_clock_observe().decoded_valid);
    puts("PASS actual observer rejects stale flag2/wrong owner; matching flag8 and generation switch preserve continuity");
    reset(1);uint32_t unchanged=0xabcdef;
    NEXUS_StcChannel_GetStc(stc_handle-1,&unchanged);assert(unchanged==0xabcdef);
    NEXUS_StcChannel_GetStc(stc_handle,NULL);assert(poll_calls==0);
    assert(NEXUS_StcChannel_Freeze(stc_handle+2,1)==2);
    assert(NEXUS_StcChannel_SetStc(stc_handle-1,0)==2);
    assert(poll_calls==0 && control_calls==0);
    puts("PASS actual export invalid-handle/null guards do not access decoder state");
    return 0;
}
'''

parser = argparse.ArgumentParser()
parser.add_argument('decode_header', type=Path)
parser.add_argument('--qemu', type=Path, required=True)
args = parser.parse_args()
source = args.decode_header.read_text()
signatures = [
    'static struct Opente3ClockObservation opente3_clock_observe(void)',
    'static int decoder_stc_freeze(uintptr_t channel,int frozen)',
    'int NEXUS_StcChannel_Freeze(uintptr_t channel,int frozen)',
    'int NEXUS_StcChannel_SetStc(uintptr_t channel,uint32_t value)',
    'void NEXUS_StcChannel_GetStc(uintptr_t channel,uint32_t *value)',
]
with tempfile.TemporaryDirectory(prefix='opente3-clock-integration-') as temporary:
    temporary = Path(temporary)
    unit, binary = temporary / 'integration.c', temporary / 'integration'
    unit.write_text(PREFIX + '\n'.join(function(source, signature) for signature in signatures) + SUFFIX)
    subprocess.run(['mips-linux-gnu-gcc', '-D_TIME_BITS=32', '-D_FILE_OFFSET_BITS=32',
                    '-mips32', '-mabi=32', '-mfp32', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-static', '-pthread', '-I', str(args.decode_header.parent), str(unit), '-o', str(binary)], check=True)
    subprocess.run([str(args.qemu), str(binary)], check=True)
