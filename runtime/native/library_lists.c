/* Premiere 20.7.4d.RC15: library selection uses the original Channel List;
 * previews use the original visible-Wi-Fi-networks screen and cell creator.
 * Both consume ordinary native TvModelListOfCores / windowed-adaptor models.
 * Synthetic records exist only in these owned UI models, never in MFS or the
 * network backend. All real channel/Wi-Fi screens retain their original paths.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

#define MAX_ROWS 200
typedef uint32_t Word;
typedef int (*EnterFn)(void*);
typedef int (*ActionFn)(void*,void*);
static EnterFn real_channel_enter,real_channel_exit,real_wifi_enter,real_wifi_exit;
static ActionFn real_wifi_action,real_channel_key;
static void (*real_toggle)(void*);
static void (*real_wifi_creator)(void*,void*,void*);
static int (*real_query_open)(void*,Word,Word,void*,void*,void*);
static int armed_mode;
static time_t armed_at;
static Word wifi_creator_vtable[10];
static void wifi_creator(void*,void*,void*);
static struct {
    int mode,preparing,leaving,revision,count;
    void *screen,*list,*cores,*window,*timer;
    void *items[MAX_ROWS],*defs[MAX_ROWS];
    int checked[MAX_ROWS];
    char names[MAX_ROWS][768];
} list;

static void *lsym(const char *name){return dlsym(RTLD_DEFAULT,name);}
static void down(void *p){if(p)((void(*)(void*))lsym("_ZN7TmkCore7DownRefEv"))(p);}
static void retain(void *p){if(p)__sync_add_and_fetch((Word*)p+2,1);}
static void *core_new(unsigned size){return ((void*(*)(unsigned))lsym("_ZN7TmkCorenwEj"))(size);}
static void string_init(void *s,const char *v){((void(*)(void*,const char*))lsym("_ZN9TmkStringC1EPKc"))(s,v);}
static void string_done(void *s){((void(*)(void*))lsym("_ZN9TmkStringD1Ev"))(s);}
static void text_set(void *component,const char *value){
    if(!component)return;
    Word text[2]={0};string_init(text,value);
    ((void(*)(void*,const void*))lsym("_ZN15SiTextComponent7SetTextERK9TmkString"))(component,text);
    string_done(text);
}
static void set_title(const char *value){
    Word text[2]={0};string_init(text,value);
    ((void(*)(void*,const void*))lsym("_ZN15SomaBasicScreen8SetTitleERK9TmkString"))(list.screen,text);
    string_done(text);
}
static void dispatch_back(void){
    Word text[2]={0};string_init(text,"global:back");
    ((void(*)(void*,const void*,unsigned char))lsym("_ZN10SiHostUtil16DispatchFsmEventEP7TmkCoreRK9TmkStringb"))(list.screen,text,0);
    string_done(text);
}
static int lhttp(const char *path,const char *body,char *reply,size_t capacity){
    int fd=socket(AF_INET,SOCK_STREAM,0);if(fd<0)return 0;
    struct timeval timeout={0,250000};
    setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof timeout);
    setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof timeout);
    struct sockaddr_in address={0};address.sin_family=AF_INET;address.sin_port=htons(11408);
    address.sin_addr.s_addr=htonl(0x0a000202);
    if(connect(fd,(struct sockaddr*)&address,sizeof address)){close(fd);return 0;}
    char header[256];size_t length=body?strlen(body):0;
    int n=snprintf(header,sizeof header,"%s %s HTTP/1.0\r\nContent-Length: %u\r\nContent-Type: text/plain\r\n\r\n",body?"POST":"GET",path,(unsigned)length);
    if(send(fd,header,n,0)!=n || (length && send(fd,body,length,0)!=(ssize_t)length)){close(fd);return 0;}
    size_t used=0;ssize_t got;
    while(used+1<capacity && (got=recv(fd,reply+used,capacity-used-1,0))>0)used+=(size_t)got;
    close(fd);reply[used]=0;
    char *data=strstr(reply,"\r\n\r\n");
    if(!data || !strstr(reply," 200 "))return 0;
    data+=4;memmove(reply,data,strlen(data)+1);return 1;
}

int opentivo_library_list_arm(void){
    char answer[256];if(!lhttp("/control/opente3/list-mode",NULL,answer,sizeof answer))return 0;
    int mode=!strncmp(answer,"channels",8)?1:!strncmp(answer,"wifi",4)?2:0;
    armed_mode=mode;armed_at=time(NULL);return mode;
}
int opentivo_library_list_redirect(void *request){
    if(!armed_mode || time(NULL)-armed_at>15){armed_mode=0;return 0;}
    ((void(*)(void*,const char*))lsym("_ZN9TmkStringaSEPKc"))((char*)request+16,armed_mode==1?"atlas_settings":"atlas_setup");
    ((void(*)(void*,const char*))lsym("_ZN9TmkStringaSEPKc"))((char*)request+20,armed_mode==1?"TvSettingsChannelList":"TvSetupVisibleWirelessNetworks");
    return 1;
}
static void *idl(unsigned schema){
    void *value=NULL;
    ((void(*)(void*,unsigned))lsym("_ZN14TvIdlStructTmk6CreateEm"))(&value,schema);
    return value;
}
static void new_models(void){
    list.cores=core_new(128);
    ((void(*)(void*))lsym("_ZN18TvModelListOfCoresC2Ev"))(list.cores);retain(list.cores);
    list.window=core_new(128);
    ((void(*)(void*))lsym("_ZN26TvModelListWindowedAdaptorC1Ev"))(list.window);retain(list.window);
    ((void(*)(void*,void*))lsym("_ZN26TvModelListWindowedAdaptor8SetModelEP11TvModelList"))(list.window,list.cores);
}
static void set_view_model(void *view,void *model){
    ((void(*)(void*,void*))(*(Word**)view)[31])(view,model);
}
static void *make_item(int index,const char *name,int checked){
    void *definition=idl(list.mode==1?164000:170868);
    if(!definition)return NULL;
    if(list.mode==1){
        *((unsigned char*)definition+16)=1;
        ((Word*)definition)[6]=0x4f544956;((Word*)definition)[7]=index+1;
        *((unsigned char*)definition+40)=1;((Word*)definition)[11]=checked>0?2:0;
        *((unsigned char*)definition+64)=1;
        ((void(*)(void*,const char*))lsym("_ZN9TmkStringaSEPKc"))((char*)definition+68,name);
    }else{
        ((void(*)(void*,const char*))lsym("_ZN9TmkStringaSEPKc"))((char*)definition+16,name);
    }
    void *item=idl(170320);
    if(!item){down(definition);return NULL;}
    down(((void**)item)[16]);((void**)item)[16]=definition;retain(definition);
    list.defs[index]=definition;down(definition);
    return item;
}
static int focus_index(void){
    int focus=((int(*)(const void*))lsym("_ZNK10SiListView13GetFocusIndexEv"))(list.list);
    void *item=NULL;
    ((void(*)(void*,void*,int))(*(Word**)list.window)[10])(&item,list.window,focus);
    int found=-1;
    for(int i=0;i<list.count;i++)if(item==list.items[i]){found=i;break;}
    down(item);return found;
}
static void refresh(void*,void*);
static void refresh_state(int allow_transition);
static int refreshing;
static void refresh_safe(int allow_transition){
    if(refreshing)return;
    refreshing=1;refresh_state(allow_transition);refreshing=0;
}
static int post_action(const char *action,int index){
    char request[96],answer[256];
    snprintf(request,sizeof request,"%d\t%d\t%d\t%s",list.mode,list.revision,index,action);
    if(!lhttp("/control/opente3/list-action",request,answer,sizeof answer))return 0;
    /* A wizard action may replace this list with a keyboard or progress
     * screen. Finish the selected row's callback before polling that change. */
    if(getenv("OPENTIVO_LIVE_INSTALLER"))return 1;
    if(!strncmp(answer,"back",4)){
        list.leaving=1;dispatch_back();return 1;
    }
    refresh(NULL,NULL);return 1;
}
static void release_items(void){
    for(int i=0;i<list.count;i++){down(list.items[i]);list.items[i]=list.defs[i]=NULL;}
    list.count=0;
}
static void refresh_state(int allow_transition){
    if(!list.screen || list.leaving)return;
    int (*live_poll)(const char*)=lsym("opentivo_live_installer_poll");
    if(allow_transition && live_poll && live_poll("list"))return;
    char *answer=malloc(65536);if(!answer)return;
    if(!lhttp("/control/opente3/list-wire",NULL,answer,65536)){free(answer);return;}
    char *line=strchr(answer,'\n');if(!line){free(answer);return;}*line++=0;
    char *mode=strchr(answer,'\t');if(!mode){free(answer);return;}*mode++=0;
    char *title=strchr(mode,'\t');if(!title){free(answer);return;}*title++=0;
    int revision=atoi(answer);
    if(!strcmp(mode,"close")){free(answer);if(allow_transition){list.leaving=1;dispatch_back();}return;}
    if((list.mode==1 && strcmp(mode,"channels")) || (list.mode==2 && strcmp(mode,"wifi")) || revision==list.revision){free(answer);return;}
    char *names[MAX_ROWS];int checked[MAX_ROWS],count=0;
    while(*line && count<MAX_ROWS){
        char *next=strchr(line,'\n');if(!next)break;*next++=0;
        char *name=strchr(line,'\t');if(!name)break;*name++=0;
        checked[count]=atoi(line);names[count++]=name;line=next;
    }
    int same=count==list.count;
    for(int i=0;same && i<count;i++)if(strcmp(names[i],list.names[i]))same=0;
    if(same){
        if(list.mode==1)for(int i=0;i<count;i++)if(checked[i]!=list.checked[i]){
            ((Word*)list.defs[i])[11]=checked[i]>0?2:0;list.checked[i]=checked[i];
            ((void(*)(void*,int,void*))lsym("_ZN18TvModelListOfCores3SetEiPK7TmkCore"))(list.cores,i,list.items[i]);
        }
    }else{
        ((void(*)(void*))lsym("_ZN18TvModelListOfCores11DeferNotifyEv"))(list.cores);
        ((void(*)(void*))lsym("_ZN18TvModelListOfCores5ClearEv"))(list.cores);
        release_items();
        for(int i=0;i<count;i++){
            snprintf(list.names[i],sizeof list.names[i],"%s",names[i]);list.checked[i]=checked[i];
            list.items[i]=make_item(i,names[i],checked[i]);
            ((void(*)(void*,void*))lsym("_ZN18TvModelListOfCores3AddEPK7TmkCore"))(list.cores,list.items[i]);
            list.count++;
        }
        ((void(*)(void*))lsym("_ZN18TvModelListOfCores20ReleaseDeferedNotifyEv"))(list.cores);
        if(getenv("OPENTIVO_LIVE_INSTALLER") && count){
            /* A new wizard page must not inherit the selected row number
             * from the previous page (country2 used to select drive's Back).
             * Installed library previews keep their existing focus policy.
             */
            ((void(*)(void*,int))lsym("_ZN26TvModelListWindowedAdaptor15SetFocusedIndexEi"))(list.window,0);
            ((void(*)(void*,int))lsym("_ZN10SiListView13SetFocusIndexEi"))(list.list,0);
        }
    }
    list.revision=revision;set_title(title);
    if(list.mode==2){
        Word *doc=((Word**)list.screen)[142];
        ((void(*)(void*,int))lsym("_ZN11SiCardStack15SetVisibleIndexEi"))((void*)(uintptr_t)doc[68],0);
    }
    free(answer);
}
static void refresh(void *unused,void *event){
    (void)unused;(void)event;refresh_safe(1);
}
static void (*tick_listener)(void*,void*)=refresh;
static void start_timer(void){
    list.timer=core_new(128);
    ((void(*)(void*))lsym("_ZN8TmkTimerC1Ev"))(list.timer);retain(list.timer);
    uint64_t delay=0;
    ((void(*)(void*,int,int))lsym("_ZN7TmkTime22SecondsAndMicrosecondsEii"))(&delay,0,500000);
    ((void(*)(void*,const void*))lsym("_ZN8TmkTimer8SetDelayERK7TmkTime"))(list.timer,&delay);
    ((void(*)(void*,unsigned char))lsym("_ZN8TmkTimer12SetRepeatingEb"))(list.timer,1);
    ((void(*)(void*,void*))lsym("_ZN8TmkTimer11AddListenerEP20TmkListenerInterfaceI13TmkTimerEventE"))(list.timer,&tick_listener);
    ((void(*)(void*))lsym("_ZN8TmkTimer5StartEv"))(list.timer);
}
static int channel_enter(void *self){
    if(armed_mode!=1)return real_channel_enter(self);
    memset(&list,0,sizeof list);list.mode=1;list.screen=self;list.revision=-1;list.preparing=1;armed_mode=0;
    int result=real_channel_enter(self);list.preparing=0;
    new_models();
    Word *doc=((Word**)self)[141];list.list=(void*)(uintptr_t)doc[42];
    void *old=((void**)self)[142];
    ((void(*)(void*,void*))(*(Word**)old)[8])(old,(char*)self+656);
    retain(list.window);((void**)self)[142]=list.window;
    ((void(*)(void*,void*))(*(Word**)list.window)[7])(list.window,(char*)self+656);
    set_view_model(list.list,list.window);down(old);
    Word *settings=((Word**)self)[167];
    ((void(*)(void*,const char*))lsym("_ZN9TmkStringaSEPKc"))((char*)doc+208,"");
    ((void(*)(void*,const char*))lsym("_ZN9TmkStringaSEPKc"))((char*)doc+216,"%s");
    text_set((void*)(uintptr_t)settings[80],"SELECT: include\nINFO: preview\nDone: save\nLEFT: cancel");
    ((void(*)(void*,unsigned char))lsym("_ZN11SiComponent10SetVisibleEb"))((void*)(uintptr_t)doc[44],0);
    void *ready=NULL;((void(*)(void*))lsym("_ZN14SiReadyManager3GetEv"))(&ready);
    if(ready){((void(*)(void*,void*))lsym("_ZN14SiReadyManager14RemoveNotReadyEPv"))(ready,self);down(ready);}
    refresh_safe(!getenv("OPENTIVO_LIVE_INSTALLER"));start_timer();
    ((void(*)(void*,void*,void*,unsigned))lsym("_ZN11SiComponent12RequestFocusEPK4RectPS_j"))(list.list,NULL,NULL,0);
    fprintf(stderr,"OPENTE3_LIBRARY_LIST entered=channels rows=%d\n",list.count);return result;
}
static int wifi_enter(void *self){
    if(armed_mode!=2)return real_wifi_enter(self);
    memset(&list,0,sizeof list);list.mode=2;list.screen=self;list.revision=-1;armed_mode=0;
    void *doc=NULL;
    ((void(*)(void*,void*))lsym("_ZN38TvSetupVisibleWirelessNetworksDocument3GetEP10TmkMempool"))(&doc,((void**)self)[1]);
    if(!doc){
        fprintf(stderr,"OPENTE3_LIBRARY_LIST preview document unavailable\n");
        list.leaving=1;dispatch_back();memset(&list,0,sizeof list);return 1;
    }
    down(((void**)self)[142]);((void**)self)[142]=doc;retain(doc);
    ((void(*)(void*,void*))lsym("_ZN13TvAtlasScreen8AssembleEPK21TvAtlasScreenDocument"))(self,doc);
    ((void(*)(void*))lsym("_ZN13TvAtlasScreen5EnterEv"))(self);
    new_models();
    void *query=core_new(160);((void(*)(void*))lsym("_ZN27TvModelListWindowedBusQueryC1Ev"))(query);
    down(((void**)self)[144]);((void**)self)[144]=query;retain(query);
    Word *creator=core_new(24);
    ((void(*)(void*))lsym("_ZN7TmkCoreC2Ev"))(creator);
    memcpy(wifi_creator_vtable,(void*)(0x2d5f6a8-8),sizeof wifi_creator_vtable);
    wifi_creator_vtable[5]=(Word)(uintptr_t)wifi_creator;
    creator[0]=(Word)(uintptr_t)(wifi_creator_vtable+2);
    ((void(*)(void*))lsym("_ZN18TvPresentationUtilC1Ev"))((char*)creator+12);creator[5]=(Word)(uintptr_t)self;retain(creator);
    list.list=(void*)(uintptr_t)((Word*)doc)[64];
    ((void(*)(void*,void*))lsym("_ZN10SiListView14SetCellCreatorEP17SiListCellCreator"))(list.list,creator);
    set_view_model(list.list,list.window);down(creator);down(doc);
    refresh_safe(!getenv("OPENTIVO_LIVE_INSTALLER"));start_timer();
    ((void(*)(void*,void*,void*,unsigned))lsym("_ZN11SiComponent12RequestFocusEPK4RectPS_j"))(list.list,NULL,NULL,0);
    fprintf(stderr,"OPENTE3_LIBRARY_LIST entered=wifi rows=%d\n",list.count);return 0;
}
static void before_leave(void){
    if(list.timer){
        ((void(*)(void*))lsym("_ZN8TmkTimer4StopEv"))(list.timer);
        /* Stop does not detach listeners. The native destructor requires
         * an empty listener set, including exits from this timer callback. */
        ((void(*)(void*,void*))lsym("_ZN8TmkTimer14RemoveListenerEP20TmkListenerInterfaceI13TmkTimerEventE"))(list.timer,&tick_listener);
    }
    if(!list.leaving && !getenv("OPENTIVO_LIVE_INSTALLER")){
        char request[96],answer[256];snprintf(request,sizeof request,"%d\t%d\t-1\tback",list.mode,list.revision);
        lhttp("/control/opente3/list-action",request,answer,sizeof answer);
    }
}
static void after_leave(void){
    release_items();down(list.window);down(list.cores);down(list.timer);memset(&list,0,sizeof list);
}
static int channel_exit(void *self){
    if(list.screen!=self || list.mode!=1)return real_channel_exit(self);
    before_leave();int result=real_channel_exit(self);after_leave();return result;
}
static int wifi_exit(void *self){
    if(list.screen!=self || list.mode!=2)return real_wifi_exit(self);
    before_leave();int result=real_wifi_exit(self);after_leave();return result;
}
static void toggle(void *self){
    if(list.screen!=self || list.mode!=1){real_toggle(self);return;}
    post_action("toggle",focus_index());
}
static int channel_key(void *self,void *event){
    if(list.screen!=self || list.mode!=1)return real_channel_key(self,event);
    int code=((int(*)(const void*))lsym("_ZNK10SiKeyEvent10GetKeyCodeEv"))(event);
    if(!((Word*)event)[2]){
        fprintf(stderr,"OPENTE3_LIBRARY_LIST key=%d\n",code);
        if(code==52){post_action("preview",focus_index());((Word*)event)[4]=1;return 1;}
        if(code==7 || code==8 || (code>=16 && code<=27)){((Word*)event)[4]=1;return 1;}
    }
    return ((ActionFn)lsym("_ZN13TvAtlasScreen15ProcessKeyEventEP10SiKeyEvent"))(self,event);
}
static int wifi_action(void *self,void *event){
    if(list.screen!=self || list.mode!=2)return real_wifi_action(self,event);
    ((Word*)event)[4]=1;post_action("select",focus_index());return 0;
}
static int channel_key_thunk(void *self,void *event){
    if((char*)self-32==(char*)list.screen && list.mode==1)return channel_key((char*)self-32,event);
    return ((ActionFn)0x1084674)(self,event);
}
static int wifi_action_thunk(void *self,void *event){
    if((char*)self-36==(char*)list.screen && list.mode==2)return wifi_action((char*)self-36,event);
    return ((ActionFn)0xef6cf4)(self,event);
}
static void wifi_creator(void *out,void *creator,void *data){
    real_wifi_creator(out,creator,data);
    if(list.mode!=2 || !list.screen || ((void**)creator)[5]!=list.screen || !data)return;
    void *button=*(void**)out,*def=((void**)data)[16];if(!button || !def)return;
    /* SetButtonText forwards to SiTextComponent::SetText (0x2420b18), a
     * literal text component. TVML escaping here displays &amp; verbatim. */
    ((void(*)(void*,const void*))lsym("_ZN21TvAtlasMenuLineButton13SetButtonTextERK9TmkString"))(button,(char*)def+16);
    ((void(*)(void*,unsigned char))lsym("_ZN15TvAtlasMenuLine20SetFleetingCheckmarkEb"))(button,0);
}
static int query_open(void *self,Word type,Word route,void *spec,void *focus,void *label){
    if(list.mode==1 && list.preparing && list.screen &&
       (self==((void**)list.screen)[142] || self==((void**)list.screen)[143]))return 0;
    return real_query_open(self,type,route,spec,focus,label);
}
int opentivo_library_list_command(void *command,const char *event){
    (void)command;(void)event;
    if(!list.screen)return 0;
    if(list.mode==1){
        Word *doc=((Word**)list.screen)[141];
        if(((int(*)(const void*))lsym("_ZNK11SiComponent8HasFocusEv"))((void*)(uintptr_t)doc[50])){
            post_action("save",-1);return 1;
        }
    }else if(list.mode==2){post_action("back",-1);return 1;}
    return 0;
}
static uintptr_t list_replacement(uintptr_t value){
    if(value==(uintptr_t)real_channel_enter)return (uintptr_t)channel_enter;
    if(value==(uintptr_t)real_channel_exit)return (uintptr_t)channel_exit;
    if(value==(uintptr_t)real_wifi_enter)return (uintptr_t)wifi_enter;
    if(value==(uintptr_t)real_wifi_exit)return (uintptr_t)wifi_exit;
    if(value==(uintptr_t)real_wifi_action)return (uintptr_t)wifi_action;
    if(value==(uintptr_t)real_wifi_creator)return (uintptr_t)wifi_creator;
    if(value==(uintptr_t)real_toggle)return (uintptr_t)toggle;
    if(value==(uintptr_t)real_channel_key)return (uintptr_t)channel_key;
    if(value==(uintptr_t)real_query_open)return (uintptr_t)query_open;
    if(value==0x1084674u)return (uintptr_t)channel_key_thunk;
    if(value==0xef6cf4u)return (uintptr_t)wifi_action_thunk;
    return 0;
}
__attribute__((constructor)) static void install_library_lists(void){
    if(!getenv("OPENTE3_LINUX_USER"))return;
    if(!lsym("_ZN8TmkTimer14RemoveListenerEP20TmkListenerInterfaceI13TmkTimerEventE"))return;
    real_channel_enter=lsym("_ZN21TvSettingsChannelList5EnterEv");
    real_channel_exit=lsym("_ZN22TvAtlasBaseChannelList4ExitEv");
    real_wifi_enter=lsym("_ZN30TvSetupVisibleWirelessNetworks5EnterEv");
    real_wifi_exit=lsym("_ZN30TvSetupVisibleWirelessNetworks4ExitEv");
    real_wifi_action=lsym("_ZN30TvSetupVisibleWirelessNetworks18ProcessActionEventEP13SiActionEvent");
    real_wifi_creator=lsym("_ZN34VisibleWirelessNetworksCellCreator6CreateEP7TmkCore");
    real_toggle=lsym("_ZN22TvAtlasBaseChannelList30ToggleCurrentChannelPrimaryBitEv");
    real_channel_key=lsym("_ZN21TvSettingsChannelList15ProcessKeyEventEP10SiKeyEvent");
    real_query_open=lsym("_ZN27TvModelListWindowedBusQuery4OpenEmmP23TvBusQueryWindowSpecTmkPK28TvBusQueryWindowFocusInfoTmk9TmkString");
    if((uintptr_t)real_channel_enter!=0x1084bbcu || (uintptr_t)real_wifi_enter!=0xef6fc0u ||
       (uintptr_t)real_query_open!=0x1bb2c28u || (uintptr_t)real_wifi_creator!=0xef75ccu)return;
    uintptr_t first=0x2e21000u,last=first+0x110f94u;
    long page=sysconf(_SC_PAGESIZE);uintptr_t start=first&~((uintptr_t)page-1);
    if(mprotect((void*)start,last-start,PROT_READ|PROT_WRITE))return;
    unsigned patched=0;
    for(uintptr_t *slot=(uintptr_t*)first;slot<(uintptr_t*)last;slot++){
        uintptr_t replacement=list_replacement(*slot);
        if(replacement){*slot=replacement;patched++;}
    }
    const char *tables[]={"_ZTV21TvSettingsChannelList","_ZTV30TvSetupVisibleWirelessNetworks"};
    for(unsigned i=0;i<2;i++){
        uintptr_t *table=lsym(tables[i]);if(!table)continue;
        for(unsigned j=0;j<256;j++){
            uintptr_t replacement=list_replacement(table[j]);if(!replacement)continue;
            if(!mprotect((void*)((uintptr_t)(table+j)&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE)){
                table[j]=replacement;patched++;
            }
        }
    }
    fprintf(stderr,"OPENTE3_LIBRARY_LIST hooks=%u\n",patched);
}
