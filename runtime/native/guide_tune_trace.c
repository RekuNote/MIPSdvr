/* Forwarding diagnostics at the original guide's data dispatch boundary. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>
static void (*select_original)(void*);
static void (*perform_original)(void*);
static int (*subscribed_original)(void*,unsigned char);
static int (*overlay_original)(void*);
static void (*tune_original)(void*,void*);
static void (*data_tune_original)(void*,void*);
static void (*data_model_original)(void*,void*);
static void (*request_original)(void*,void*);
static void (*mini_request_original)(void*,void*);
typedef void *(*ModelGet)(void**,const void*);
static ModelGet client_get_original,request_get_original;
struct GuideClientDiagnostic {void *client_model,*request_model;unsigned event;};
static __thread struct GuideClientDiagnostic *guide_client_diagnostic;
static unsigned guide_client_diagnostic_count;
static int guide_client_diagnostic_ready;
static void *client_get_trace(void **output,const void *model) {
    void *result=client_get_original(output,model);
    const struct GuideClientDiagnostic *event=guide_client_diagnostic;
    if(event && model==event->client_model)
        fprintf(stderr,"OPENTE3_GUIDE_CLIENT_VALUE event=%u model=%p client=%p\n",event->event,model,output?*output:NULL);
    return result;
}
static void *request_get_trace(void **output,const void *model) {
    void *result=request_get_original(output,model);
    const struct GuideClientDiagnostic *event=guide_client_diagnostic;
    if(event && model==event->request_model)
        fprintf(stderr,"OPENTE3_GUIDE_REQUEST_VALUE event=%u model=%p request=%p\n",event->event,model,output?*output:NULL);
    return result;
}
static void channel_log(const char *name,void *channel,int value) {
    unsigned number=channel?*(uint32_t*)((uint8_t*)channel+60):0;
    fprintf(stderr,"OPENTE3_GUIDE_TRACE %s channel=%u.%u result=%d\n",name,number&65535,number>>31?(number>>16)&32767:0,value);
}
static void select_trace(void *self) {
    channel_log("select",*(void**)((uint8_t*)self+360),0);
    void *show=*(void**)((uint8_t*)self+364);
    if(show)fprintf(stderr,"OPENTE3_GUIDE_TRACE show start=%08x:%08x duration=%08x:%08x\n",*(unsigned*)((uint8_t*)show+32),*(unsigned*)((uint8_t*)show+36),*(unsigned*)((uint8_t*)show+40),*(unsigned*)((uint8_t*)show+44));
    select_original(self);
    fprintf(stderr,"OPENTE3_GUIDE_TRACE select_return\n");
}
static void data_tune_trace(void *self,void *request) {
    channel_log("data_tune",request?*(void**)((char*)request+40):NULL,0);
    fprintf(stderr,"OPENTE3_GUIDE_TRACE data times=%08x:%08x,%08x:%08x\n",*(unsigned*)((char*)self+184),*(unsigned*)((char*)self+188),*(unsigned*)((char*)self+192),*(unsigned*)((char*)self+196));
    data_tune_original(self,request);
    fprintf(stderr,"OPENTE3_GUIDE_TRACE data_tune_return\n");
}
static void data_model_trace(void *self,void *event) {
    /* IDA 0x1639554 ProcessModelChangeEvent: raw tune model at +148, channel
       request model at +136. The model's +16 byte is its invalid flag;
       observe values from the original Get calls instead of guessing layout. */
    void *model=event?*(void**)((char*)event+4):NULL;
    void *raw=*(void**)((char*)self+148),*request=*(void**)((char*)self+136);
    fprintf(stderr,"OPENTE3_GUIDE_TRACE data_model self=%p event=%p model=%p raw=%p request=%p match=%s\n",
            self,event,model,raw,request,model==raw?"raw":model==request?"request":"other");
    struct GuideClientDiagnostic diagnostic={0};
    struct GuideClientDiagnostic *previous=guide_client_diagnostic;
    guide_client_diagnostic=NULL;
    if(guide_client_diagnostic_ready && model && (model==request || model==raw)) {
        unsigned number=__atomic_fetch_add(&guide_client_diagnostic_count,1,__ATOMIC_RELAXED);
        if(number<12) {
            diagnostic.client_model=*(void**)((char*)self+112);
            diagnostic.request_model=request;diagnostic.event=number+1;
            guide_client_diagnostic=&diagnostic;
            fprintf(stderr,"OPENTE3_GUIDE_CLIENT_EVENT event=%u branch=%s client_model=%p request_model=%p invalid=%u\n",
                    diagnostic.event,model==raw?"raw":"request",diagnostic.client_model,request,*((unsigned char*)model+16));
        }
    }
    data_model_original(self,event);
    guide_client_diagnostic=previous;
}
static void tune_trace(void *self,void *channel) {
    channel_log("tune",channel,0);
    fprintf(stderr,"OPENTE3_GUIDE_TRACE state flag328=%u field388=%#x current=%p\n",*((unsigned char*)self+328),*(unsigned*)((char*)self+388),*(void**)((char*)self+356));
    typedef unsigned char (*Bool)(void*);
    Bool get=dlsym(RTLD_DEFAULT,"_ZN11TvModelBool3GetEPK17TvModelExpression");
    if(get)for(unsigned off=384;off<=392;off+=8) {void *model=*(void**)((char*)self+off);fprintf(stderr,"OPENTE3_GUIDE_TRACE bool%u=%d\n",off,model?get(model):-1);}
    tune_original(self,channel);
    fprintf(stderr,"OPENTE3_GUIDE_TRACE tune_return\n");
}
static void request_trace(void *self,void *channel) {channel_log("request",channel,0);request_original(self,channel);fprintf(stderr,"OPENTE3_GUIDE_TRACE request_return\n");}
static void mini_request_trace(void *self,void *channel) {channel_log("mini_request",channel,0);mini_request_original(self,channel);fprintf(stderr,"OPENTE3_GUIDE_TRACE mini_request_return\n");}
static void perform_trace(void *self) {
    channel_log("perform",*(void**)((uint8_t*)self+360),0);
    perform_original(self);
    fprintf(stderr,"OPENTE3_GUIDE_TRACE perform_return\n");
}
static int subscribed_trace(void *channel,unsigned char flag) {
    int result=subscribed_original(channel,flag);
    uintptr_t caller=(uintptr_t)__builtin_return_address(0);
    if(caller>=0x15d6410 && caller<0x15d6b6c)channel_log("subscribed",channel,result);
    return result;
}
static int overlay_trace(void *self) {
    int result=overlay_original(self);channel_log("overlay",*(void**)((uint8_t*)self+360),result);return result;
}
static void replace(uintptr_t first,unsigned count,uintptr_t target,void *replacement) {
    uintptr_t *p=(uintptr_t*)first;long size=sysconf(_SC_PAGESIZE);
    for(unsigned i=0;i<count;i++)if(p[i]==target) {
        uintptr_t page=(uintptr_t)(p+i)&~((uintptr_t)size-1);
        if(!mprotect((void*)page,size,PROT_READ|PROT_WRITE))p[i]=(uintptr_t)replacement;
    }
}
__attribute__((constructor)) static void install(void) {
    if(!getenv("OPENTE3_LINUX_USER"))return;
    select_original=dlsym(RTLD_DEFAULT,"_ZN19TvGuideHdBaseWidget8OnSelectEv");
    perform_original=dlsym(RTLD_DEFAULT,"_ZN17TvGuideBaseWidget13DoPerformTuneEv");
    subscribed_original=dlsym(RTLD_DEFAULT,"_ZN12TvVideoUtils19IsChannelSubscribedEP25TvNpkChannelDefinitionTmkb");
    overlay_original=dlsym(RTLD_DEFAULT,"_ZN19TvGuideHdBaseWidget31ShowChannelNotSubscribedOverlayEv");
    if((uintptr_t)select_original!=0x15d6410 || (uintptr_t)perform_original!=0x15d94ec)return;
    client_get_original=(ModelGet)dlsym(RTLD_DEFAULT,"_ZN19TvModelCoreTemplateI19TvVideoPlayerClientE3GetEPK17TvModelExpression");
    request_get_original=(ModelGet)dlsym(RTLD_DEFAULT,"_ZN19TvModelCoreTemplateI14TvIdlStructTmkE3GetEPK17TvModelExpression");
    if((uintptr_t)client_get_original==0x10ba1b8 && (uintptr_t)request_get_original==0xe3a144) {
        /* Pass through the original Get exactly once: no extra evaluation,
           reference-count operation or guest data mutation for diagnostics. */
        replace(0x2f0a168-32752,16380,(uintptr_t)client_get_original,client_get_trace);
        replace(0x2f0a168-32752,16380,(uintptr_t)request_get_original,request_get_trace);
        guide_client_diagnostic_ready=1;
    }
    replace(0x2f0a168-32752,16380,(uintptr_t)select_original,select_trace);
    replace(0x2f0a168-32752,16380,(uintptr_t)perform_original,perform_trace);
    replace(0x2f0a168-32752,16380,(uintptr_t)subscribed_original,subscribed_trace);
    replace(0x2f0a168-32752,16380,(uintptr_t)overlay_original,overlay_trace);
    tune_original=(void*)0x15d9dd8;request_original=(void*)0x15d7590;mini_request_original=(void*)0x15dba80;
    data_tune_original=(void*)0x1638428;data_model_original=(void*)0x1639554;
    replace(0x2f0a168-32752,16380,(uintptr_t)data_tune_original,data_tune_trace);
    replace(0x2f0a168-32752,16380,(uintptr_t)data_model_original,data_model_trace);
    uintptr_t vt[]={0x2d7c2c0,0x2daaab8,0x2daa940,0x2daac18};
    for(unsigned i=0;i<4;i++) {
        replace(vt[i],90,(uintptr_t)tune_original,tune_trace);
        replace(vt[i],90,(uintptr_t)request_original,request_trace);
        replace(vt[i],90,(uintptr_t)mini_request_original,mini_request_trace);
    }
    const char *tables[]={"_ZTV19TvGuideHdBaseWidget","_ZTV15TvGuideHdWidget","_ZTV19TvMiniGuideHdWidget"};
    for(unsigned i=0;i<3;i++) {void *v=dlsym(RTLD_DEFAULT,tables[i]);if(v)replace((uintptr_t)v,200,(uintptr_t)select_original,select_trace);}
    fprintf(stderr,"OPENTE3_GUIDE_TRACE_READY\n");
}
