/* Real host/network facts on the original Host Connection Information page. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
static void *host_screen,*host_timer;
static void *symbol(const char *name){return dlsym(RTLD_DEFAULT,name);}
static void refresh(void *self)
{
    if(!self)return;
    uint32_t *document=((uint32_t **)self)[141];if(!document)return;
    FILE *file=fopen("/etc/opentivo-system-info/host.tsv","r");if(!file)return;
    char line[2048];
    while(fgets(line,sizeof line,file)){
        char *text=strchr(line,'\t');if(!text)continue;*text++=0;
        unsigned index=(unsigned)atoi(line);if(index<37 || index>60)continue;
        char *end=strchr(text,'\n');if(end)*end=0;
        void *row=(void *)(uintptr_t)document[index+27];if(!row)continue;
        uint32_t value[2]={0};((void(*)(void *,const char *))symbol("_ZN9TmkStringC1EPKc"))(value,text);
        ((void(*)(void *,const void *))0x2420b18)(row,value);
        ((void(*)(void *))symbol("_ZN9TmkStringD1Ev"))(value);
    }
    fclose(file);
}
static void host_request(void *self){refresh(self);}
static void tick(void *unused,void *event){(void)unused;(void)event;refresh(host_screen);}
static void (*listener)(void *,void *)=tick;
static int enter(void *self)
{
    host_screen=self;int result=((int(*)(void *))0x118df18)(self);refresh(self);
    host_timer=((void *(*)(unsigned))symbol("_ZN7TmkCorenwEj"))(128);
    ((void(*)(void *))symbol("_ZN8TmkTimerC1Ev"))(host_timer);__sync_add_and_fetch((uint32_t *)host_timer+2,1);
    uint64_t delay=0;((void(*)(void *,int,int))symbol("_ZN7TmkTime22SecondsAndMicrosecondsEii"))(&delay,5,0);
    ((void(*)(void *,const void *))symbol("_ZN8TmkTimer8SetDelayERK7TmkTime"))(host_timer,&delay);
    ((void(*)(void *,unsigned char))symbol("_ZN8TmkTimer12SetRepeatingEb"))(host_timer,1);
    ((void(*)(void *,void *))symbol("_ZN8TmkTimer11AddListenerEP20TmkListenerInterfaceI13TmkTimerEventE"))(host_timer,&listener);
    ((void(*)(void *))symbol("_ZN8TmkTimer5StartEv"))(host_timer);return result;
}
static int leave(void *self)
{
    if(host_timer){((void(*)(void *))symbol("_ZN8TmkTimer4StopEv"))(host_timer);((void(*)(void *))symbol("_ZN7TmkCore7DownRefEv"))(host_timer);host_timer=NULL;}
    if(host_screen==self)host_screen=NULL;
    return ((int(*)(void *))0x118da30)(self);
}
static uintptr_t next(uintptr_t before)
{
    if(before==0x118df18)return (uintptr_t)enter;
    if(before==0x118da30)return (uintptr_t)leave;
    if(before==0x118dcf0 || before==0x118db5c || before==0x118ce7c)return (uintptr_t)host_request;
    return 0;
}
__attribute__((constructor))static void install_host_info(void)
{
    if(!getenv("OPENTE3_LINUX_USER") || getenv("OPENTIVO_LIVE_INSTALLER"))return;
    if((uintptr_t)symbol("_ZN8HostInfo5EnterEv")!=0x118df18 || (uintptr_t)symbol("_ZN8HostInfo4ExitEv")!=0x118da30)return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE),begin=0x2e21000,end=0x2f31f94;
    if(mprotect((void *)(begin&~(page-1)),end-(begin&~(page-1)),PROT_READ|PROT_WRITE))return;
    unsigned count=0;
    for(uintptr_t *p=(void *)begin;p<(uintptr_t *)end;p++){uintptr_t replacement=next(*p);if(replacement){*p=replacement;count++;}}
    uintptr_t *table=symbol("_ZTV8HostInfo");
    for(unsigned i=0;table && i<160;i++){
        uintptr_t replacement=next(table[i]);if(!replacement)continue;
        if(!mprotect((void *)((uintptr_t)(table+i)&~(page-1)),page,PROT_READ|PROT_WRITE)){table[i]=replacement;count++;}
    }
    fprintf(stderr,"OPENTIVO_HOST_INFO hooks=%u\n",count);
}
