/* Premiere 20.7.4d.RC15: reuse TvSetupEnterName, its original SD resources,
 * text field and keyboard. Host adapter supplies connection state only.
 * No executable instructions or original resources are modified on disk.
 * IDA: HandleEnter 235b708, Enter 11490f8, field doc[73], keyboard doc[75]. */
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

static void *screen,*timer;
static int revision=-1,editable,password,focus_pending;
/* First run (OPENTE3_FIRST_RUN_NATIVE): every SD entry opens the setup screen.
 * Settings > MIPSdvr > Add Jellyfin Server (OPENTE3_FIRST_RUN_ARMABLE): only
 * the next SD entry after opentivo_first_run_arm(); otherwise every hooked
 * method runs the original (e.g. naming the DVR), unchanged. */
static int armed,on_demand;
static time_t armed_at;
void opentivo_first_run_arm(void){armed=1;armed_at=time(NULL);}
/* An arm that no screen entry used within 15 seconds lapses. */
static int is_armed(void){
    if(armed && on_demand && time(NULL)-armed_at>15)armed=0;
    return armed;
}
static int (*original_enter)(void*);
static int (*original_exit)(void*);
static int (*original_handle)(void*,void*);
static int (*original_key)(void*,void*);
static void *tmk;
static int action(void *self,void *event);
static void *sym(const char *n){void *p=dlsym(RTLD_DEFAULT,n);return p?p:dlsym(tmk,n);}
typedef void (*One)(void*);
typedef void (*TextSet)(void*,const void*);
static void string_set(void *p,const char *s){((void(*)(void*,const char*))sym("_ZN9TmkStringaSEPKc"))(p,s);}
static void set_text(void *widget,const char *value){
    if(!widget)return;
    uint32_t text[2]={0};((void(*)(void*,const char*))sym("_ZN9TmkStringC1EPKc"))(text,value);
    ((TextSet)sym("_ZN15SiTextComponent7SetTextERK9TmkString"))(widget,text);
    ((One)sym("_ZN9TmkStringD1Ev"))(text);
}
static void title(const char *value){
    uint32_t text[2]={0};((void(*)(void*,const char*))sym("_ZN9TmkStringC1EPKc"))(text,value);
    ((TextSet)sym("_ZN11AtlasScreen8SetTitleERK9TmkString"))(screen,text);
    ((One)sym("_ZN9TmkStringD1Ev"))(text);
}
/* The setup HTTP server is local. Each request has a short timeout, and all
 * internet/Jellyfin work is asynchronous in that server, outside the UI. */
static int http(const char *path,const char *body,char *reply,size_t size){
    int fd=socket(AF_INET,SOCK_STREAM,0);if(fd<0)return 0;
    struct timeval timeout={0,250000};setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof timeout);setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof timeout);
    struct sockaddr_in a;memset(&a,0,sizeof a);a.sin_family=AF_INET;a.sin_port=htons(11417);a.sin_addr.s_addr=htonl(0x0a000202);
    if(connect(fd,(struct sockaddr*)&a,sizeof a)){close(fd);return 0;}
    char head[256];size_t length=body?strlen(body):0;
    int n=snprintf(head,sizeof head,"%s %s HTTP/1.0\r\nContent-Length: %u\r\nContent-Type: text/plain; charset=utf-8\r\nX-OpenTiVo-Revision: %d\r\n\r\n",body?"POST":"GET",path,(unsigned)length,revision);
    if(n<0 || (size_t)n>=sizeof head){close(fd);return 0;}
    if(send(fd,head,n,0)!=n){close(fd);return 0;}
    if(length && send(fd,body,length,0)!=(ssize_t)length){close(fd);return 0;}
    size_t at=0;ssize_t got;
    while(at+1<size && (got=recv(fd,reply+at,size-at-1,0))>0)at+=(size_t)got;
    close(fd);reply[at]=0;
    char *start=strstr(reply,"\r\n\r\n");if(!start || !strstr(reply," 200 "))return 0;
    start+=4;memmove(reply,start,strlen(start)+1);return 1;
}
/* Installed first boot shares the existing original list/keyboard routing
 * hooks with USB setup. Weak definitions let the USB-only combined adapter's
 * original progress/router implementations take precedence unchanged. The
 * ordinary user adapter needs no change and no new renderer is introduced. */
