/* Timing and bounded live-input probing around the ORIGINAL libavformat 55.
 * No UI or source binaries are replaced. Only the host's authorized /live/
 * transport can opt into the shorter probe through a private runtime marker. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
static void *live_context;
static void *format_library;
static void *utility_library;
static long long microseconds(void) { struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return (long long)t.tv_sec*1000000+t.tv_nsec/1000; }
static void *format_symbol(const char *name) { if(!format_library)format_library=dlopen("/lib/libavformat.so.55",RTLD_NOW|RTLD_LOCAL);return dlsym(format_library,name); }
static int fast_live(void) { return access("/run/opente3-fast-live-probe",F_OK)==0; }
static void set_probe(void *context) {
    if(!context || !fast_live())return;
    if(!utility_library)utility_library=dlopen("/lib/libavutil.so.52",RTLD_NOW|RTLD_LOCAL);
    int (*set)(void*,const char*,long long,int)=dlsym(utility_library,"av_opt_set_int");
    if(set) { int a=set(context,"probesize",262144,0),b=set(context,"analyzeduration",500000,0);fprintf(stderr,"OPENTE3_LIVE_INIT_OPTIONS probe=%d analyze=%d\n",a,b); }
}
int avformat_open_input(void **context,const char *filename,void *format,void **options) {
    int (*original)(void**,const char*,void*,void**)=format_symbol("avformat_open_input");
    int live=filename && strstr(filename,":11402/live/");
    if(live)set_probe(*context);
    long long start=microseconds();int status=original(context,filename,format,options);
    if(live) { if(!status)live_context=*context;fprintf(stderr,"OPENTE3_LIVE_INIT phase=open us=%lld status=%d fast=%d\n",microseconds()-start,status,fast_live()); }
    return status;
}
int avformat_find_stream_info(void *context,void **options) {
    int (*original)(void*,void**)=format_symbol("avformat_find_stream_info");
    int live=context==live_context;
    if(live)set_probe(context);
    long long start=microseconds();int status=original(context,options);
    if(live)fprintf(stderr,"OPENTE3_LIVE_INIT phase=stream_info us=%lld status=%d fast=%d\n",microseconds()-start,status,fast_live());
    return status;
}
void avformat_close_input(void **context) {
    void (*original)(void**)=format_symbol("avformat_close_input");
    if(context && *context==live_context)live_context=0;
    original(context);
}
