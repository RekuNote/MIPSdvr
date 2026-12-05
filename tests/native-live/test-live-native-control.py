"""Compile the production native-control helper as MIPS o32 and run via QEMU.

Only original firmware call boundaries are mocked. No runtime/database access.
"""
import argparse
from pathlib import Path
import subprocess
import tempfile

HARNESS = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "live_native_control.h"
_Static_assert(sizeof(void*)==4,"Exercise Premiere o32 pointer offsets");
static uint8_t session[80],proxy[80],guts[80],output[96],request[80];
static unsigned long request_type;
static int kind_calls,gets,releases,performs,refs,has_output;
static unsigned long kind(const void *value) {
 assert(value==request);++kind_calls;return request_type;
}
static void get_output(void **value,void *owner,void *selected) {
 assert(owner==guts && selected==proxy);++gets;
 *value=has_output?output:NULL;if(*value)++refs;
}
static void release(void *value) {
 assert(value==output && refs==1);--refs;++releases;
}
static void perform(void *selected,void *event) {
 assert(selected==proxy && event==request && refs==0);++performs;
}
static const struct LiveNativeControlOps ops={kind,get_output,release,perform};
static void put_pointer(uint8_t *target,void *value) {memcpy(target,&value,sizeof value);}
static void put_word(uint8_t *target,uint32_t value) {memcpy(target,&value,sizeof value);}
static void reset(void) {
 memset(session,0xa1,sizeof session);memset(proxy,0xb2,sizeof proxy);
 memset(guts,0xc3,sizeof guts);memset(output,0xd4,sizeof output);
 memset(request,0xe5,sizeof request);
 put_pointer(session+40,proxy);put_pointer(proxy+12,guts);
 put_word(proxy+28,2);put_word(output+64,1);
 request_type=0x17002;kind_calls=gets=releases=performs=refs=0;has_output=1;
}
static int dispatch(int experiment,int authorized) {
 uint8_t before_session[sizeof session],before_proxy[sizeof proxy];
 uint8_t before_output[sizeof output],before_request[sizeof request];
 memcpy(before_session,session,sizeof session);memcpy(before_proxy,proxy,sizeof proxy);
 memcpy(before_output,output,sizeof output);memcpy(before_request,request,sizeof request);
 int result=live_native_control(session,request,experiment,authorized,&ops);
 assert(!memcmp(before_session,session,sizeof session));assert(!memcmp(before_proxy,proxy,sizeof proxy));
 assert(!memcmp(before_output,output,sizeof output));assert(!memcmp(before_request,request,sizeof request));
 assert(refs==0);return result;
}
int main(void) {
 const unsigned long controls[]={0x17001,0x17002,0x17003,0x17004,0x29f49};
 for(unsigned i=0;i<sizeof controls/sizeof controls[0];i++) {
  reset();request_type=controls[i];assert(dispatch(1,1)==1);
  assert(kind_calls==1 && gets==1 && releases==1 && performs==1);
 }
 puts("PASS native LIVE_TV controls reach the original WatchProxy exactly once; fields unchanged and output ref released");
 const uint32_t other_types[]={0,2,3,4,5,6,7,8};
 for(unsigned i=0;i<sizeof other_types/sizeof other_types[0];i++) {
  reset();put_word(output+64,other_types[i]);assert(dispatch(1,1)==0);
  assert(gets==1 && releases==1 && performs==0);
 }
 puts("PASS stale reason2 WatchProxy with actual IP_STREAM or saved-recording output is not intercepted");
 const unsigned long noncontrols[]={0,0x17000,0x17005,0x17011,0x17019,0x29f48,0x29f4a,0x29f83,0x2a1bf,0x2a305};
 for(unsigned i=0;i<sizeof noncontrols/sizeof noncontrols[0];i++) {
  reset();request_type=noncontrols[i];assert(dispatch(1,1)==0);
  assert(kind_calls==1 && gets==0 && releases==0 && performs==0);
 }
 reset();assert(dispatch(0,1)==0 && kind_calls==0 && gets==0 && performs==0);
 reset();assert(dispatch(1,0)==0 && kind_calls==0 && gets==0 && performs==0);
 puts("PASS experiment/authorization and exact control-kind guards preserve other routes");
 const uint32_t other_reasons[]={0,1,3,4,5,6,8,75};
 for(unsigned i=0;i<sizeof other_reasons/sizeof other_reasons[0];i++) {
  reset();put_word(proxy+28,other_reasons[i]);assert(dispatch(1,1)==0 && gets==0 && performs==0);
 }
 reset();put_pointer(session+40,NULL);assert(dispatch(1,1)==0 && gets==0);
 reset();put_pointer(proxy+12,NULL);assert(dispatch(1,1)==0 && gets==0);
 reset();has_output=0;assert(dispatch(1,1)==0 && gets==1 && releases==0 && performs==0);
 puts("PASS absent/unassociated proxy and non-live proxy reasons safely retain original dispatch");
 reset();assert(!live_native_control(NULL,request,1,1,&ops));
 assert(!live_native_control(session,NULL,1,1,&ops));
 assert(!live_native_control(session,request,1,1,NULL));
 struct LiveNativeControlOps missing=ops;missing.kind=NULL;
 assert(!live_native_control(session,request,1,1,&missing));
 missing=ops;missing.get_output=NULL;assert(!live_native_control(session,request,1,1,&missing));
 missing=ops;missing.release=NULL;assert(!live_native_control(session,request,1,1,&missing));
 missing=ops;missing.perform=NULL;assert(!live_native_control(session,request,1,1,&missing));
 assert(kind_calls==0 && gets==0 && releases==0 && performs==0 && refs==0);
 puts("PASS missing firmware boundaries are not called; no leaked or duplicate reference release");
 return 0;
}
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('header', type=Path)
    parser.add_argument('--qemu', type=Path, required=True)
    args = parser.parse_args()
    header = args.header.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='opente3-live-native-control-') as folder:
        folder = Path(folder)
        unit, binary = folder / 'test.c', folder / 'test'
        unit.write_text(HARNESS)
        subprocess.run(['mips-linux-gnu-gcc', '-mips32', '-mabi=32', '-mfp32', '-O2', '-Wall',
                        '-Wextra', '-Werror', '-static', '-I', str(header.parent), str(unit),
                        '-o', str(binary)], check=True)
        subprocess.run([str(args.qemu.resolve(strict=True)), str(binary)], check=True)


if __name__ == '__main__':
    main()
