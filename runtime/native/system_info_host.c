/* Display-only host facts in the original System Information page.
 * Internal TiVo country, hardware capabilities and TSN are never changed.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
typedef uint32_t Word;
static void *screen;
static void *timer;
static char data[65536];
static char *labels[160],*values[160];
static time_t loaded;
static void *S(const char *name){return dlsym(RTLD_DEFAULT,name);}
static void load(void){
    time_t now=time(NULL);if(now==loaded)return;loaded=now;
    FILE *f=fopen("/etc/opentivo-system-info/status.tsv","r");if(!f)return;
    size_t n=fread(data,1,sizeof data-1,f);fclose(f);data[n]=0;
    memset(labels,0,sizeof labels);memset(values,0,sizeof values);
    char *line=data;
    while(line && *line){
        char *end=strchr(line,'\n');if(!end)break;*end++=0;
        char *label=strchr(line,'\t');if(!label){line=end;continue;}*label++=0;
        char *value=strchr(label,'\t');if(!value){line=end;continue;}*value++=0;
        unsigned index=(unsigned)atoi(line);
        if(index<160){labels[index]=label;values[index]=value;}
        line=end;
    }
}
static int row_index(void *row){
    if(!screen)return -1;
    Word *doc=((Word**)screen)[142];if(!doc)return -1;
    for(unsigned i=64;i<160;i++)if((void*)(uintptr_t)doc[i]==row)return (int)i;
    return -1;
}
/* Verified document fields in this exact firmware: TiVo connection history,
 * service account status106, service-level variants116/118, and old VCM dates.
 */
static int hidden(int index){return (index>=84 && index<=92) || (index>=112 && index<=114) || index==106 || index==116 || index==118;}
static int value_set(void *row,const void *value){
    int index=row_index(row);load();
    if(index>=0 && values[index]){
        Word text[2]={0};((void(*)(void*,const char*))S("_ZN9TmkStringC1EPKc"))(text,values[index]);
        Word empty[2]={0};((void(*)(void*,const char*))S("_ZN9TmkStringC1EPKc"))(empty,"");
        ((void(*)(void*,const void*))0x2420b18)(row,empty);
        ((void(*)(void*,const void*))0x2420b18)(row,text);
        ((void(*)(void*))S("_ZN9TmkStringD1Ev"))(empty);
        ((void(*)(void*))S("_ZN9TmkStringD1Ev"))(text);return 0;
    }
    return ((int(*)(void*,const void*))0x12551b4)(row,value);
}
static int label_set(void *row,const void *value){
    int index=row_index(row);load();
    if(index>=0 && values[index])return value_set(row,value);
    return ((int(*)(void*,const void*))0x12558b4)(row,value);
}
static void text_set(void *row,const void *value){
    int index=row_index(row);load();
    if(index>=0 && values[index]){value_set(row,value);return;}
    ((void(*)(void*,const void*))0x2420b18)(row,value);
}
static void apply(void){
    if(!screen)return;
    load();Word *doc=((Word**)screen)[142];if(!doc)return;
    for(unsigned i=64;i<=154;i++){
        void *row=(void*)(uintptr_t)doc[i];if(!row)continue;
        if(hidden((int)i)){
            ((void(*)(void*,unsigned char))S("_ZN11SiComponent10SetVisibleEb"))(row,0);
            ((void(*)(void*,int))S("_ZN11SiComponent12SetMinHeightEi"))(row,0);
            ((void(*)(void*,int))S("_ZN11SiComponent12SetMaxHeightEi"))(row,0);
            ((void(*)(void*,int))S("_ZN11SiComponent18SetPreferredHeightEi"))(row,0);
            ((void(*)(void*,int))S("_ZN11SiComponent9SetHeightEi"))(row,0);
            continue;
        }
        if(!values[i])continue;
        if(i!=111)label_set(row,NULL);
        value_set(row,NULL);((void(*)(void*,unsigned char))S("_ZN11SiComponent10SetVisibleEb"))(row,1);
    }
}
static void tick(void *unused,void *event){(void)unused;(void)event;apply();}
static void (*listener)(void*,void*)=tick;
static int enter(void *self){
    screen=self;loaded=0;load();int result=((int(*)(void*))0x1260db0)(self);apply();
    timer=((void*(*)(unsigned))S("_ZN7TmkCorenwEj"))(128);
    ((void(*)(void*))S("_ZN8TmkTimerC1Ev"))(timer);__sync_add_and_fetch((Word*)timer+2,1);
    uint64_t delay=0;((void(*)(void*,int,int))S("_ZN7TmkTime22SecondsAndMicrosecondsEii"))(&delay,5,0);
    ((void(*)(void*,const void*))S("_ZN8TmkTimer8SetDelayERK7TmkTime"))(timer,&delay);
    ((void(*)(void*,unsigned char))S("_ZN8TmkTimer12SetRepeatingEb"))(timer,1);
    ((void(*)(void*,void*))S("_ZN8TmkTimer11AddListenerEP20TmkListenerInterfaceI13TmkTimerEventE"))(timer,&listener);
    ((void(*)(void*))S("_ZN8TmkTimer5StartEv"))(timer);
    return result;
}
static int leave(void *self){
    if(timer){((void(*)(void*))S("_ZN8TmkTimer4StopEv"))(timer);((void(*)(void*))S("_ZN7TmkCore7DownRefEv"))(timer);timer=NULL;}
    if(screen==self)screen=NULL;
    return ((int(*)(void*))0x125d0c4)(self);
}
static void common_event(void *self,void *event){((void(*)(void*,void*))0x1258b64)(self,event);apply();}
static void video_event(void *self,void *event){((void(*)(void*,void*))0x1256dd8)(self,event);apply();}
static uintptr_t replacement(uintptr_t v){
    if(v==0x1260db0)return (uintptr_t)enter;
    if(v==0x125d0c4)return (uintptr_t)leave;
    if(v==0x12551b4)return (uintptr_t)value_set;
    if(v==0x12558b4)return (uintptr_t)label_set;
    if(v==0x2420b18)return (uintptr_t)text_set;
    if(v==0x1258b64)return (uintptr_t)common_event;
    if(v==0x1256dd8)return (uintptr_t)video_event;
    return 0;
}
__attribute__((constructor))static void install(void){
    if(!getenv("OPENTE3_LINUX_USER"))return;
#ifndef OPENTIVO_SYSINFO_TEST
    if(getenv("OPENTIVO_LIVE_INSTALLER"))return;
#endif
    if((uintptr_t)S("_ZN27TvSettingsSystemInformation5EnterEv")!=0x1260db0 ||
       (uintptr_t)S("_ZN27TvSettingsSystemInformation4ExitEv")!=0x125d0c4)return;
    long page=sysconf(_SC_PAGESIZE);uintptr_t first=0x2e21000u,last=first+0x110f94u,start=first&~((uintptr_t)page-1);
    if(mprotect((void*)start,last-start,PROT_READ|PROT_WRITE))return;
    unsigned count=0;for(uintptr_t *p=(void*)first;p<(uintptr_t*)last;p++){
        uintptr_t next=replacement(*p);if(next){*p=next;count++;}
    }
    uintptr_t *table=S("_ZTV27TvSettingsSystemInformation");
    for(unsigned i=0;table && i<160;i++){
        uintptr_t next=replacement(table[i]);
        if(next && !mprotect((void*)((uintptr_t)(table+i)&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE)){table[i]=next;count++;}
    }
    fprintf(stderr,"OPENTIVO_SYSTEM_INFO display_hooks=%u\n",count);
}
