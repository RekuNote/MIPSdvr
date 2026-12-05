"""Execute production decoder inners/exports with a blocked host START.

Only live ownership, clock and host decoder boundaries are stubbed. The current
Start/Stop/control function bodies, including their lifetime guards and failure
cleanup, are extracted unchanged from the canonical nexus_decode.h. No running
firmware, host decoder, feeder, network or UI is used.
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
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
_Static_assert(sizeof(void*)==4,"Production MIPS o32 lifecycle fixture");
enum {video_decoder_handle=0x100,audio_decoder_handle=0x200,stc_handle=0x300,
      invalid_parameter=2,unsupported=8};
struct Playpump {uint32_t decoder_generation;};
static struct Playpump fixture_pump={1},*video_pump,*audio_pumps[2];
static uint32_t video_start_settings[11],media_audio_running[2],decoded_status[16];
static uint8_t video_trick_state[24];
static uint32_t legacy_stc_value[2],legacy_stc_decoded_at[2];
static uint8_t legacy_stc_frozen[2],legacy_stc_valid[2];
static pthread_t decoder_monitor;
static int decoder_monitor_stop,decoder_monitor_active;
static pthread_mutex_t decoder_lifecycle_lock=PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t fixture_lock=PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t fixture_wake=PTHREAD_COND_INITIALIZER;
static unsigned used[3],ready[3],op_count[18];
static int closed,close_count,video_enabled,block_start,start_blocked,allow_start;
static int fail_start,fail_trick,fail_ready,acquire_fails;
static unsigned sequence,ready_sequence,first_release_sequence;
static unsigned attempted,completed,retired_before_ready,control_before_ready;
struct Opente3ClockObservation {double monotonic_seconds;uint32_t pts45,generation;unsigned decoded_valid;};
static int opente3_nexus_clock_native(void){return 0;}
static int opente3_stc_clock_freeze(unsigned at,int frozen,struct Opente3ClockObservation o)
{(void)at;(void)frozen;(void)o;return 0;}
static struct Opente3ClockObservation opente3_clock_observe(void)
{return (struct Opente3ClockObservation){0};}
static void decoder_poll_status(void){}
static void *decoder_monitor_run(void *unused){(void)unused;return NULL;}
static void decoder_monitor_end(void)
{if(decoder_monitor_active){decoder_monitor_stop=1;assert(!pthread_join(decoder_monitor,NULL));decoder_monitor_active=0;}}
static struct Playpump *decoder_pid(uintptr_t channel,unsigned *pid)
{(void)channel;(void)pid;return NULL;}
static struct Playpump *opente3_live_decoder_acquire(uintptr_t channel,unsigned *pid,unsigned owner)
{
    if(acquire_fails)return NULL;
    assert(channel==0x2000+owner && owner<3);
    assert(!used[owner]);used[owner]=1;ready[owner]=0;closed=0;*pid=101+owner;
    return &fixture_pump;
}
static int opente3_live_decoder_started(unsigned owner,unsigned pid,unsigned codec)
{
    (void)codec;assert(used[owner] && pid==101+owner && !closed);
    if(fail_ready){fail_ready=0;return invalid_parameter;}
    ready[owner]=1;if(!owner)ready_sequence=++sequence;return 0;
}
static void opente3_live_decoder_release(unsigned owner)
{
    if(!used[owner])return;
    if(start_blocked && !allow_start)++retired_before_ready;
    if(!first_release_sequence)first_release_sequence=++sequence;
    used[owner]=ready[owner]=0;
    if(!used[0] && !used[1] && !used[2]){
        closed=1;++close_count;
        if(video_pump==&fixture_pump)video_pump=NULL;
        for(unsigned i=0;i<2;i++)if(audio_pumps[i]==&fixture_pump)audio_pumps[i]=NULL;
    }
}
static int decoder_send(struct Playpump *pump,unsigned operation,const void *data,unsigned size,int reply)
{
    (void)reply;assert(pump==&fixture_pump);
    pthread_mutex_lock(&fixture_lock);assert(!closed);++op_count[operation];
    if(operation==3){
        assert(size==8);
        if(block_start){
            start_blocked=1;pthread_cond_broadcast(&fixture_wake);
            while(!allow_start)pthread_cond_wait(&fixture_wake,&fixture_lock);
        }
        video_enabled=1;
        if(fail_start){fail_start=0;pthread_mutex_unlock(&fixture_lock);return 1;}
    }else if(operation==4){video_enabled=0;}
    else if(operation==5 || operation==11 || operation==12){
        if(start_blocked && !allow_start)++control_before_ready;
    }else if(operation==14){
        assert(data && size==24);
        if(fail_trick){fail_trick=0;pthread_mutex_unlock(&fixture_lock);return 1;}
    }
    pthread_mutex_unlock(&fixture_lock);return 0;
}
'''

SUFFIX = r'''
static const uint32_t video_settings[]={0x2000,2,0,0,0,0,0,0,0,0,0};
static const uint32_t audio_settings[]={0x2001,7,0,0,0};
static const uint32_t trick_settings[]={0,1000,0,0,0,0};
static void reset(void)
{
    decoder_monitor_end();
    memset(used,0,sizeof used);memset(ready,0,sizeof ready);memset(op_count,0,sizeof op_count);
    memset(audio_pumps,0,sizeof audio_pumps);memset(media_audio_running,0,sizeof media_audio_running);
    memset(decoded_status,0,sizeof decoded_status);memset(video_trick_state,0,sizeof video_trick_state);
    video_pump=NULL;closed=close_count=video_enabled=block_start=start_blocked=allow_start=0;
    fail_start=fail_trick=fail_ready=acquire_fails=0;sequence=ready_sequence=first_release_sequence=0;
    attempted=completed=retired_before_ready=control_before_ready=0;
}
static void wait_count(unsigned *value,unsigned minimum)
{
    struct timespec until;assert(!clock_gettime(CLOCK_REALTIME,&until));until.tv_sec+=5;
    pthread_mutex_lock(&fixture_lock);
    while(*value<minimum){int error=pthread_cond_timedwait(&fixture_wake,&fixture_lock,&until);assert(!error);}
    pthread_mutex_unlock(&fixture_lock);
}
static void wait_start(void)
{
    struct timespec until;assert(!clock_gettime(CLOCK_REALTIME,&until));until.tv_sec+=5;
    pthread_mutex_lock(&fixture_lock);
    while(!start_blocked){int error=pthread_cond_timedwait(&fixture_wake,&fixture_lock,&until);assert(!error);}
    pthread_mutex_unlock(&fixture_lock);
}
static void allow(void)
{
    pthread_mutex_lock(&fixture_lock);allow_start=1;pthread_cond_broadcast(&fixture_wake);pthread_mutex_unlock(&fixture_lock);
}
static void assert_waiting(unsigned expected)
{
    wait_count(&attempted,expected);
    struct timespec delay={0,80000000};nanosleep(&delay,NULL);
    pthread_mutex_lock(&fixture_lock);
    assert(!completed && !close_count && !retired_before_ready && !control_before_ready);
    assert(op_count[3]==1 && op_count[4]==0 && op_count[5]==0 && op_count[11]==0 && op_count[12]==0 && op_count[14]==0);
    pthread_mutex_unlock(&fixture_lock);
}
static void *start_video(void *unused)
{(void)unused;assert(!NEXUS_VideoDecoder_Start(video_decoder_handle,video_settings));return NULL;}
static void *contender(void *argument)
{
    uintptr_t action=(uintptr_t)argument;
    pthread_mutex_lock(&fixture_lock);++attempted;pthread_cond_broadcast(&fixture_wake);pthread_mutex_unlock(&fixture_lock);
    switch(action){
    case 0:NEXUS_VideoDecoder_Stop(video_decoder_handle);break;
    case 1:NEXUS_AudioDecoder_Stop(audio_decoder_handle);break;
    case 2:assert(!NEXUS_StcChannel_Freeze(stc_handle,1));break;
    case 3:assert(!NEXUS_VideoDecoder_SetTrickState(video_decoder_handle,trick_settings));break;
    case 4:assert(!NEXUS_AudioDecoder_Advance(audio_decoder_handle,45000));break;
    case 5:assert(!NEXUS_VideoDecoder_FrameAdvance(video_decoder_handle));break;
    case 6:assert(!NEXUS_AudioDecoder_Start(audio_decoder_handle,audio_settings));break;
    default:assert(0);
    }
    pthread_mutex_lock(&fixture_lock);++completed;pthread_cond_broadcast(&fixture_wake);pthread_mutex_unlock(&fixture_lock);
    return NULL;
}
int main(void)
{
    pthread_t starter,workers[4];
    reset();assert(!NEXUS_AudioDecoder_Start(audio_decoder_handle,audio_settings));
    block_start=1;assert(!pthread_create(&starter,NULL,start_video,NULL));wait_start();
    for(uintptr_t i=0;i<2;i++)assert(!pthread_create(&workers[i],NULL,contender,(void*)i));
    assert_waiting(2);allow();assert(!pthread_join(starter,NULL));
    for(unsigned i=0;i<2;i++)assert(!pthread_join(workers[i],NULL));
    assert(completed==2 && ready_sequence && first_release_sequence>ready_sequence && close_count==1);
    assert(!retired_before_ready && !video_pump && !audio_pumps[0]);
    puts("PASS actual Video/Audio Stop cannot retire a pump while production Video Start awaits host START");

    reset();assert(!NEXUS_AudioDecoder_Start(audio_decoder_handle,audio_settings));
    block_start=1;assert(!pthread_create(&starter,NULL,start_video,NULL));wait_start();
    for(uintptr_t i=0;i<4;i++)assert(!pthread_create(&workers[i],NULL,contender,(void*)(i+2)));
    assert_waiting(4);allow();assert(!pthread_join(starter,NULL));
    for(unsigned i=0;i<4;i++)assert(!pthread_join(workers[i],NULL));
    assert(completed==4 && ready[0] && ready[1] && !close_count && !control_before_ready);
    assert(op_count[5]==1 && op_count[11]==1 && op_count[12]==1 && op_count[14]==2);
    NEXUS_VideoDecoder_Stop(video_decoder_handle);NEXUS_AudioDecoder_Stop(audio_decoder_handle);
    puts("PASS actual Freeze/Trick/AudioAdvance/FrameAdvance wait until START config and ready complete");

    reset();block_start=1;assert(!pthread_create(&starter,NULL,start_video,NULL));wait_start();
    assert(!pthread_create(&workers[0],NULL,contender,(void*)6));assert_waiting(1);allow();
    assert(!pthread_join(starter,NULL));assert(!pthread_join(workers[0],NULL));
    assert(ready[0] && ready[1] && !close_count);
    NEXUS_AudioDecoder_Stop(audio_decoder_handle);NEXUS_VideoDecoder_Stop(video_decoder_handle);
    puts("PASS actual Audio Start cannot replace shared ownership during pending Video Start");

    reset();assert(!NEXUS_AudioDecoder_Start(audio_decoder_handle,audio_settings));fail_start=1;
    assert(NEXUS_VideoDecoder_Start(video_decoder_handle,video_settings)==unsupported);
    assert(!video_enabled && !used[0] && used[1] && !ready[0] && !close_count && op_count[4]==1);
    assert(!NEXUS_VideoDecoder_Start(video_decoder_handle,video_settings));
    NEXUS_VideoDecoder_Stop(video_decoder_handle);NEXUS_AudioDecoder_Stop(audio_decoder_handle);
    puts("PASS actual START applied with lost acknowledgement disables video and releases only failed owner");

    reset();assert(!NEXUS_AudioDecoder_Start(audio_decoder_handle,audio_settings));fail_trick=1;
    assert(NEXUS_VideoDecoder_Start(video_decoder_handle,video_settings)==unsupported);
    assert(!video_enabled && !video_pump && !used[0] && used[1] && !close_count);
    fail_ready=1;assert(NEXUS_VideoDecoder_Start(video_decoder_handle,video_settings)==unsupported);
    assert(!video_enabled && !video_pump && !used[0] && used[1] && !close_count);
    assert(!NEXUS_VideoDecoder_Start(video_decoder_handle,video_settings));
    NEXUS_VideoDecoder_Stop(video_decoder_handle);NEXUS_AudioDecoder_Stop(audio_decoder_handle);
    puts("PASS actual trick-send/ready-validation failures clean up and unlock for the next Start");

    reset();
    assert(NEXUS_VideoDecoder_Start(0,video_settings)==invalid_parameter);
    assert(NEXUS_VideoDecoder_Start(video_decoder_handle,NULL)==invalid_parameter);
    assert(NEXUS_AudioDecoder_Start(0,audio_settings)==invalid_parameter);
    assert(NEXUS_AudioDecoder_Start(audio_decoder_handle,NULL)==invalid_parameter);
    NEXUS_VideoDecoder_Stop(0);NEXUS_AudioDecoder_Stop(0);
    assert(NEXUS_StcChannel_Freeze(0,0)==invalid_parameter);
    assert(NEXUS_VideoDecoder_SetTrickState(0,trick_settings)==invalid_parameter);
    assert(NEXUS_AudioDecoder_Advance(0,0)==invalid_parameter);
    assert(NEXUS_VideoDecoder_FrameAdvance(0)==invalid_parameter);
    acquire_fails=1;assert(NEXUS_VideoDecoder_Start(video_decoder_handle,video_settings)==invalid_parameter);
    assert(NEXUS_AudioDecoder_Start(audio_decoder_handle,audio_settings)==invalid_parameter);acquire_fails=0;
    assert(!NEXUS_VideoDecoder_Start(video_decoder_handle,video_settings));NEXUS_VideoDecoder_Stop(video_decoder_handle);
    assert(close_count==1);
    puts("PASS invalid handles/nulls/acquire failures release the actual export guards");
    return 0;
}
'''

parser = argparse.ArgumentParser()
parser.add_argument('decode_header', type=Path)
parser.add_argument('--qemu', type=Path, required=True)
args = parser.parse_args()
source = args.decode_header.read_text()
signatures = [
    'static int decoder_trick(struct Playpump *pump)',
    'static int decoder_video_start(uintptr_t decoder,const uint32_t *settings)',
    'int NEXUS_VideoDecoder_Start(uintptr_t decoder,const uint32_t *settings)',
    'static void decoder_video_stop(uintptr_t decoder)',
    'void NEXUS_VideoDecoder_Stop(uintptr_t decoder)',
    'static int decoder_audio_start(uintptr_t decoder,const uint32_t *settings)',
    'int NEXUS_AudioDecoder_Start(uintptr_t decoder,const uint32_t *settings)',
    'static void decoder_audio_stop(uintptr_t decoder)',
    'void NEXUS_AudioDecoder_Stop(uintptr_t decoder)',
    'static int decoder_audio_advance(uintptr_t decoder,uint32_t pts45k)',
    'int NEXUS_AudioDecoder_Advance(uintptr_t decoder,uint32_t pts45k)',
    'static int decoder_video_frame_advance(uintptr_t decoder)',
    'int NEXUS_VideoDecoder_FrameAdvance(uintptr_t decoder)',
    'static int decoder_stc_freeze(uintptr_t channel,int frozen)',
    'int NEXUS_StcChannel_Freeze(uintptr_t channel,int frozen)',
    'static int decoder_video_trick_state(uintptr_t decoder,const void *settings)',
    'int NEXUS_VideoDecoder_SetTrickState(uintptr_t decoder,const void *settings)',
]
with tempfile.TemporaryDirectory(prefix='opente3-decoder-lifecycle-') as temporary:
    temporary = Path(temporary)
    unit, binary = temporary / 'lifecycle.c', temporary / 'lifecycle'
    unit.write_text(PREFIX + '\n'.join(function(source, signature) for signature in signatures) + SUFFIX)
    subprocess.run(['mips-linux-gnu-gcc', '-D_TIME_BITS=32', '-D_FILE_OFFSET_BITS=32',
                    '-mips32', '-mabi=32', '-mfp32', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-static', '-pthread', str(unit), '-o', str(binary)], check=True)
    subprocess.run([str(args.qemu), str(binary)], check=True, timeout=30)
