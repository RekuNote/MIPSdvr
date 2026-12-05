/* Original Premiere SD live installer, gated to a volatile USB session.
 * Lists and keyboard are the existing original firmware widgets. Progress
 * uses TvSetupGettingInfo's document and TvProgressControl/Step/Model.
 * No pixel, font, layout, or software replacement screen is implemented here.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <limits.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

typedef uint32_t Word;
static void *progress_screen,*progress_control,*progress_model,*progress_timer;
static int enabled,progress_revision=-1,reentering;
static void *progress_steps[5];
static unsigned progress_step_count;
static int progress_entering,progress_busy;
static void progress_tick(void*,void*);
static void (*tick_listener)(void*,void*)=progress_tick;
/* Added step views are children of the native control, while their text
 * models belong to the step document's CylonBuilder. The control destroys
 * its step array BEFORE its child container. Hold the steps until that
 * entire native destructor has returned, so its children retain live models. */
static struct ProgressOwner {void *control,*steps[5];unsigned count,generation,depth;} progress_owners[8];
static unsigned progress_generation;
/* Atlas releases its document before destroying the assembled child tree.
 * The document's builder owns models used throughout that tree, including
 * static progress-control layouts. Keep it through the whole screen dtor. */
static struct ProgressScreenOwner {void *screen,*document;unsigned generation,depth;} progress_screen_owners[8];
static unsigned progress_screen_generation;
static time_t reenter_at;
static void *S(const char *name){return dlsym(RTLD_DEFAULT,name);}
static void down(void *p){if(p)((void(*)(void*))S("_ZN7TmkCore7DownRefEv"))(p);}
static void retain(void *p){if(p)__sync_add_and_fetch((Word*)p+2,1);}
static void *make(unsigned n){return ((void*(*)(unsigned))S("_ZN7TmkCorenwEj"))(n);}
static void str_init(void *p,const char *s){((void(*)(void*,const char*))S("_ZN9TmkStringC1EPKc"))(p,s);}
static void str_done(void *p){((void(*)(void*))S("_ZN9TmkStringD1Ev"))(p);}
static void set_string(void *p,const char *s){((void(*)(void*,const char*))S("_ZN9TmkStringaSEPKc"))(p,s);}
static int http(const char *path,const char *body,char *reply,size_t capacity){
    int fd=socket(AF_INET,SOCK_STREAM,0);if(fd<0)return 0;
    struct timeval timeout={0,250000};setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof timeout);setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof timeout);
    struct sockaddr_in a={0};a.sin_family=AF_INET;a.sin_port=htons(11417);a.sin_addr.s_addr=htonl(0x0a000202);
    if(connect(fd,(void*)&a,sizeof a)){close(fd);return 0;}
    char head[256];size_t length=body?strlen(body):0;
    int n=snprintf(head,sizeof head,"%s %s HTTP/1.0\r\nContent-Length: %u\r\n\r\n",body?"POST":"GET",path,(unsigned)length);
    if(send(fd,head,n,0)!=n || (length && send(fd,body,length,0)!=(ssize_t)length)){close(fd);return 0;}
    size_t used=0;ssize_t got;
    while(used+1<capacity && (got=recv(fd,reply+used,capacity-used-1,0))>0)used+=(size_t)got;
    close(fd);reply[used]=0;char *p=strstr(reply,"\r\n\r\n");
    if(!p || !strstr(reply," 200 "))return 0;
    p+=4;memmove(reply,p,strlen(p)+1);return 1;
}
static int screen_kind(char *kind,size_t capacity){
    return http("/live/screen",NULL,kind,capacity) &&
        (!strcmp(kind,"input") || !strcmp(kind,"list") || !strcmp(kind,"progress"));
}

/* The existing SiHost boundary runs BEFORE the requested screen is created.
 * Every request, including TiVo/Guide/LiveTV/back teleports, is redirected to
 * a controller-owned SD screen. There is no allowed Central request. The
 * live launch also omits HaxeHost, so no HD Central app can be created.
 */
