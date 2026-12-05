/* Read the firmware's own encoding for an internal TiVo programme ID. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
int Probe_Init(void *interp)
{
 (void)interp;
 void *library=dlopen("/lib/libtmk.so",RTLD_LAZY);
 void (*string)(void*,const char*)=library?dlsym(library,"_ZN9TmkStringC1EPKc"):0;
 void (*destroy)(void*)=library?dlsym(library,"_ZN9TmkStringD1Ev"):0;
 uint64_t (*convert)(const void*)=dlsym(RTLD_DEFAULT,"_ZN6DbUtil24ConvertTmsIdStringToLongERK9TmkString");
 if(!string || !destroy || !convert)return 1;
 uint64_t object[2]={0};string(object,"TS7190206");
 uint64_t value=convert(object);destroy(object);
 printf("OPENTE3_NATIVE_TS_ID %llu\n",(unsigned long long)value);
 return 0;
}
