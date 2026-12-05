"""Run actual production server-dispatch and feature hooks in a MIPS o32 fixture."""
import argparse
from pathlib import Path
import subprocess
import tempfile

from importlib.util import module_from_spec, spec_from_file_location

spec = spec_from_file_location('native_route_fixture', Path(__file__).with_name('test-native-live-route.py'))
route = module_from_spec(spec)
spec.loader.exec_module(route)

PREFIX = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
_Static_assert(sizeof(void*)==4,"Exercise original Premiere o32 offsets");
static uintptr_t fixture_caller=0x1fc9330;
#define __builtin_return_address(level) ((void*)fixture_caller)
static int authorized=1,native_experiment_marker=1,live_metadata_ready=1;
static int recent_available=1,first_available=1,recent_calls,first_calls,map_calls;
static __thread int live_tune_native,live_player_native;
static __thread char live_tune_identity[33];
static __thread const void *live_tune_call_sign;
static __thread unsigned live_tune_major,live_tune_minor;
static void *live_controller,*live_channel;
static void sync_live_metadata(void) {abort();}
static int live_transport_active(void) {return 0;}
static unsigned char base_enabled(unsigned feature) {(void)feature;return 1;}
static void *firmware_symbol(const char *library,const char *name) {
 (void)library;assert(strstr(name,"FEnabled"));return base_enabled;
}
static int fixture_access(const char *path,int mode) {
 assert(mode==F_OK);
 if(!strcmp(path,"/run/opente3-native-live-experiment"))return native_experiment_marker?0:-1;
 assert(!strcmp(path,"/run/opente3-jellyfin-live-tv-authorized"));return authorized?0:-1;
}
#define access fixture_access
static unsigned long kind(const void *value) {return *(const unsigned long*)value;}
static int channel_identity(unsigned major,unsigned minor,char identity[33]) {
 ++map_calls;
 if(!((major==42 && (minor==0 || minor==2)) || (major==50 && minor==0)))return 0;
 memset(identity,'a',32);identity[32]=0;return 1;
}
static int recent_live_channel(unsigned *major,unsigned *minor,char identity[33]) {
 ++recent_calls;if(!recent_available)return 0;*major=42;*minor=0;
 memset(identity,'a',32);identity[32]=0;return 1;
}
static int first_live_channel(unsigned *major,unsigned *minor,char identity[33]) {
 ++first_calls;if(!first_available)return 0;*major=50;*minor=0;
 memset(identity,'b',32);identity[32]=0;return 1;
}
static void dispatch_live_player_event(void*,void*,unsigned long (*)(const void*));
static void (*original_player_event)(void*,void*);
static int event_calls,observed[8],features[8],nested_mode,nested_restored;
static unsigned char session[80],request[80],channel[128],nested_request[80];
static void event(void *owner,void *value) {
 assert(owner==session);assert(value==request || value==nested_request || value==NULL);
 int at=event_calls++;assert(at<8);observed[at]=live_player_native;
 features[at]=live_transport_feature(398);
 if(nested_mode) {
  int saved=live_player_native,mode=nested_mode;nested_mode=0;
  memset(nested_request,0,sizeof nested_request);
  *(unsigned long*)nested_request=mode==1?0x2a305:0x17011;
  dispatch_live_player_event(session,nested_request,kind);
  assert(live_player_native==saved);nested_restored=1;
 }
}
static void reset(void) {
 authorized=native_experiment_marker=live_metadata_ready=recent_available=first_available=1;
 recent_calls=first_calls=map_calls=event_calls=nested_mode=nested_restored=0;
 live_player_native=live_tune_native=0;fixture_caller=0x1fc9330;
 memset(request,0,sizeof request);memset(channel,0,sizeof channel);
 *(unsigned long*)request=0x17011;*(unsigned long*)channel=0x280a0;
 channel[56]=1;*(uint32_t*)(channel+60)=42;*(void**)(request+20)=channel;
 original_player_event=event;setenv("OPENTE3_NATIVE_TUNERS","1",1);
}
'''

SUFFIX = r'''
int main(void) {
 const char *flags[]={"1","0","true","01","",NULL};
 for(int marker=0;marker<=1;marker++)for(unsigned i=0;i<sizeof flags/sizeof flags[0];i++) {
  reset();native_experiment_marker=marker;
  if(flags[i])setenv("OPENTE3_NATIVE_TUNERS",flags[i],1);else unsetenv("OPENTE3_NATIVE_TUNERS");
  int native=marker && i==0;live_player_native=7;
  dispatch_live_player_event(session,request,kind);
  assert(event_calls==1 && observed[0]==native && features[0]==!native && live_player_native==7);
 }
 puts("PASS actual server dispatch requires exact native flag and marker; previous TLS restored");
 reset();authorized=0;dispatch_live_player_event(session,request,kind);
 assert(observed[0]==0 && features[0]==1 && map_calls==0);
 reset();live_metadata_ready=0;dispatch_live_player_event(session,request,kind);
 assert(observed[0]==0 && map_calls==0);
 reset();dispatch_live_player_event(session,NULL,kind);assert(observed[0]==0 && map_calls==0);
 reset();dispatch_live_player_event(session,request,NULL);assert(observed[0]==0 && map_calls==0);
 reset();*(unsigned long*)channel=0;dispatch_live_player_event(session,request,kind);
 assert(observed[0]==0 && map_calls==0);
 reset();channel[56]=0;dispatch_live_player_event(session,request,kind);
 assert(observed[0]==0 && map_calls==0);
 reset();*(uint32_t*)(channel+60)=999;dispatch_live_player_event(session,request,kind);
 assert(observed[0]==0 && map_calls==1);
 reset();*(uint32_t*)(channel+60)=42|(2u<<16)|0x80000000u;
 dispatch_live_player_event(session,request,kind);assert(observed[0]==1 && map_calls==1);
 puts("PASS authorization, version, kind, nullable argument and mapped major/minor guards");
 reset();*(void**)(request+20)=NULL;dispatch_live_player_event(session,request,kind);
 assert(observed[0]==1 && recent_calls==1 && first_calls==0);
 reset();*(void**)(request+20)=NULL;recent_available=0;
 dispatch_live_player_event(session,request,kind);
 assert(observed[0]==1 && recent_calls==1 && first_calls==1);
 reset();*(void**)(request+20)=NULL;recent_available=first_available=0;
 dispatch_live_player_event(session,request,kind);
 assert(observed[0]==0 && recent_calls==1 && first_calls==1);
 puts("PASS nullable PlayLive uses recent channel then first channel and refuses absent maps");
 const unsigned long other[]={0x17001,0x17002,0x17004,0x17019,0x29f49,0x29f83,0x2a1bf,0x2a305};
 for(unsigned i=0;i<sizeof other/sizeof other[0];i++) {
  reset();*(unsigned long*)request=other[i];dispatch_live_player_event(session,request,kind);
  assert(observed[0]==0 && features[0]==1 && map_calls==0 && recent_calls==0 && first_calls==0);
 }
 reset();nested_mode=1;dispatch_live_player_event(session,request,kind);
 assert(event_calls==2 && observed[0]==1 && observed[1]==0 && features[0]==0 && features[1]==1);
 assert(nested_restored && live_player_native==0);
 reset();*(unsigned long*)request=0x2a305;nested_mode=2;
 dispatch_live_player_event(session,request,kind);
 assert(event_calls==2 && observed[0]==0 && observed[1]==1 && features[0]==1 && features[1]==0);
 assert(nested_restored && live_player_native==0);
 puts("PASS non-live source routes untouched and nested native/non-native dispatch restores its enclosing TLS");
 reset();live_player_native=1;
 fixture_caller=0x1fc9330;assert(live_transport_feature(398)==0 && live_transport_feature(399)==1);
 fixture_caller=0x1fcb23c;assert(live_transport_feature(398)==1);
 fixture_caller=0x1fc5160;assert(live_transport_feature(398)==1);
 live_tune_native=1;assert(live_transport_feature(398)==0);
 live_player_native=0;fixture_caller=0x1fc9330;assert(live_transport_feature(398)==1);
 fixture_caller=0x123456;live_player_native=1;assert(live_transport_feature(398)==1);
 puts("PASS feature398 native PlayLive suppression is limited to the exact server caller; tune/control/other feature scopes retained");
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
        'static int native_live_player_request(void *request,unsigned long (*kind)(const void*))',
        'static void dispatch_live_player_event(void *session,void *request,unsigned long (*kind)(const void*))',
    ]
    # The event callback invokes the extracted feature hook before its definition.
    prefix = PREFIX.replace('static void event(void *owner,void *value) {',
                            'unsigned char live_transport_feature(unsigned);\nstatic void event(void *owner,void *value) {')
    with tempfile.TemporaryDirectory(prefix='opente3-native-live-server-') as folder:
        folder = Path(folder)
        unit, binary = folder / 'test.c', folder / 'test'
        unit.write_text(prefix + '\n'.join(route.function(source, item) for item in signatures) + SUFFIX)
        subprocess.run(['mips-linux-gnu-gcc', '-mips32', '-mabi=32', '-mfp32', '-O2', '-Wall',
                        '-Wextra', '-Werror', '-static', str(unit), '-o', str(binary)], check=True)
        subprocess.run([str(args.qemu.resolve(strict=True)), str(binary)], check=True)


if __name__ == '__main__':
    main()