int opentivo_live_installer_redirect(void *request){
    if(!enabled)return 0;
    char kind[256];if(!screen_kind(kind,sizeof kind))strcpy(kind,"list");
    const char *name="TvSetupVisibleWirelessNetworks";
    if(!strcmp(kind,"input"))name="TvSetupEnterName";
    else if(!strcmp(kind,"progress"))name="TvSetupGettingInfo";
    else{
        int (*arm)(void)=S("opentivo_library_list_arm");
        if(!arm || arm()!=2){fputs("OPENTIVO_LIVE list arm unavailable\n",stderr);return 0;}
    }
    set_string((char*)request+16,"atlas_setup");set_string((char*)request+20,name);
    reentering=0;
    fprintf(stderr,"OPENTIVO_LIVE screen=%s\n",name);
    return 1;
}
int opentivo_live_installer_poll(const char *current){
    if(!enabled || progress_entering)return 0;
    char kind[256];if(!screen_kind(kind,sizeof kind))return 0;
    if(!strcmp(kind,current)){char ack[256];http("/entered","",ack,sizeof ack);return 0;}
    if(!reentering || time(NULL)-reenter_at>3){
        reentering=1;
        reenter_at=time(NULL);
        const char *fsm=!strcmp(kind,"input")?"TvSetupDeviceNameFsm":!strcmp(kind,"progress")?"TvSetupServiceConnectionsFsm":"TvSetupBeginningScreensFsm";
        Word name[2]={0};str_init(name,fsm);
        fprintf(stderr,"OPENTIVO_LIVE transition=%s->%s fsm=%s\n",current,kind,fsm);
        ((void(*)(const void*,void*,void*))S("_ZN10SiHostUtil15ReplaceFsmStackERK9TmkStringP14TvIdlStructTmkP26TvModelDictionaryIdToModel"))(name,NULL,NULL);
        str_done(name);
        const char *begin=!strcmp(kind,"input")?"TvSetupDeviceName:start":!strcmp(kind,"progress")?"TvSetupServiceConnections:startConnection1":"global:start";
        str_init(name,begin);
        ((void(*)(void*,const void*,unsigned char))S("_ZN10SiHostUtil16DispatchFsmEventEP7TmkCoreRK9TmkStringb"))(NULL,name,0);
        str_done(name);
    }
    return 1;
}
int opentivo_live_installer_command(void *command,const char *event){
    (void)command;if(!enabled)return 0;
    if(event && (!strcmp(event,"global:back") || strstr(event,":Back"))){char ack[256];http("/back","",ack,sizeof ack);}
    /* No stock FSM action may leave the installer. Widget actions (selecting
     * a list row / keyboard character) use their original component handlers.
     */
    return 1;
}

