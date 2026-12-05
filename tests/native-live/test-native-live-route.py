"""Run the actual production route functions in a mocked MIPS o32 process.

Only firmware/OS boundaries are stubbed. Function bodies are extracted from
the requested jellyfin_media.c, so reverting either route fix fails this test.
The static fixture never opens a database, talks to the runtime, or changes UI.
"""
import argparse
from pathlib import Path
import subprocess
import tempfile


def function(source, signature):
    start = source.index(signature + '\n{')
    at = source.index('{', start)
    depth = 1
    end = at + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


PREFIX = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
_Static_assert(sizeof(void*)==4,"Exercise the production o32 object offsets");
static uintptr_t fixture_caller=0x1fc5160;
#define __builtin_return_address(level) ((void*)fixture_caller)
static int authorized=1, guide=1, live_screen=0, blocked=0, next_available=1;
static int native_experiment_marker;
static int tune_calls, play_calls, creates, uri_assigns, releases, remembered;
static int observed_native, observed_ip_context, observed_feature, nested;
static unsigned long played_kind;
static void *played_request;
static unsigned char channel[128], replacement_channel[128], controller[1024], guts[32], created[400];
static void (*original_tune)(void*,void*);
static void *live_controller,*live_channel;
static int live_metadata_ready=1;
static __thread char live_tune_identity[33];
static __thread const void *live_tune_call_sign;
static __thread unsigned live_tune_major,live_tune_minor;
static __thread int live_tune_native;
static __thread int live_player_native;
static unsigned char live_transport_feature(unsigned);
static void sync_live_metadata(void) { abort(); }
static int live_transport_active(void) { return 0; }
static unsigned long kind(const void *value) { return *(const unsigned long*)value; }
static unsigned char enabled(unsigned feature) { (void)feature;return 1; }
static unsigned char in_guide(void) { return guide; }
static unsigned char in_live(void) { return live_screen; }
static void release(void *value) { (void)value;++releases; }
static void get_guts(void **value) { *value=guts; }
static void get_controller(void **value,void *owner) { assert(owner==guts);*value=controller; }
static void create(void **value,void *pool,unsigned long type) {
    (void)pool;++creates;memset(created,0,sizeof created);*(unsigned long*)created=type;*value=created;
}
static void assign(void *target,const char *text) {
    assert(target==created+16);assert(strstr(text,"/live/")==NULL);
    assert(strstr(text,"%2Flive%2F") && strstr(text,"duration=0"));++uri_assigns;
}
static unsigned long play(void *client,void *request) {
    (void)client;++play_calls;played_request=request;played_kind=kind(request);return 0x1234;
}
static void *firmware_symbol(const char *library,const char *name) {
    (void)library;
    if(strstr(name,"IdlStructId"))return kind;
    if(strstr(name,"DownRef"))return release;
    if(strstr(name,"FEnabled"))return enabled;
    if(strstr(name,"6Create"))return create;
    if(strstr(name,"aSEPKc"))return assign;
    abort();
}
static void *fixture_dlsym(void *handle,const char *name) {
    (void)handle;
    if(strstr(name,"9PlayVideo"))return play;
    if(strstr(name,"FInGuideScreen"))return in_guide;
    if(strstr(name,"FInLiveTvScreen"))return in_live;
    if(strstr(name,"11TvVideoGuts3Get"))return get_guts;
    if(strstr(name,"GetPlaybackController"))return get_controller;
    if(strstr(name,"DownRef"))return release;
    abort();
}
static int fixture_access(const char *path,int mode) {
    if(!strcmp(path,"/run/opente3-native-live-experiment")) {
        assert(mode==F_OK);return native_experiment_marker?0:-1;
    }
    (void)mode;assert(!strcmp(path,"/run/opente3-jellyfin-live-tv-authorized"));return authorized?0:-1;
}
static FILE *fixture_fopen(const char *path,const char *mode) {
    (void)mode;assert(!strcmp(path,"/run/opente3-live-resource"));return NULL;
}
static int fixture_unlink(const char *path) { assert(!strcmp(path,"/run/opente3-vod-active"));return 0; }
#define dlsym fixture_dlsym
#define dlopen(path,flags) ((void*)1)
#define access fixture_access
#define fopen fixture_fopen
#define unlink fixture_unlink
static int channel_identity(unsigned major,unsigned minor,char identity[33]) {
    if(minor || (major!=42 && major!=50))return 0;
    memset(identity,major==42?'a':'b',32);identity[32]=0;return 1;
}
static int channel_unavailable(unsigned major,unsigned minor) { (void)major;(void)minor;return blocked; }
static int next_live_channel(unsigned *major,unsigned *minor,char identity[33]) {
    if(!next_available)return 0;
    *major=50;*minor=0;return channel_identity(*major,*minor,identity);
}
static void *read_native_channel(void *pool,unsigned major,unsigned minor) {
    (void)pool;assert(major==50 && minor==0);return replacement_channel;
}
static void remember_live_channel(unsigned major,unsigned minor,const char *identity) {
    assert((major==42 || major==50) && minor==0 && strlen(identity)==32);++remembered;
}
static int recent_live_channel(unsigned *major,unsigned *minor,char identity[33]) {
    *major=42;*minor=0;return channel_identity(*major,*minor,identity);
}
static int first_live_channel(unsigned *major,unsigned *minor,char identity[33]) {
    return recent_live_channel(major,minor,identity);
}
typedef unsigned long (*Play)(void*,void*);
static unsigned long jellyfin_vod_request(void *client,void *request,Play original,
                                        unsigned long (*id)(const void*),int *handled) {
    (void)client;(void)request;(void)original;(void)id;*handled=1;return 0xdead;
}
static unsigned long jellyfin_recording_request(void *client,void *request,Play original,int *handled) {
    (void)client;(void)request;(void)original;*handled=1;return 0xbeef;
}
'''

SUFFIX = r'''
static void tune(void *session,void *request) {
    (void)session;(void)request;++tune_calls;
    observed_native=live_tune_native;
    observed_ip_context=live_tune_identity[0]!=0 && live_tune_call_sign!=NULL;
    observed_feature=live_transport_feature(398);
    assert(live_transport_feature(399)==1);
    if(nested) { nested=0;translated_tune(session,request);assert(live_tune_native==1); }
}
static void reset(void) {
    tune_calls=play_calls=creates=uri_assigns=releases=remembered=0;
    observed_native=observed_ip_context=observed_feature=-1;played_request=NULL;played_kind=0;
    authorized=guide=next_available=1;live_screen=blocked=nested=0;
    live_tune_native=0;fixture_caller=0x1fc5160;
    memset(channel,0,sizeof channel);memset(replacement_channel,0,sizeof replacement_channel);
    *(unsigned long*)channel=*(unsigned long*)replacement_channel=0x280a0;
    channel[56]=replacement_channel[56]=1;
    *(uint32_t*)(channel+60)=42;*(uint32_t*)(replacement_channel+60)=50;
    original_tune=tune;
}
int main(void) {
    unsigned char request[96]={0},client[32]={0};
    setenv("OPENTE3_LINUX_USER","1",1);
    const char *flags[]={"1","0","true","01","",NULL};
    for(int marker=0;marker<=1;marker++)for(unsigned i=0;i<sizeof flags/sizeof flags[0];i++) {
        reset();if(flags[i])setenv("OPENTE3_NATIVE_TUNERS",flags[i],1);else unsetenv("OPENTE3_NATIVE_TUNERS");
        native_experiment_marker=marker;
        const int native=marker && i==0;
        assert(native_live_tuners_enabled()==native);
        *(unsigned long*)request=170238;*(void**)(request+40)=channel;
        translated_tune(NULL,request);
        assert(tune_calls==1 && remembered==1);
        assert(observed_native==native && observed_feature==!native && observed_ip_context==!native);
        assert(!live_tune_native && !live_tune_identity[0] && !live_tune_call_sign);
        *(unsigned long*)request=0x17011;*(void**)(request+20)=channel;
        assert(opente3_play_video(client,request)==0x1234);
        assert(play_calls==1 && remembered==2);
        assert(played_kind==(native?0x17011:0x2a305));
        assert((played_request==request)==native);
        assert(creates==!native && uri_assigns==!native);
    }
    puts("PASS native route requires exact flag=1 plus experiment marker; absent marker and invalid flags retain IP route");
    reset();setenv("OPENTE3_NATIVE_TUNERS","1",1);native_experiment_marker=0;
    *(unsigned long*)request=170238;*(void**)(request+40)=channel;
    translated_tune(NULL,request);assert(observed_native==0 && observed_ip_context==1);
    native_experiment_marker=1;
    translated_tune(NULL,request);assert(observed_native==1 && observed_ip_context==0);
    native_experiment_marker=0;
    translated_tune(NULL,request);assert(observed_native==0 && observed_ip_context==1);
    assert(tune_calls==3 && remembered==3 && !live_tune_native);
    *(unsigned long*)request=0x17011;*(void**)(request+20)=channel;
    assert(opente3_play_video(client,request)==0x1234 && played_kind==0x2a305 && creates==1);
    native_experiment_marker=1;
    assert(opente3_play_video(client,request)==0x1234 && played_request==request && played_kind==0x17011 && creates==1);
    native_experiment_marker=0;
    assert(opente3_play_video(client,request)==0x1234 && played_kind==0x2a305 && creates==2);
    assert(play_calls==3 && remembered==6 && uri_assigns==2);
    puts("PASS marker addition/removal changes the next tune and play route in the same process without changing DVR flag");
    native_experiment_marker=1;
    reset();setenv("OPENTE3_NATIVE_TUNERS","1",1);
    *(unsigned long*)request=170238;*(void**)(request+40)=channel;nested=1;
    translated_tune(NULL,request);assert(tune_calls==2 && !live_tune_native);
    live_tune_native=1;fixture_caller=0x123456;assert(live_transport_feature(398)==1);
    fixture_caller=0x1fc5160;assert(live_transport_feature(398)==0);
    live_tune_native=0;assert(live_transport_feature(398)==1);
    puts("PASS feature398 suppression scoped to exact caller, active native tune and nested return");
    reset();blocked=1;*(unsigned long*)request=170238;*(void**)(request+40)=channel;
    translated_tune(NULL,request);assert(tune_calls==1 && remembered==1 && releases==1);
    assert(*(void**)(request+40)==replacement_channel && observed_native==1);
    reset();blocked=1;next_available=0;*(void**)(request+40)=channel;
    translated_tune(NULL,request);assert(tune_calls==0 && remembered==0);
    reset();authorized=0;translated_tune(NULL,request);assert(tune_calls==1 && observed_native==0);
    reset();live_metadata_ready=0;translated_tune(NULL,request);assert(tune_calls==1 && observed_native==0);
    live_metadata_ready=1;
    reset();*(uint32_t*)(channel+60)=999;translated_tune(NULL,request);
    assert(tune_calls==1 && observed_native==0 && remembered==0);
    puts("PASS unavailable redirect/block and authorization fallback preserved");
    reset();*(unsigned long*)request=172479;
    assert(opente3_play_video(client,request)==0x1234 && played_request==request && creates==0 && remembered==1);
    reset();guide=0;live_screen=1;
    assert(opente3_play_video(client,request)==0x1234 && played_request==request && creates==0 && remembered==1);
    reset();guide=0;
    assert(opente3_play_video(client,request)==0x1234 && played_request==request && creates==0 && remembered==0);
    reset();setenv("OPENTE3_NATIVE_TUNERS","0",1);
    assert(opente3_play_video(client,request)==0x1234 && played_kind==0x2a305 && creates==1 && remembered==1);
    setenv("OPENTE3_NATIVE_TUNERS","1",1);
    reset();*(unsigned long*)request=0x29f83;
    assert(opente3_play_video(client,request)==0xdead && play_calls==0 && remembered==0);
    *(unsigned long*)request=0x17019;
    assert(opente3_play_video(client,request)==0xbeef && play_calls==0 && remembered==0);
    puts("PASS Guide/fullscreen PlayCurrent native delegation; OnDemand, VOD and recording dispatch preserved");
    return 0;
}
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('--qemu', type=Path, required=True)
    args = parser.parse_args()
    source = args.source.read_text()
    signatures = [
        'static int native_live_tuners_enabled(void)',
        'unsigned char live_transport_feature(unsigned feature)',
        'static void translated_tune(void *session,void *request)',
        'unsigned long opente3_play_video(void *client,void *request)',
    ]
    with tempfile.TemporaryDirectory(prefix='opente3-native-live-fixture-') as folder:
        folder = Path(folder)
        unit = folder / 'route.c'
        binary = folder / 'route'
        unit.write_text(PREFIX + '\n'.join(function(source, item) for item in signatures) + SUFFIX)
        subprocess.run(['mips-linux-gnu-gcc', '-mips32', '-mabi=32', '-mfp32', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-static', str(unit), '-o', str(binary)], check=True)
        subprocess.run([str(args.qemu), str(binary)], check=True)


if __name__ == '__main__':
    main()
