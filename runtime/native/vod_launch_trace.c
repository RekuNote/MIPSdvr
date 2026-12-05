#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>
static void (*launch_original)(void*,void*);
static void (*vod_original)(void*,void*,void*,void*);
static int (*is_vod_original)(void*);
static void typename_log(const char *label,void *object) {
 if(!object)return;
 uintptr_t *v=*(uintptr_t**)object;
 const uintptr_t *type=(void*)v[-1];
 fprintf(stderr,"OPENTE3_VOD_RUNTIME %s object=%p type=%.180s\n",label,object,type?(const char*)type[1]:"unknown");
}
static void launch_trace(void *out,void *context) {
 void *controller;__asm__("move %0,$23":"=r"(controller));
 if((uintptr_t)__builtin_return_address(0)==0x215ba3c && controller) {
  typedef void (*Get)(void**,void*);
  void *global=NULL,*runtime=NULL;typename_log("controller",controller);
  ((Get)(*(uintptr_t**)controller)[368/4])(&global,controller);
  typename_log("global",global);
  if(global) {
   ((Get)(*(uintptr_t**)global)[204/4])(&runtime,global);
   typename_log("runtime",runtime);
   if(runtime)fprintf(stderr,"OPENTE3_VOD_RUNTIME gate_method=%p\n",(void*)(*(uintptr_t**)runtime)[288/4]);
  }
 }

 fprintf(stderr,"OPENTE3_VOD_TRACE app_launch caller=%p\n",__builtin_return_address(0));launch_original(out,context);
}
static void vod_trace(void *out,void *offer,void *a,void *b) {
 fprintf(stderr,"OPENTE3_VOD_TRACE native_vod caller=%p\n",__builtin_return_address(0));vod_original(out,offer,a,b);
}
static int is_vod_trace(void *offer) {
 int r=is_vod_original(offer);static unsigned n;if(n++<40)fprintf(stderr,"OPENTE3_VOD_TRACE is_vod=%d caller=%p\n",r,__builtin_return_address(0));return r;
}
static void replace(uintptr_t *p,unsigned count,uintptr_t target,void *replacement) {
 long size=sysconf(_SC_PAGESIZE);
 for(unsigned i=0;i<count;i++)if(p[i]==target) {
  uintptr_t page=(uintptr_t)(p+i)&~((uintptr_t)size-1);
  if(!mprotect((void*)page,size,PROT_READ|PROT_WRITE))p[i]=(uintptr_t)replacement;
 }
}
__attribute__((constructor)) static void install(void) {
 if(!getenv("OPENTE3_LINUX_USER"))return;
 void *launch=dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore9applaunch18AppLaunchModel_obj5__newEN2hx9ObjectPtrINS0_4core4trio7mindrpc12IContext_objEEE");
 if((uintptr_t)launch!=0x1fbfbf8)return;
 launch_original=launch;vod_original=(void*)0x2ee2878;is_vod_original=(void*)0x20cb858;
 /* Original tcdui .got range, checked by the version-specific exported symbol. */
 replace((void*)0x4ac0000,0x0e0000/4,(uintptr_t)launch_original,launch_trace);
 replace((void*)0x4ac0000,0x0e0000/4,(uintptr_t)vod_original,vod_trace);
 replace((void*)0x4ac0000,0x0e0000/4,(uintptr_t)is_vod_original,is_vod_trace);
 fprintf(stderr,"OPENTE3_VOD_TRACE_READY\n");
}