struct ProgressFrame {int revision,current,failed;unsigned percent,count;char *title,*task,*steps[5];};
static int number(const char *text,long minimum,long maximum,long *value){
    char *end;errno=0;long parsed=strtol(text,&end,10);
    if(errno || end==text || *end || parsed<minimum || parsed>maximum)return 0;
    *value=parsed;return 1;
}
static int progress_frame(char *answer,struct ProgressFrame *frame){
    char *line=strchr(answer,'\n');if(!line)return 0;*line++=0;
    char *f[6]={answer};for(int i=1;i<6;i++){char *p=strchr(f[i-1],'\t');if(!p)return 0;*p++=0;f[i]=p;}
    if(strchr(f[5],'\t'))return 0;
    long revision,current,failed;char *end;errno=0;double percent=strtod(f[2],&end);
    if(errno || end==f[2] || *end || !isfinite(percent) || percent<0 || percent>100 ||
       !number(f[0],0,INT_MAX,&revision) || !number(f[3],0,5,&current) || !number(f[5],0,1,&failed))return 0;
    unsigned count=0;int empty=0;
    for(unsigned i=0;i<5;i++){
        char *next=strchr(line,'\n');if(!next)return 0;*next++=0;
        if(strchr(line,'\t') || strchr(line,'\r'))return 0;
        frame->steps[i]=line;
        if(!*line)empty=1;else{if(empty)return 0;count++;}
        line=next;
    }
    if(*line || !count || current>(long)count)return 0;
    frame->revision=(int)revision;frame->current=(int)current;frame->failed=(int)failed;
    frame->percent=(unsigned)percent;frame->count=count;frame->title=f[1];frame->task=f[4];return 1;
}
static void step_visible(void *step,int visible){
    /* Exact original AddStep23ab650 obtains GetDocument23ac7cc and adds
     * that document's root component at0x68. Keep these original children. */
    void *doc=NULL;((void(*)(void*,void*))S("_ZNK14TvProgressStep11GetDocumentEv"))(&doc,step);
    if(doc){void *root=(void*)(uintptr_t)((Word*)doc)[26];if(root)((void(*)(void*,unsigned char))S("_ZN11SiComponent10SetVisibleEb"))(root,(unsigned char)visible);down(doc);}
}
static int step_registered(void *step){
    /* Original UpdateDynamicInfo23aab74 walks the control's retained step
     * array at0x12c with its uint16 count at0x132. Re-entering an existing
     * document must not append its same native children for a second time. */
    unsigned count=*(uint16_t*)((char*)progress_control+0x132);
    Word *items=(void*)(uintptr_t)((Word*)progress_control)[0x12c/4];
    if(count>64 || (count && !items))return 0;
    for(unsigned i=0;i<count;i++)if((void*)(uintptr_t)items[i]==step)return 1;
    return 0;
}
static int pin_progress_steps(void){
    struct ProgressOwner *owner=NULL;
    for(unsigned i=0;i<8;i++)if(progress_owners[i].control==progress_control){owner=&progress_owners[i];break;}
    if(!owner){
        for(unsigned i=0;i<8;i++)if(!progress_owners[i].control){owner=&progress_owners[i];break;}
        if(!owner)return 0;
        memset(owner,0,sizeof *owner);owner->control=progress_control;owner->generation=++progress_generation;
    }
    for(unsigned i=0;i<progress_step_count;i++){
        void *step=progress_steps[i];unsigned found=0;
        for(unsigned n=0;n<owner->count;n++)if(owner->steps[n]==step)found=1;
        if(found)continue;
        if(owner->count==5)return 0;
        retain(step);owner->steps[owner->count++]=step;
        void *doc=NULL;((void(*)(void*,void*))S("_ZNK14TvProgressStep11GetDocumentEv"))(&doc,step);
        void *root=doc?(void*)(uintptr_t)((Word*)doc)[26]:NULL;
        fprintf(stderr,"OPENTIVO_LIVE step_pin generation=%u control=%p step=%p doc=%p root=%p\n",owner->generation,owner->control,step,doc,root);
        down(doc);
    }
    return 1;
}
static void progress_control_destroy(void *self,int deleting){
    struct ProgressOwner *owner=NULL;unsigned generation=0;
    for(unsigned i=0;i<8;i++)if(progress_owners[i].control==self){owner=&progress_owners[i];generation=owner->generation;owner->depth++;break;}
    ((void(*)(void*))(deleting?0x23ab9d8:0x23abb08))(self);
    /* A deleting destructor may invoke its nondeleting counterpart. Nested
     * entries keep the same generation pinned until the outermost returns. */
    if(owner && owner->control==self && owner->generation==generation && !--owner->depth){
        void *steps[5];unsigned count=owner->count;memcpy(steps,owner->steps,sizeof steps);
        memset(owner,0,sizeof *owner);
        fprintf(stderr,"OPENTIVO_LIVE step_release generation=%u count=%u\n",generation,count);
        for(unsigned i=0;i<count;i++)down(steps[i]);
    }
}
static void progress_control_d0(void *self){progress_control_destroy(self,1);}
static void progress_control_d1(void *self){progress_control_destroy(self,0);}
static void progress_control_d0_32(void *self){progress_control_d0((char*)self-32);}
static void progress_control_d0_36(void *self){progress_control_d0((char*)self-36);}
static void progress_control_d1_32(void *self){progress_control_d1((char*)self-32);}
static void progress_control_d1_36(void *self){progress_control_d1((char*)self-36);}
static int pin_progress_document(void *screen,void *document){
    struct ProgressScreenOwner *owner=NULL;
    for(unsigned i=0;i<8;i++)if(progress_screen_owners[i].screen==screen){owner=&progress_screen_owners[i];break;}
    if(owner)return owner->document==document;
    for(unsigned i=0;i<8;i++)if(!progress_screen_owners[i].screen){owner=&progress_screen_owners[i];break;}
    if(!owner)return 0;
    retain(document);owner->screen=screen;owner->document=document;owner->generation=++progress_screen_generation;
    fprintf(stderr,"OPENTIVO_LIVE document_pin generation=%u screen=%p doc=%p\n",owner->generation,screen,document);
    return 1;
}
static void progress_screen_destroy(void *self,int deleting){
    struct ProgressScreenOwner *owner=NULL;unsigned generation=0;
    for(unsigned i=0;i<8;i++)if(progress_screen_owners[i].screen==self){owner=&progress_screen_owners[i];generation=owner->generation;owner->depth++;break;}
    ((void(*)(void*))(deleting?0x1156ec0:0x11565b0))(self);
    if(owner && owner->screen==self && owner->generation==generation && !--owner->depth){
        void *document=owner->document;memset(owner,0,sizeof *owner);
        fprintf(stderr,"OPENTIVO_LIVE document_release generation=%u\n",generation);
        down(document);
    }
}
static void progress_screen_d0(void *self){progress_screen_destroy(self,1);}
static void progress_screen_d1(void *self){progress_screen_destroy(self,0);}
static void progress_screen_d0_32(void *self){progress_screen_d0((char*)self-32);}
static void progress_screen_d0_36(void *self){progress_screen_d0((char*)self-36);}
static void progress_screen_d0_288(void *self){progress_screen_d0((char*)self-288);}
static void progress_screen_d0_448(void *self){progress_screen_d0((char*)self-448);}
static void progress_screen_d1_32(void *self){progress_screen_d1((char*)self-32);}
static void progress_screen_d1_36(void *self){progress_screen_d1((char*)self-36);}
static void progress_screen_d1_288(void *self){progress_screen_d1((char*)self-288);}
static void progress_screen_d1_448(void *self){progress_screen_d1((char*)self-448);}
static void progress_refresh(void){
    if(!progress_screen || !progress_control || !progress_model || !progress_step_count)return;
    void *owner=progress_screen;
    char answer[8192];if(!http("/live/progress",NULL,answer,sizeof answer))return;
    struct ProgressFrame frame={0};if(owner!=progress_screen || !progress_frame(answer,&frame) ||
        frame.count>progress_step_count || frame.revision==progress_revision)return;
    Word *status=((Word**)progress_model)[3];if(!status)return;
    for(unsigned i=0;i<progress_step_count;i++){
        set_string((char*)progress_steps[i]+16,frame.steps[i]);step_visible(progress_steps[i],i<frame.count);
    }
    Word text[2]={0};str_init(text,frame.title);((void(*)(void*,const void*))S("_ZN11AtlasScreen8SetTitleERK9TmkString"))(progress_screen,text);str_done(text);
    status[4]=(Word)frame.current;
    ((unsigned char*)status)[20]=0;((unsigned char*)status)[28]=(unsigned char)frame.failed;status[8]=0;
    ((unsigned char*)status)[37]=(unsigned char)frame.percent;
    str_init(text,frame.task);((void(*)(void*,const void*))S("_ZN17TvProgressControl15SetOptionalTextERK9TmkString"))(progress_control,text);str_done(text);
    progress_revision=frame.revision;
    ((void(*)(void*))S("_ZN15TvProgressModel21NotifyChangeListenersEv"))(progress_model);
}
static void progress_tick(void *unused,void *event){
    (void)unused;(void)event;
    if(progress_entering || progress_busy || !progress_screen)return;
    progress_busy=1;
    if(!opentivo_live_installer_poll("progress"))progress_refresh();
    progress_busy=0;
}
static void progress_release(void){
    void *timer=progress_timer,*control=progress_control,*model=progress_model;
    /* Invalidate callbacks before native detach/destruction can notify them. */
    progress_timer=progress_screen=progress_control=progress_model=NULL;
    progress_revision=-1;progress_step_count=0;memset(progress_steps,0,sizeof progress_steps);
    if(timer){
        ((void(*)(void*))S("_ZN8TmkTimer4StopEv"))(timer);
        /* Native TmkTimer's destructor asserts if listeners remain. Its
         * dispatch holds an event reference until this callback returns. */
        ((void(*)(void*,void*))S("_ZN8TmkTimer14RemoveListenerEP20TmkListenerInterfaceI13TmkTimerEventE"))(timer,&tick_listener);
        down(timer);
    }
    if(control)((void(*)(void*,void*))S("_ZN17TvProgressControl16SetProgressModelEP15TvProgressModel"))(control,NULL);
    down(model);
}
static int progress_enter(void *self){
    progress_entering=1;progress_release();
    void *doc=NULL;
    ((void(*)(void*,void*))S("_ZN26TvSetupGettingInfoDocument3GetEP10TmkMempool"))(&doc,((void**)self)[1]);
    if(!doc){progress_entering=0;return 1;}
    if(!pin_progress_document(self,doc)){down(doc);progress_entering=0;return 1;}
    retain(doc);down(((void**)self)[142]);((void**)self)[142]=doc;down(doc);
    int result=((int(*)(void*,void*))S("_ZN11AtlasScreen8AssembleEPK19AtlasScreenDocument"))(self,doc);
    if(result){progress_entering=0;return result;}
    ((void(*)(void*))S("_ZN11AtlasScreen5EnterEv"))(self);
    progress_screen=self;progress_control=(void*)(uintptr_t)((Word*)doc)[71];progress_revision=-1;
    /* C2 constructs TmkListenersGeneric at +16: its four-byte header and
     * 16-byte TmkGenericIntArray extend through byte 35, not byte 31. */
    progress_model=make(36);((void(*)(void*))S("_ZN15TvProgressModelC2Ev"))(progress_model);retain(progress_model);
    /* Keep this display-only model separate from the screen's service-call
     * model field. Native teardown treats that field as the larger setup
     * connection model, which must remain unconfigured in a live installer.
     */
    void *status=NULL;((void(*)(void*,unsigned))S("_ZN14TvIdlStructTmk6CreateEm"))(&status,0x298a0);
    ((void**)progress_model)[3]=status;
    ((void(*)(void*,void*))S("_ZN17TvProgressControl16SetProgressModelEP15TvProgressModel"))(progress_control,progress_model);
    {
        for(unsigned group=85;group<=86 && progress_step_count<5;group++){
            unsigned char *array=(void*)(uintptr_t)((Word*)doc)[group];if(!array)continue;
            unsigned length=*(uint16_t*)(array+10),stride=*(uint16_t*)(array+12);
            fprintf(stderr,"OPENTIVO_LIVE step_group field=%u count=%u stride=%u\n",group,length,stride);
            if(length>64 || stride<sizeof(Word) || stride>256)continue;
            unsigned char *base=array[15]?*(unsigned char**)(array+4):array+4;
            for(unsigned n=0;n<length && progress_step_count<5;n++){
                void *step=*(void**)(base+n*stride);int duplicate=0;
                if(!step)continue;
                for(unsigned p=0;p<progress_step_count;p++)if(progress_steps[p]==step)duplicate=1;
                if(!duplicate)progress_steps[progress_step_count++]=step;
            }
        }
        fprintf(stderr,"OPENTIVO_LIVE document_owned_steps=%u\n",progress_step_count);
        if(!pin_progress_steps()){
            fputs("OPENTIVO_LIVE step owner capacity unavailable\n",stderr);
            progress_release();progress_entering=0;return 1;
        }
        /* Use the original document-owned step objects. The control also
         * stores them, but destroys that array before its child container.
         * An independently allocated step can free its view too early;
         * the stock document arrays keep every child alive through teardown.
         */
        for(unsigned i=0;i<progress_step_count;i++){
            void *step=progress_steps[i];
            set_string((char*)step+16,"");
            if(!step_registered(step))((void(*)(void*,void*))S("_ZN17TvProgressControl7AddStepEP14TvProgressStep"))(progress_control,step);
            step_visible(step,0);
        }
    }
    ((void(*)(void*,unsigned char))S("_ZN17TvProgressControl15ShowProgressBarEb"))(progress_control,1);
    ((void(*)(void*,unsigned char))S("_ZN11SiComponent10SetVisibleEb"))((void*)(uintptr_t)((Word*)doc)[72],0);
    progress_timer=make(128);((void(*)(void*))S("_ZN8TmkTimerC1Ev"))(progress_timer);retain(progress_timer);
    uint64_t delay=0;((void(*)(void*,int,int))S("_ZN7TmkTime22SecondsAndMicrosecondsEii"))(&delay,0,500000);
    ((void(*)(void*,const void*))S("_ZN8TmkTimer8SetDelayERK7TmkTime"))(progress_timer,&delay);
    ((void(*)(void*,unsigned char))S("_ZN8TmkTimer12SetRepeatingEb"))(progress_timer,1);
    ((void(*)(void*,void*))S("_ZN8TmkTimer11AddListenerEP20TmkListenerInterfaceI13TmkTimerEventE"))(progress_timer,&tick_listener);
    /* Paint without polling/ReplaceFsmStack while this Enter callback is
     * still on the stack. The first timer tick owns any destination change. */
    progress_refresh();
    ((void(*)(void*))S("_ZN8TmkTimer5StartEv"))(progress_timer);progress_entering=0;
    fprintf(stderr,"OPENTIVO_LIVE native_getting_setup_info_progress\n");return 0;
}
static int progress_exit(void *self){
    /* A delayed Exit from an old instance must not detach a newer screen. */
    if(self==progress_screen)progress_release();
    return ((int(*)(void*))S("_ZN11AtlasScreen4ExitEv"))(self);
}
static int progress_key(void *self,void *event){
    /* Use the verified original base key dispatcher, not a guessed LEFT
     * enum. Its Back reaches the live command gate; stock FSM actions stay
     * suppressed there, and the controller declines Back during installation. */
    return ((int(*)(void*,void*))S("_ZN11AtlasScreen15ProcessKeyEventEP10SiKeyEvent"))(self,event);
}
static int progress_key_thunk(void *self,void *event){return progress_key((char*)self-32,event);}
static int live_bootstrap(void *pool){
    void (*set_mode)(unsigned,void*)=S("_Z15SetActiveUiModemP10TmkMempool");
    if(set_mode)set_mode(0,pool);
    ((void(*)(void))S("_ZN22TvFsmHostServiceClient5ClearEv"))();
    fprintf(stderr,"OPENTIVO_LIVE direct_setup_bootstrap\n");
    return ((int(*)(const char*,const char*,void*))S("_ZN22TvFsmHostServiceClient4PushEPKcS1_P14TvIdlStructTmk"))("TvSetupBeginningScreensFsm","global:start",NULL);
}
static uintptr_t replacement(uintptr_t value){
    if(value==0x180dd28)return (uintptr_t)live_bootstrap;
    if(value==0x11566c4)return (uintptr_t)progress_enter;
    if(value==0x1156fe4)return (uintptr_t)progress_exit;
    if(value==0x11577e0)return (uintptr_t)progress_key;
    if(value==0x11577c0)return (uintptr_t)progress_key_thunk;
    if(value==0x1156ec0)return (uintptr_t)progress_screen_d0;
    if(value==0x11565b0)return (uintptr_t)progress_screen_d1;
    if(value==0x1156ea0)return (uintptr_t)progress_screen_d0_32;
    if(value==0x1156e80)return (uintptr_t)progress_screen_d0_36;
    if(value==0x1156e60)return (uintptr_t)progress_screen_d0_288;
    if(value==0x1156e40)return (uintptr_t)progress_screen_d0_448;
    if(value==0x1156590)return (uintptr_t)progress_screen_d1_32;
    if(value==0x1156570)return (uintptr_t)progress_screen_d1_36;
    if(value==0x1156550)return (uintptr_t)progress_screen_d1_288;
    if(value==0x1156530)return (uintptr_t)progress_screen_d1_448;
    if(value==0x23ab9d8)return (uintptr_t)progress_control_d0;
    if(value==0x23abb08)return (uintptr_t)progress_control_d1;
    if(value==0x23ab9b8)return (uintptr_t)progress_control_d0_32;
    if(value==0x23ab998)return (uintptr_t)progress_control_d0_36;
    if(value==0x23abae8)return (uintptr_t)progress_control_d1_32;
    if(value==0x23abac8)return (uintptr_t)progress_control_d1_36;
    return 0;
}
__attribute__((constructor)) static void install_live_installer(void){
    if(!getenv("OPENTIVO_LIVE_INSTALLER"))return;
    if((uintptr_t)S("_ZN18TvSetupGettingInfo5EnterEv")!=0x11566c4 ||
       (uintptr_t)S("_ZN17TvProgressControl7AddStepEP14TvProgressStep")!=0x23ab650 ||
       (uintptr_t)S("_ZNK14TvProgressStep11GetDocumentEv")!=0x23ac7cc ||
       (uintptr_t)S("_ZN11AtlasScreen15ProcessKeyEventEP10SiKeyEvent")!=0x19dbe18 ||
       (uintptr_t)S("_ZN18TvSetupGettingInfoD0Ev")!=0x1156ec0 ||
       (uintptr_t)S("_ZN18TvSetupGettingInfoD1Ev")!=0x11565b0 ||
       (uintptr_t)S("_ZThn32_N18TvSetupGettingInfoD0Ev")!=0x1156ea0 ||
       (uintptr_t)S("_ZThn36_N18TvSetupGettingInfoD0Ev")!=0x1156e80 ||
       (uintptr_t)S("_ZThn288_N18TvSetupGettingInfoD0Ev")!=0x1156e60 ||
       (uintptr_t)S("_ZThn448_N18TvSetupGettingInfoD0Ev")!=0x1156e40 ||
       (uintptr_t)S("_ZThn32_N18TvSetupGettingInfoD1Ev")!=0x1156590 ||
       (uintptr_t)S("_ZThn36_N18TvSetupGettingInfoD1Ev")!=0x1156570 ||
       (uintptr_t)S("_ZThn288_N18TvSetupGettingInfoD1Ev")!=0x1156550 ||
       (uintptr_t)S("_ZThn448_N18TvSetupGettingInfoD1Ev")!=0x1156530 ||
       (uintptr_t)S("_ZN17TvProgressControlD0Ev")!=0x23ab9d8 ||
       (uintptr_t)S("_ZN17TvProgressControlD1Ev")!=0x23abb08 ||
       (uintptr_t)S("_ZThn32_N17TvProgressControlD0Ev")!=0x23ab9b8 ||
       (uintptr_t)S("_ZThn36_N17TvProgressControlD0Ev")!=0x23ab998 ||
       (uintptr_t)S("_ZThn32_N17TvProgressControlD1Ev")!=0x23abae8 ||
       (uintptr_t)S("_ZThn36_N17TvProgressControlD1Ev")!=0x23abac8)return;
    const char *required[]={"_ZN10SiHostUtil15ReplaceFsmStackERK9TmkStringP14TvIdlStructTmkP26TvModelDictionaryIdToModel", "_ZN15TvProgressModel21NotifyChangeListenersEv", "_ZN11AtlasScreen4ExitEv", "_ZN11SiComponent10SetVisibleEb", "_ZN8TmkTimer14RemoveListenerEP20TmkListenerInterfaceI13TmkTimerEventE"};
    for(unsigned i=0;i<sizeof required/sizeof *required;i++)if(!S(required[i])){fprintf(stderr,"OPENTIVO_LIVE missing_symbol=%s\n",required[i]);return;}
    long page=sysconf(_SC_PAGESIZE);unsigned count=0;
    uintptr_t first=0x2e21000u,last=first+0x110f94u,start=first&~((uintptr_t)page-1);
    if(mprotect((void*)start,last-start,PROT_READ|PROT_WRITE))return;
    for(uintptr_t *p=(void*)first;p<(uintptr_t*)last;p++){uintptr_t next=replacement(*p);if(next){*p=next;count++;}}
    uintptr_t *vtable=S("_ZTV18TvSetupGettingInfo");
    for(unsigned i=0;vtable && i<94;i++){uintptr_t next=replacement(vtable[i]);if(next && !mprotect((void*)((uintptr_t)(vtable+i)&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE)){vtable[i]=next;count++;}}
    vtable=S("_ZTV17TvProgressControl");
    for(unsigned i=0;vtable && i<52;i++){uintptr_t next=replacement(vtable[i]);if(next && !mprotect((void*)((uintptr_t)(vtable+i)&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE)){vtable[i]=next;count++;}}
    enabled=count>0;fprintf(stderr,"OPENTIVO_LIVE native_hooks=%u\n",count);
}
