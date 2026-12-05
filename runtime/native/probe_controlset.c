/* Validate local guide capability bytes with the original firmware parser. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

static void *symbol(const char *name) {
 void *p=dlsym(RTLD_DEFAULT,name);if(!p)abort();return p;
}
int Probe_Init(void *interp) {
 (void)interp;
 const unsigned char data[]={0,7,0,0,0,4,
   0,112,0,1, 0,116,0,1, 2,1,0,1, 5,224,0,1, 255,0,0,0,0,0,0,0,0};
 uint64_t unpacker[64]={0};
 void *pool=((void *(*)(void))symbol("_ZN7TmkInit20GetUnassignedMempoolEv"))();
 /* TmkSeed reads the allocation header before its object; use the original
    allocator rather than placing a pool-owned object on the C stack. */
 void *controls=((void *(*)(unsigned,void*))symbol("_ZN7TmkSeednwEjP10TmkMempool"))(24,pool);
 ((void (*)(void*,const void*,unsigned))symbol("_ZN13BlockUnpackerC1EPKvj"))(unpacker,data,sizeof data);
 ((void (*)(void*,void*,void*))symbol("_ZN18TvSpigotControlSetC1EP10TmkMempoolR8Unpacker"))(controls,pool,unpacker);
 int error=((int (*)(void*))symbol("_ZNK8Unpacker6FErrorEv"))(unpacker);
 typedef int (*GetBool)(void*,unsigned);
 GetBool get=symbol("_ZN18TvSpigotControlSet12GetBoolValueEm");
 fprintf(stderr,"OPENTE3_NATIVE_CONTROLSET error=%d grid=%d options=%d guide=%d hide_tivo_warning=%d playback_other=%d\n",
  error,get(controls,112),get(controls,116),get(controls,513),get(controls,1504),get(controls,523));
 fprintf(stderr,"OPENTE3_NATIVE_CONTROLSET absent_integer=%ld\n",
  ((long (*)(void*,unsigned))symbol("_ZN18TvSpigotControlSet11GetS32ValueEm"))(controls,4500));
 ((void (*)(void*))symbol("_ZN18TvSpigotControlSetD1Ev"))(controls);
 ((void (*)(void*))symbol("_ZN7TmkSeeddlEPv"))(controls);
 return error?1:0;
}
