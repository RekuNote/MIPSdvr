/* Host facts in the original Network Connection TVML DOM. Node paths
 * and root offset are verified against 20.7.4's BRF and original methods.
 * The firmware continues to own all layout, text metrics and navigation. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
static void *screen,*timer;
static int refreshing;
static const char *paths[84]={
    [57]="Tvml.Font.Table.Row.Left.Tvml",
    [58]="Tvml.Font.Table.Row.Left.Tvml.Tvml",
    [59]="Tvml.Font.Table.Row.Right.Tvml.NoConnect",
    [60]="Tvml.Font.Table.Row.Right.Tvml.NetType",
    [61]="Tvml.Font.Table.Row.Right.Tvml.Wireless",
    [62]="Tvml.Font.Table.Row.Right.Tvml.Addrs",
    [63]="Tvml.Font.Table.Row.Left.Tvml.Table.LastStatus.Text",
    [64]="Tvml.Font.Table.Row.Left.Tvml.Table.LastStatus.Value",
    [65]="Tvml.Font.Table.Row.Left.Tvml.Table.LastStatusReason.Value",
    [66]="Tvml.Font.Table.Row.Left.Tvml.Tvml.Table.LastSuccess.Text",
    [67]="Tvml.Font.Table.Row.Left.Tvml.Tvml.Table.LastSuccess.Value",
    [68]="Tvml.Font.Table.Row.Left.Tvml.Table.LastAttempt.Text",
    [69]="Tvml.Font.Table.Row.Left.Tvml.Table.LastAttempt.Value",
    [70]="Tvml.Font.Table.Row.Left.Tvml.Table.NextAttempt.Text",
    [71]="Tvml.Font.Table.Row.Left.Tvml.Table.NextAttempt.Value",
    [72]="Tvml.Font.Table.Row.Right.Tvml.Table.NetDetails.Text",
    [73]="Tvml.Font.Table.Row.Right.Tvml.NoConnect.Table.Row.Text",
    [74]="Tvml.Font.Table.Row.Right.Tvml.NetType.Table.Row.Text",
    [75]="Tvml.Font.Table.Row.Right.Tvml.NetType.Table.Row.Value",
    [76]="Tvml.Font.Table.Row.Right.Tvml.Wireless.Table.Name.Text",
    [77]="Tvml.Font.Table.Row.Right.Tvml.Wireless.Table.Name.Value",
    [78]="Tvml.Font.Table.Row.Right.Tvml.Wireless.Table.Signal.Text",
    [79]="Tvml.Font.Table.Row.Right.Tvml.Wireless.Table.Signal.Value",
    [80]="Tvml.Font.Table.Row.Right.Tvml.Addrs.Table.IpAddr.Text",
    [81]="Tvml.Font.Table.Row.Right.Tvml.Addrs.Table.IpAddr.Value",
    [82]="Tvml.Font.Table.Row.Right.Tvml.Addrs.Table.MacAddr.Text",
    [83]="Tvml.Font.Table.Row.Right.Tvml.Addrs.Table.MacAddr..Value",
};

static void *symbol(const char *name){return dlsym(RTLD_DEFAULT,name);}
static int character_nodes(void *node,void **found,unsigned *count,unsigned depth)
{
    if(!node || depth>4 || *count>=16)return 0;
    uintptr_t type=*(uintptr_t *)node;
    if(type==(uintptr_t)symbol("_ZTV12TvmlCharData")+2*sizeof(uintptr_t)){
        found[(*count)++]=node;return 1;
    }
    if(type==(uintptr_t)symbol("_ZTV6TvmlBr")+2*sizeof(uintptr_t))return 1;
    if(type!=(uintptr_t)symbol("_ZTV6TvmlTd")+2*sizeof(uintptr_t) &&
       type!=(uintptr_t)symbol("_ZTV8TvmlFont")+2*sizeof(uintptr_t) &&
       type!=(uintptr_t)symbol("_ZTV13TvmlFontStyle")+2*sizeof(uintptr_t))return 0;
    unsigned visited=0;
    for(void *child=((void **)node)[4];child;child=((void **)child)[3]){
        if(++visited>16 || !character_nodes(child,found,count,depth+1))return 0;
    }
    return 1;
}
static void refresh(void *self)
{
    if(!self || refreshing)return;
    void *root=((void **)self)[146];
    if(!root || *(uintptr_t *)root!=(uintptr_t)symbol("_ZTV8TvmlRoot")+2*sizeof(uintptr_t))return;
    FILE *file=fopen("/etc/opentivo-system-info/network-summary.tsv","r");if(!file)return;
    refreshing=1;char line[1024];
    while(fgets(line,sizeof line,file)){
        char type=0,text[960];unsigned index=0;
        if(sscanf(line,"%c\t%u\t%959[^\n]",&type,&index,text)!=3)continue;
        if((type=='V' && (index<57 || index>62)) ||
           (type=='T' && (index<63 || index>83)) || (type!='V' && type!='T'))continue;
        uintptr_t path[2]={0};void *node=NULL;
        ((void(*)(void *,const char *))symbol("_ZN9TmkStringC1EPKc"))(path,paths[index]);
        ((void(*)(void **,void *,const void *))symbol("_ZN8TvmlNode13GetDomElementERK9TmkString"))(&node,root,path);
        ((void(*)(void *))symbol("_ZN9TmkStringD1Ev"))(path);
        if(!node)continue;
        if(type=='V'){
            if(*(uintptr_t *)node==(uintptr_t)symbol("_ZTV8TvmlTvml")+2*sizeof(uintptr_t))
                ((void(*)(void *,unsigned char))symbol("_ZN8TvmlTvml10SetVisibleEb"))(node,text[0]=='1');
        }else if(*(uintptr_t *)node==(uintptr_t)symbol("_ZTV6TvmlTd")+2*sizeof(uintptr_t)){
            /* Original dates can contain font nodes and multiple text runs.
             * Preserve that formatting and replace text only, after validating
             * the whole bounded subtree. Unknown nodes fail closed. */
            void *children[16];unsigned count=0;
            if(character_nodes(node,children,&count,0) && count){
              for(unsigned i=0;i<count;i++){
                uintptr_t value[2]={0};
                ((void(*)(void *,const char *))symbol("_ZN9TmkStringC1EPKc"))(value,i?"":text);
                ((void(*)(void *,const void *))symbol("_ZN12TvmlCharData7SetTextERK9TmkString"))(children[i],value);
                ((void(*)(void *))symbol("_ZN9TmkStringD1Ev"))(value);
              }
            }
        }
        ((void(*)(void *))symbol("_ZN7TmkCore7DownRefEv"))(node);
    }
    fclose(file);refreshing=0;
}
static void populate(void *self){((void(*)(void *))0x1218544)(self);refresh(self);}
static void visibility(void *self){((void(*)(void *))0x1217f10)(self);refresh(self);}
static void tick(void *unused,void *event){(void)unused;(void)event;refresh(screen);}
static void (*listener)(void *,void *)=tick;
static void stop_timer(void)
{
    if(!timer)return;
    ((void(*)(void *))symbol("_ZN8TmkTimer4StopEv"))(timer);
    ((void(*)(void *))symbol("_ZN7TmkCore7DownRefEv"))(timer);timer=NULL;
}
static int enter(void *self)
{
    stop_timer();screen=self;int result=((int(*)(void *))0x121b018)(self);refresh(self);
    timer=((void *(*)(unsigned))symbol("_ZN7TmkCorenwEj"))(128);
    if(!timer)return result;
    ((void(*)(void *))symbol("_ZN8TmkTimerC1Ev"))(timer);__sync_add_and_fetch((uint32_t *)timer+2,1);
    uint64_t delay=0;((void(*)(void *,int,int))symbol("_ZN7TmkTime22SecondsAndMicrosecondsEii"))(&delay,2,0);
    ((void(*)(void *,const void *))symbol("_ZN8TmkTimer8SetDelayERK7TmkTime"))(timer,&delay);
    ((void(*)(void *,unsigned char))symbol("_ZN8TmkTimer12SetRepeatingEb"))(timer,1);
    ((void(*)(void *,void *))symbol("_ZN8TmkTimer11AddListenerEP20TmkListenerInterfaceI13TmkTimerEventE"))(timer,&listener);
    ((void(*)(void *))symbol("_ZN8TmkTimer5StartEv"))(timer);return result;
}
static int leave(void *self)
{
    stop_timer();if(screen==self)screen=NULL;
    return ((int(*)(void *))0x1219864)(self);
}
static uintptr_t replacement(uintptr_t original)
{
    if(original==0x121b018)return (uintptr_t)enter;
    if(original==0x1219864)return (uintptr_t)leave;
    if(original==0x1218544)return (uintptr_t)populate;
    if(original==0x1217f10)return (uintptr_t)visibility;
    return 0;
}
__attribute__((constructor))static void install_network_summary(void)
{
    if(!getenv("OPENTE3_LINUX_USER") || getenv("OPENTIVO_LIVE_INSTALLER"))return;
    if((uintptr_t)symbol("_ZN24TvSetupNetworkConnection5EnterEv")!=0x121b018 ||
       (uintptr_t)symbol("_ZN24TvSetupNetworkConnection4ExitEv")!=0x1219864 ||
       (uintptr_t)symbol("_ZN24TvSetupNetworkConnection21PopulateStaticContentEv")!=0x1218544 ||
       (uintptr_t)symbol("_ZN24TvSetupNetworkConnection27UpdateNetworkPaneVisibilityEv")!=0x1217f10 ||
       (uintptr_t)symbol("_ZN8TvmlNode13GetDomElementERK9TmkString")!=0x242dfd0 ||
       (uintptr_t)symbol("_ZN12TvmlCharData7SetTextERK9TmkString")!=0x2429c5c ||
       (uintptr_t)symbol("_ZN8TvmlTvml10SetVisibleEb")!=0x2429408)return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE),begin=0x2e21000,end=0x2f31f94;
    if(mprotect((void *)(begin&~(page-1)),end-(begin&~(page-1)),PROT_READ|PROT_WRITE))return;
    unsigned count=0;
    for(uintptr_t *p=(void *)begin;p<(uintptr_t *)end;p++){
        uintptr_t after=replacement(*p);if(after){*p=after;count++;}
    }
    uintptr_t *table=symbol("_ZTV24TvSetupNetworkConnection");
    for(unsigned i=0;table && i<160;i++){
        uintptr_t after=replacement(table[i]);if(!after)continue;
        if(!mprotect((void *)((uintptr_t)(table+i)&~(page-1)),page,PROT_READ|PROT_WRITE)){table[i]=after;count++;}
    }
    fprintf(stderr,"OPENTIVO_NETWORK_SUMMARY hooks=%u\n",count);
}