static int wizard_enabled(void){return getenv("OPENTE3_FIRST_RUN_NATIVE") && !getenv("OPENTIVO_LIVE_INSTALLER");}
static int wizard_pending;
static time_t wizard_transition_at;
static char wizard_kind[8];
static int wizard_screen(char *kind,size_t size){
    /* http buffers the complete response before stripping its headers. The
     * controller's ordinary HTTP headers do not fit in the small kind field. */
    char response[512];
    if(!wizard_enabled() || !http("/live/screen",NULL,response,sizeof response) ||
       (strcmp(response,"list") && strcmp(response,"input")) || strlen(response)>=size)return 0;
    snprintf(kind,size,"%s",response);return 1;
}
__attribute__((weak)) int opentivo_live_installer_redirect(void *request){
    char kind[64];if(!wizard_screen(kind,sizeof kind))return 0;
    if(!strcmp(kind,"list")){
        int (*arm)(void)=(int(*)(void))dlsym(RTLD_DEFAULT,"opentivo_library_list_arm");
        if(!arm || arm()!=2)return 0;
    }
    string_set((char*)request+16,"atlas_setup");
    string_set((char*)request+20,!strcmp(kind,"list")?"TvSetupVisibleWirelessNetworks":"TvSetupEnterName");
    wizard_pending=0;wizard_kind[0]=0;return 1;
}
__attribute__((weak)) int opentivo_live_installer_poll(const char *current){
    char kind[64];if(!wizard_screen(kind,sizeof kind))return 0;
    if(!strcmp(kind,current)){
        char ack[512];wizard_pending=0;wizard_kind[0]=0;http("/entered","",ack,sizeof ack);return 0;
    }
    /* The original list's row callback refreshes synchronously after POST.
     * Defer the first mismatch to its next timer tick so that callback and
     * the native screen's Enter can return before their document is freed. */
    if(!wizard_pending || strcmp(wizard_kind,kind)){
        wizard_pending=1;snprintf(wizard_kind,sizeof wizard_kind,"%s",kind);return 1;
    }
    if(wizard_pending==2 && time(NULL)-wizard_transition_at<3)return 1;
    wizard_pending=2;wizard_transition_at=time(NULL);
    uint32_t name[2]={0};
    const char *fsm=!strcmp(kind,"input")?"TvSetupDeviceNameFsm":"TvSetupBeginningScreensFsm";
    ((void(*)(void*,const char*))sym("_ZN9TmkStringC1EPKc"))(name,fsm);
    ((void(*)(const void*,void*,void*))sym("_ZN10SiHostUtil15ReplaceFsmStackERK9TmkStringP14TvIdlStructTmkP26TvModelDictionaryIdToModel"))(name,NULL,NULL);
    ((One)sym("_ZN9TmkStringD1Ev"))(name);
    ((void(*)(void*,const char*))sym("_ZN9TmkStringC1EPKc"))(name,!strcmp(kind,"input")?"TvSetupDeviceName:start":"global:start");
    ((void(*)(void*,const void*,unsigned char))sym("_ZN10SiHostUtil16DispatchFsmEventEP7TmkCoreRK9TmkStringb"))(NULL,name,0);
    ((One)sym("_ZN9TmkStringD1Ev"))(name);return 1;
}
__attribute__((weak)) int opentivo_live_installer_command(void *command,const char *event){
    (void)command;if(!wizard_enabled())return 0;
    if(event && (!strcmp(event,"global:back") || strstr(event,":Back"))){char ack[512];http("/back","",ack,sizeof ack);}
    return 1;
}
static void changed(void *listener,void *event){
    if(!screen){((void(*)(void*,void*))0x1148b0c)(listener,event);return;}
    uint32_t *doc=*(uint32_t**)((char*)screen+568);if(!doc)return;
    unsigned before=*(unsigned*)((uintptr_t)doc[75]+288);
    uint32_t text[2]={0};((void(*)(void*,void*))sym("_ZNK15SiTextComponent7GetTextEv"))(text,(void*)(uintptr_t)doc[73]);
    ((TextSet)sym("_ZN16TvSetupEnterName18SetCurrentKeyboardERK9TmkString"))(screen,text);
    ((One)sym("_ZN9TmkStringD1Ev"))(text);
    if(before!=*(unsigned*)((uintptr_t)doc[75]+288))focus_pending=1;
}
static void pre_changed(void *self,void *event){if(!screen)((void(*)(void*,void*))0x1148908)(self,event);}
static void refresh_state(int allow_transition){
    if(!screen)return;
    int (*live_poll)(const char*)=dlsym(RTLD_DEFAULT,"opentivo_live_installer_poll");
    if(allow_transition && live_poll && live_poll("input"))return;
    int apply_focus=focus_pending;focus_pending=0;
    char answer[8192];if(!http("/wire",NULL,answer,sizeof answer))return;
    char *fields[7]={0},*p=answer;fields[0]=p;
    for(int i=1;i<7;i++){p=strchr(p,'\t');if(!p)return;*p++=0;fields[i]=p;}
    char *end=strchr(fields[6],'\n');if(end)*end=0;
    if(on_demand && !strcmp(fields[1],"done")){
        uint32_t back[2]={0};
        ((void(*)(void*,const char*))sym("_ZN9TmkStringC1EPKc"))(back,"global:back");
        ((void(*)(void*,const void*,unsigned char))sym("_ZN10SiHostUtil16DispatchFsmEventEP7TmkCoreRK9TmkStringb"))(screen,back,0);
        ((One)sym("_ZN9TmkStringD1Ev"))(back);return;
    }
    uint32_t *doc=*(uint32_t**)((char*)screen+568);if(!doc)return;
    void *field=(void*)(uintptr_t)doc[73],*keyboard=(void*)(uintptr_t)doc[75];
    int next=atoi(fields[0]);
    if(next!=revision){
        revision=next;editable=atoi(fields[4]);password=atoi(fields[5]);
        title(fields[2]);
        ((void(*)(void*,int))sym("_ZN11SiTextField12SetMaxLengthEi"))(field,!strcmp(fields[1],"local-url")?4096:512);
        ((void(*)(void*,unsigned char))sym("_ZN11SiTextField15SetPasswordModeEb"))(field,(unsigned char)password);
        ((void(*)(void*,unsigned char))sym("_ZN11SiTextField25SetExitPasswordModeOnEditEb"))(field,0);
        ((void(*)(void*,unsigned char))sym("_ZN11SiComponent10SetVisibleEb"))(keyboard,(unsigned char)editable);
        set_text(field,fields[3]);
        if(editable){
            changed(NULL,NULL);
            /* Let the original action and visibility update finish before
             * selecting the active upper/lower keyboard on the next tick. */
            focus_pending=1;
        } else {
            ((void(*)(void*,void*,void*,unsigned))sym("_ZN11SiComponent12RequestFocusEPK4RectPS_j"))((void*)(uintptr_t)doc[71],NULL,NULL,0);
        }
    }
    if(fields[6][0]){
        char *at=fields[6];
        /* Reserved host controls: backspace, submit and clear. */
        while(*at){
            char *control=at;while(*control && *control!='\b' && *control!='\1' && *control!='\2')control++;
            char code=*control;*control=0;
            if(editable && *at){uint32_t s[2]={0};((void(*)(void*,const char*))sym("_ZN9TmkStringC1EPKc"))(s,at);((TextSet)sym("_ZN11SiTextField7AddTextERK9TmkString"))(field,s);((One)sym("_ZN9TmkStringD1Ev"))(s);}
            /* Submit may change the controller's destination. Never keep
             * processing this screen's document/focus after its action. */
            if(code=='\1'){action(screen,NULL);return;}
            if(!code)break;
            if(editable)((One)sym(code=='\2'?"_ZN11SiTextField5ClearEv":"_ZN11SiTextField6DeleteEv"))(field);
            at=control+1;
        }
        changed(NULL,NULL);
    }
    if(apply_focus && editable){
        unsigned index=*(unsigned*)((char*)keyboard+288);
        void *active=(void*)(uintptr_t)doc[index==1?79:78];
        ((void(*)(void*,void*,void*,unsigned))sym("_ZN11SiComponent12RequestFocusEPK4RectPS_j"))(active,NULL,NULL,0);
    }
}
static void refresh(void *unused,void *event){
    (void)unused;(void)event;refresh_state(1);
}
static void (*timer_listener)(void*,void*)=refresh;
static int enter(void *self){
    if(!is_armed())return original_enter(self);
    if(on_demand)armed=0;
    int result=original_enter(self);screen=self;revision=-1;
    uint32_t *doc=*(uint32_t**)((char*)self+568);
    if(!doc){fprintf(stderr,"OPENTIVO_FIRST_RUN missing_document\n");return result;}
    ((void(*)(void*,int))sym("_ZN11SiTextField12SetMaxLengthEi"))((void*)(uintptr_t)doc[73],512);
    if(!timer){
        timer=((void*(*)(unsigned))sym("_ZN7TmkCorenwEj"))(128);
        ((One)sym("_ZN8TmkTimerC1Ev"))(timer);
        uint64_t delay=0;((void(*)(void*,int,int))sym("_ZN7TmkTime22SecondsAndMicrosecondsEii"))(&delay,0,500000);
        ((TextSet)sym("_ZN8TmkTimer8SetDelayERK7TmkTime"))(timer,&delay);
        ((void(*)(void*,unsigned char))sym("_ZN8TmkTimer12SetRepeatingEb"))(timer,1);
        ((void(*)(void*,void*))sym("_ZN8TmkTimer11AddListenerEP20TmkListenerInterfaceI13TmkTimerEventE"))(timer,&timer_listener);
    }
    ((One)sym("_ZN8TmkTimer5StartEv"))(timer);
    /* The controller can advance while Enter is assembling this document.
     * Populate it now, but replace its FSM only on a later timer callback. */
    refresh_state(!getenv("OPENTIVO_LIVE_INSTALLER") && !wizard_enabled());
    char ack[512];http("/entered","",ack,sizeof ack);
    fprintf(stderr,"OPENTIVO_FIRST_RUN original_sd_screen_entered\n");return result;
}
static int leave(void *self){
    if(screen==self){
        if(timer)((One)sym("_ZN8TmkTimer4StopEv"))(timer);
        screen=NULL;
        /* Add Jellyfin Server: leaving the screen cancels unless saved. */
        if(on_demand){char ack[64];http("/left","",ack,sizeof ack);}
    }
    return original_exit(self);
}
static int action(void *self,void *event){
    if(!screen)return self?((int(*)(void*,void*))0x1148e90)(self,event):0;
    char answer[512],input[4097]={0};uint32_t text[2]={0};
    uint32_t *doc=*(uint32_t**)((char*)screen+568);
    if(editable && doc){
        ((void(*)(void*,void*))sym("_ZNK15SiTextComponent7GetTextEv"))(text,(void*)(uintptr_t)doc[73]);
        const char *s=((const char*(*)(const void*))sym("_ZNK9TmkString4Utf8Ev"))(text);if(s)snprintf(input,sizeof input,"%s",s);
        ((One)sym("_ZN9TmkStringD1Ev"))(text);
    }
    http("/submit",input,answer,sizeof answer);memset(input,0,sizeof input);
    /* A live submit can switch from the keyboard to the progress screen.
     * Replacing the FSM here tears down the keyboard while its own action
     * listener is still running. Let the next timer tick do that handoff. */
    if(!getenv("OPENTIVO_LIVE_INSTALLER") && !wizard_enabled())refresh(NULL,NULL);
    return 0;
}
static int key(void *self,void *event){
    if(self!=screen)return original_key(self,event);
    uint32_t *doc=*(uint32_t**)((char*)self+568);
    int code=((int(*)(const void*))sym("_ZNK10SiKeyEvent10GetKeyCodeEv"))(event);
    if(!*((uint32_t*)event+2) && code==27 && doc){((One)sym("_ZN11SiTextField5ClearEv"))((void*)(uintptr_t)doc[73]);return 1;}
    return original_key(self,event);
}
static int action_e70(void *self,void *e){return screen?action((char*)self-36,e):((int(*)(void*,void*))0x1148e70)(self,e);}
static int action_e88(void *self,void *e){return screen?action((char*)self-36,e):((int(*)(void*,void*))0x1148e88)(self,e);}
static int key_thunk(void *self,void *e){return (char*)self-32==(char*)screen?key((char*)self-32,e):((int(*)(void*,void*))0x1149460)(self,e);}
static int handle(void *self,void *request){
    int (*live_redirect)(void*)=dlsym(RTLD_DEFAULT,"opentivo_live_installer_redirect");
    if(live_redirect && live_redirect(request))return original_handle(self,request);
    if(getenv("OPENTIVO_LIVE_INSTALLER")){
        /* Fail closed if an installer component is unavailable: never pass
         * a Central/Guide/LiveTV destination through to native creation. */
        string_set((char*)request+16,"atlas_setup");string_set((char*)request+20,"TvSetupEnterName");
        return original_handle(self,request);
    }
    int (*library_redirect)(void*)=(int(*)(void*))dlsym(RTLD_DEFAULT,"opentivo_library_list_redirect");
    if(library_redirect && library_redirect(request))return original_handle(self,request);
    if(!is_armed() || screen)return original_handle(self,request);
    /* Navigator fields 4 and 5 are native TmkString module/screen names. */
    string_set((char*)request+16,"atlas_setup");string_set((char*)request+20,"TvSetupEnterName");
    return original_handle(self,request);
}
static unsigned redirect(uintptr_t target,uintptr_t replacement){
    FILE *f=fopen("/tvbin/tivoapp","rb");if(!f)return 0;
    unsigned char h[52];if(fread(h,1,52,f)!=52 || memcmp(h,"\177ELF\1\2",6)){fclose(f);return 0;}
    uint32_t off;uint16_t num,names;memcpy(&off,h+32,4);memcpy(&num,h+48,2);memcpy(&names,h+50,2);
    unsigned char sh[40];fseek(f,off+40U*names,SEEK_SET);fread(sh,1,40,f);uint32_t no;memcpy(&no,sh+16,4);unsigned count=0;long page=sysconf(_SC_PAGESIZE);
    for(unsigned i=0;i<num;i++){
        uint32_t idx,addr,size;char name[8]={0};fseek(f,off+40U*i,SEEK_SET);if(fread(sh,1,40,f)!=40)break;
        memcpy(&idx,sh,4);memcpy(&addr,sh+12,4);memcpy(&size,sh+20,4);fseek(f,no+idx,SEEK_SET);fread(name,1,7,f);
        if(strcmp(name,".got") || size>0x400000)continue;
        for(uint32_t j=0;j+4<=size;j+=4){uintptr_t *slot=(uintptr_t*)(uintptr_t)(addr+j);if(*slot!=target)continue;if(!mprotect((void*)((uintptr_t)slot&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE)){*slot=replacement;count++;}}
    }
    fclose(f);return count;
}
__attribute__((constructor)) static void install(void){
    if(!getenv("OPENTE3_SILICON_PRESENT"))return;
    if(getenv("OPENTE3_FIRST_RUN_NATIVE"))armed=1;
    else if(getenv("OPENTE3_FIRST_RUN_ARMABLE"))on_demand=1;
    else return;
    tmk=dlopen("/lib/libtmk.so",RTLD_LAZY);if(!tmk)return;
    original_enter=sym("_ZN16TvSetupEnterName5EnterEv");original_exit=sym("_ZN16TvSetupEnterName4ExitEv");original_handle=sym("_ZN6SiHost11HandleEnterEP19TvNavigatorEnterTmk");original_key=sym("_ZN16TvSetupEnterName15ProcessKeyEventEP10SiKeyEvent");
    if((uintptr_t)original_enter!=0x11490f8 || (uintptr_t)original_handle!=0x235b708 || (uintptr_t)original_key!=0x1149480)return;
    uintptr_t *vt=sym("_ZTV16TvSetupEnterName");unsigned changed_slots=0;long page=sysconf(_SC_PAGESIZE);
    for(unsigned i=0;vt && i<94;i++){
        uintptr_t r=0,v=vt[i];
        if(v==0x11490f8)r=(uintptr_t)enter;else if(v==0x1148dfc)r=(uintptr_t)leave;else if(v==0x1148e90)r=(uintptr_t)action;else if(v==0x1148e70)r=(uintptr_t)action_e70;else if(v==0x1148e88)r=(uintptr_t)action_e88;else if(v==0x1149480)r=(uintptr_t)key;else if(v==0x1149460)r=(uintptr_t)key_thunk;
        if(r && !mprotect((void*)((uintptr_t)(vt+i)&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE)){vt[i]=r;changed_slots++;}
    }
    unsigned got=redirect(0x235b708,(uintptr_t)handle)+redirect(0x1148b0c,(uintptr_t)changed)+redirect(0x1148908,(uintptr_t)pre_changed)+redirect(0x1148e90,(uintptr_t)action);
    fprintf(stderr,"OPENTIVO_FIRST_RUN hooks_vtable=%u hooks_got=%u on_demand=%d\n",changed_slots,got,on_demand);
}
