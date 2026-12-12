/* Original Central view visibility and authenticated removable-release action.
 * Only this exact firmware's checked GOT/vtable data slots are redirected.
 * Polling runs on its Haxe event loop; no replacement menu is rendered. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include "battery_dimming.h"

typedef void (*ViewNew)(void **,void **,void **,void **);
typedef void (*ModelNew)(void **,void **,void **,void **,void **);
typedef void (*GoldAction)(void **,void *,void **,void **);
static ViewNew view_new;
static ModelNew model_new;
static GoldAction gold_action;
static void *central_view,*central_model,*central_timer,*central_controller,*clock_view,*dimming_view;
static void ensure_roots(void);
static int visible(void *view);
static int roots,limited;
static int focus_pending;
static void *gold_button;
static void *gold_display;
static void *guide_button;
static int gold_hidden;
static void *saved_signals[128];
static void *root_creator,*root_ids;
static int saved_ids[64],saved_count;
static char gold_label[192],room_label[128];
static time_t gold_query_retry;
static void *central_task,*central_global;
static void *update_modal,*update_plane;
static void *modal_base_controller,*modal_model_interface,*modal_view_interface;
static void *modal_buttons,*modal_empty,*modal_callback,*modal_button,*modal_model,*modal_view,*modal_controller,*modal_klass,*modal_cookie;
static char update_nonce[33];
static int wifi_update;
static time_t update_opened;
static void (*original_go_back)(void **,void *);
static void (*original_button_activate)(void **,void *,void **);
static void (*original_controller_freeze)(void **,void *);
static void (*original_controller_post)(void **,void *,void **);
static int (*original_controller_frozen)(void *);
static void (*original_clock_view_new)(void **,void **);
static void (*original_clock_animate)(void **,void *,void **,void **,void **);
static double (*original_dimming_alpha)(void *,double);
static int heartbeat_update_hidden,heartbeat_showing,clock_context;
struct Text {int length;const char *data;};
extern int opente3_control_request(const char *path);
void opentivo_host_scene_event(const char *event)
{
    if(!event || (strcmp(event,"atlas-enter") && strcmp(event,"guide-request") && strcmp(event,"guide-enter") && strcmp(event,"guide-exit")))return;
    char path[80];snprintf(path,sizeof path,"/control/host-scene/%s",event);
    opente3_control_request(path);
}
int opentivo_update_gold_focus_blocked(void *display){return gold_hidden && (!display || display==gold_display);}

static void *real_object(void *object)
{
    // Haxe interface delegates expose their concrete object through this
    // original virtual method; concrete objects return themselves.
    return object?((void *(*)(void *))(*(uintptr_t **)object)[4])(object):NULL;
}
static void finish_update_confirmation(int confirmed)
{
    update_modal=NULL;
    char path[110];snprintf(path,sizeof path,"/control/usb-update/%s/%s",confirmed?"confirm":"cancel",update_nonce);
    int accepted=opente3_control_request(path);
    fprintf(stderr,"OPENTIVO_UPDATE_CONFIRM selected=%d accepted=%d\n",confirmed,accepted);
    update_nonce[0]=0;focus_pending=3;
}
static void close_update_modal(int confirmed)
{
    if(!update_modal || !central_task)return;
    void *manager=((void **)central_task)[2],*screen=NULL,*unused=NULL;
    void *direction=*(void **)0x4cfae00,*primary=*(void **)0x4cfaba4;
    // Native overlay-back transitions name the retained primary screen.
    // Passing a null overlay controller is not the framework's close API.
    ((void(*)(void **,void *,void **))(*(uintptr_t **)manager)[44])(&screen,manager,&primary);
    if(!screen)return;
    ((void(*)(void **,void *,void **,void **,void **))(*(uintptr_t **)manager)[43])(
        &unused,manager,&primary,&screen,&direction);
    finish_update_confirmation(confirmed);
}
static void confirm_update(void **out,void *self){(void)self;*out=NULL;close_update_modal(1);}
static void cancel_update(void **out,void *self){(void)self;*out=NULL;close_update_modal(0);}
static void update_go_back(void **out,void *self)
{
    if(update_modal && real_object(self)==central_task){*out=NULL;close_update_modal(0);return;}
    original_go_back(out,self);
}
static int show_update_modal(void)
{
    if(!central_task || !central_global)return 0;
    if(update_modal){
        if(visible(modal_view))return 0;
        // A global TiVo navigation can dismiss the native overlay without
        // invoking its buttons. Cancel the ticket without another transition.
        finish_update_confirmation(0);
    }
    if(!opente3_control_request("/control/usb-update/prepare"))return 0;
    char title[200],body[1200],confirm[40],cancel[40];FILE *file=fopen("/etc/opentivo-system-info/update-confirmation.tsv","r");
    if(!file)return 0;
    int ok=fgets(update_nonce,sizeof update_nonce,file)!=NULL;
    // A full 32-character nonce leaves its newline for the next read.
    if(ok && strlen(update_nonce)==32 && fgetc(file)=='\n' &&
       fgets(title,sizeof title,file) && fgets(body,sizeof body,file)){
        title[strcspn(title,"\r\n")]=0;body[strcspn(body,"\r\n")]=0;
        if(fgets(confirm,sizeof confirm,file) && fgets(cancel,sizeof cancel,file)){
            confirm[strcspn(confirm,"\r\n")]=0;cancel[strcspn(cancel,"\r\n")]=0;
        }else{strcpy(confirm,"Install update");strcpy(cancel,"Cancel");}
    }else ok=0;
    fclose(file);if(!ok)return 0;
    modal_buttons=modal_empty=modal_callback=modal_button=modal_model=modal_view=modal_controller=modal_klass=modal_cookie=NULL;
    modal_base_controller=((void *(*)(void *,void *))0x2b1f05c)(central_task,(void *)0x46e2a08);
    if(!modal_base_controller)return 0;
    ((void(*)(void **,int,int))0x6a5bb0)(&modal_buttons,0,0);
    struct Text label,heading,message,subtitle,name;
    struct {unsigned char null,value;} yes={0,1},no={0,0};
    void *extra=NULL;
    void(*text)(struct Text *,const char *)=(void *)0x3386e30;
    // Cancel is the first/default choice. No timeout can authorize an update.
    text(&label,cancel);
    ((void(*)(void **,void *,void(*)(void **,void *)))0x33805ac)(&modal_callback,central_view,cancel_update);
    // ButtonData's fourth argument is Dynamic previewData, not a second
    // Null<Bool>. Its constructor copies four bytes into GC-marked field
    // 0x14; the preceding boolean is initialHighlight (Cancel defaults on).
    ((void(*)(void **,void *,void **,void *,void **))0x1d33fcc)(&modal_button,&label,&modal_callback,&yes,&extra);
    ((void(*)(void *,void **))0x6a5138)(modal_buttons,&modal_button);
    text(&label,confirm);
    ((void(*)(void **,void *,void(*)(void **,void *)))0x33805ac)(&modal_callback,central_view,confirm_update);
    ((void(*)(void **,void *,void **,void *,void **))0x1d33fcc)(&modal_button,&label,&modal_callback,&no,&extra);
    ((void(*)(void *,void **))0x6a5138)(modal_buttons,&modal_button);
    text(&heading,title);text(&message,body);text(&subtitle,"");
    ((void(*)(void **,void **,void **,void *,void *,void *,void **))0x1d52aec)(
        &modal_model,&modal_base_controller,&central_global,&heading,&message,&subtitle,&modal_buttons);
    modal_klass=*(void **)0x4d421e0;
    ((void(*)(void **,int,int))0x6a5bb0)(&modal_empty,0,0);
    ((void(*)(void **,void **,void **))0x32978c4)(&modal_view,&modal_klass,&modal_empty);
    modal_model_interface=((void *(*)(void *,void *))0x1d52e78)(modal_model,(void *)0x46e2588);
    modal_view_interface=((void *(*)(void *,void *))0x1d14edc)(modal_view,(void *)0x46e29e4);
    modal_cookie=NULL;((void(*)(void **,void *))0x2b2509c)(&modal_cookie,central_task);
    ((void(*)(void **,void **,void **,void **))0x1d54510)(&modal_controller,&modal_cookie,&modal_model_interface,&modal_view_interface);
    update_modal=((void *(*)(void *,void *))0x2b3b57c)(modal_controller,(void *)0x46db7d4);
    // Resolve the firmware's own enum rather than guessing a layer number.
    text(&name,"com.tivo.iris.framework.TransitionPlane");
    ((void(*)(void **,void *))0x3298374)(&modal_klass,&name);
    if(!modal_klass){update_modal=NULL;return 0;}
    text(&name,"OVERLAY");modal_empty=NULL;
    ((void(*)(void **,void **,void *,void **))0x3297768)(&update_plane,&modal_klass,&name,&modal_empty);
    void *manager=((void **)central_task)[2],*direction=*(void **)0x4cfae04,*unused=NULL;
    if(!update_modal || !update_plane || !manager){update_modal=NULL;return 0;}
    ((void(*)(void **,void *,void **,void **,void **))(*(uintptr_t **)manager)[43])(
        &unused,manager,&update_plane,&update_modal,&direction);
    update_opened=time(NULL);
    fprintf(stderr,"OPENTIVO_UPDATE_CONFIRM opened=1\n");return 1;
}
static void *view_menu(void)
{
    return central_view?real_object(((void **)central_view)[59]):NULL;
}
static int visible(void *view)
{
    if(!view)return 0;
    void *display=NULL,*stage=NULL;
    ((void(*)(void **,void *))0x324e92c)(&display,view);
    if(!display)return 0;
    ((void(*)(void **,void *))0x32e41ec)(&stage,display);
    if(!stage)return 0;
    for(int i=0;display && i<40;i++){
        if(!((int(*)(void *))0x32e132c)(display))return 0;
        void *parent=NULL;
        ((void(*)(void **,void *))0x32e2b84)(&parent,display);
        display=parent;
    }
    return 1;
}
static int visible_screen(void)
{
    // Central's retained view can stay on stage while its outgoing native
    // transition runs. A later timer must not re-show the battery over it.
    if((!central_controller || !original_controller_frozen(central_controller)) &&
       visible(central_view))return 1;
    if(!central_task)return 0;
    void *manager=((void **)central_task)[2],*primary=*(void **)0x4cfaba4,*controller=NULL;
    if(!manager || !primary)return 0;
    // Ask the original transition manager for the actual active primary
    // controller. This also covers the firmware's derived My Shows views.
    ((void(*)(void **,void *,void **))(*(uintptr_t **)manager)[44])(&controller,manager,&primary);
    controller=real_object(controller);if(!controller)return 0;
    void *klass=NULL;struct Text name={0};
    ((void(*)(void **,void **))0x3298594)(&klass,&controller);
    if(!klass)return 0;
    ((void(*)(struct Text *,void **))0x32970f8)(&name,&klass);
    if(name.data && name.length>0 && name.length<256 &&
       memmem(name.data,(size_t)name.length,".myshows.",9) &&
       memmem(name.data,(size_t)name.length,"ScreenController",16)){
        void *view=NULL;((void(*)(void **,void *))0x2b3ddb8)(&view,controller);
        if(view && visible(real_object(view)))return 2;
    }
    return 0;
}
static void activate_button(void **out,void *self,void **action)
{
    extern int opentivo_torrents_search_button(void *) __attribute__((visibility("hidden")));
    if(opentivo_torrents_search_button(self)){*out=NULL;return;}
    if(guide_button && self==guide_button && visible(central_view) && !update_modal)
        opentivo_host_scene_event("guide-request");
    original_button_activate(out,self,action);
}
static void heartbeat(int showing,int update_hidden)
{
    heartbeat_update_hidden=update_hidden;
    int battery_clock=clock_context && visible(clock_view);
    FILE *scene=fopen("/etc/opentivo-system-info/native-scene","r");
    if(scene){
        int guard=0;char session[170];double deadline=0;
        struct timespec now;clock_gettime(CLOCK_REALTIME,&now);
        if(fscanf(scene,"%d\n%169[^\n]\n%lf",&guard,session,&deadline)>=1 &&
           (guard==1 || (guard==2 && deadline>(double)now.tv_sec+(double)now.tv_nsec/1e9))){showing=0;battery_clock=0;}
        fclose(scene);
    }
    heartbeat_showing=showing;
    int fd=open("/etc/opentivo-central-visible",O_WRONLY|O_CREAT,0600);
    // Keep the updater/boot-health first line byte-for-byte compatible.
    // The independent second line follows the original HD-menu clock.
    unsigned brightness=255;
    if(dimming_view && visible(dimming_view)){
        double alpha=((double(*)(void *))0x324eaa0)(dimming_view);
        brightness=battery_dimming_level(*(const uint32_t *)0x4d3b5e0,alpha);
    }
    if(fd>=0){
        char text[10]={(char)('0'+showing),' ',(char)('0'+!!update_hidden),'\n',
            (char)('0'+!!battery_clock),'\n',(char)('0'+brightness/100),
            (char)('0'+brightness/10%10),(char)('0'+brightness%10),'\n'};
        write(fd,text,sizeof text);close(fd);
    }
}
static double dimming_alpha(void *self,double alpha)
{
    ensure_roots();dimming_view=self;
    double result=original_dimming_alpha(self,alpha);
    // Publish from the original tween's setter, so a modal fade does not wait
    // for Central's slower status timer. No original display state is changed.
    heartbeat(heartbeat_showing,heartbeat_update_hidden);
    return result;
}
static void capture_clock_view(void **out,void **time_bindable)
{
    original_clock_view_new(out,time_bindable);
    ensure_roots();clock_view=*out;
}
static void clock_animate(void **out,void *self,void **transition,void **before,void **after)
{
    original_clock_animate(out,self,transition,before,after);
    void *properties=NULL,*position=NULL;
    if(after && *after){
        // Reuse the exact conversion/getter/enum comparison performed by
        // ClockLayerController::animate, rather than naming menu classes.
        ((void(*)(void **,void **))0x1aeea94)(&properties,after);
        if(properties)((void(*)(void **,void *))(*(uintptr_t **)properties)[62])(&position,properties);
    }
    clock_context=position && ((int(*)(void **,void **))0x1bcbd48)(&position,(void **)0x4d3e094);
    heartbeat(heartbeat_showing,heartbeat_update_hidden);
}
static void central_freeze(void **out,void *self)
{
    // This is Central's exact outgoing controller boundary, before its view
    // freeze/fade. Publish now instead of waiting for the 500 ms heartbeat.
    ensure_roots();central_controller=self;
    heartbeat(0,heartbeat_update_hidden);
    original_controller_freeze(out,self);
}
static void central_post_transition(void **out,void *self,void **direction)
{
    original_controller_post(out,self,direction);
    ensure_roots();central_controller=self;
    // Let the original transition restore its own view/frozen state first.
    heartbeat(visible_screen(),heartbeat_update_hidden);
}
static int release_id(char *out,size_t capacity,char *version,size_t version_capacity)
{
    *out=0;*version=0;wifi_update=0;char text[4096];
    FILE *file=fopen("/etc/opentivo-update/state.json","r");if(!file)return 0;
    size_t n=fread(text,1,sizeof text-1,file);fclose(file);text[n]=0;
    int updating=0;
    const char *phases[]={"downloading","validating","copying","preparing","installing","finalizing","restarting"};
    char *phase=strstr(text,"\"phase\"");
    if(phase && (phase=strchr(phase,':'))){
        while(*++phase==' ' || *phase=='\t');
        if(*phase++=='\"')for(unsigned i=0;i<sizeof phases/sizeof *phases;i++){
            size_t len=strlen(phases[i]);if(!strncmp(phase,phases[i],len) && phase[len]=='\"')updating=1;
        }
    }
    if(updating)return 1;
    char *source=strstr(text,"\"source\"");
    if(source && (source=strchr(source,':'))){
        while(*++source==' ' || *source=='\t');
        wifi_update=!strncmp(source,"\"wifi\"",6);
    }
    char *field=strstr(text,"\"release_id\"");if(!field)return updating;
    field=strchr(field,':');if(!field)return updating;
    while(*++field==' ' || *field=='\t');
    if(*field++!='\"')return updating;
    char *end=strchr(field,'\"');if(!end || end-field<1 || (size_t)(end-field)>=capacity)return updating;
    memcpy(out,field,(size_t)(end-field));out[end-field]=0;
    field=strstr(text,"\"version\"");if(!field || !(field=strchr(field,':')))return updating;
    while(*++field==' ' || *field=='\t');
    if(*field++!='\"')return updating;
    end=strchr(field,'\"');if(!end || end-field<1 || (size_t)(end-field)>=version_capacity)return updating;
    size_t length=(size_t)(end-field);
    if(strspn(field,"0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.+-_")!=length)return updating;
    memcpy(version,field,length);version[length]=0;return updating;
}
/* Another MIPSdvr asks to browse My Shows: the same native notice and
 * confirmation as an update, which keeps priority over it. */
static void room_request(char *out,size_t capacity)
{
    char key[80]="",label[sizeof room_label]="";
    FILE *file=fopen("/etc/opentivo-system-info/room-request.tsv","r");if(!file)return;
    int ok=fgets(key,sizeof key,file) && fgets(label,sizeof label,file);fclose(file);
    key[strcspn(key,"\r\n")]=0;label[strcspn(label,"\r\n")]=0;
    if(!ok || strlen(key)!=64 || !label[0] || capacity<=64)return;
    memcpy(out,key,65);memcpy(room_label,label,sizeof room_label);
}
static void refresh_gold(int updating,const char *release,const char *version)
{
    gold_hidden=updating || !release[0];
    if(gold_button){
        void *button=real_object(gold_button),*view=NULL;
        ((void(*)(void **,void *))0x324e92c)(&gold_display,button);
        // Use the original focusable component's setter. Direct OpenFL
        // visibility leaves its focus/layout watchers believing it is visible.
        if(!updating)((int(*)(void *,int))0x3241af0)(button,!gold_hidden);
        // During the limited-menu rebuild the native layout must retain its
        // shared decoration. Hide only Gold's original display for this mode;
        // the existing focus guard excludes it without a second layout pass.
        if(gold_display)((int(*)(void *,int))0x32e12b4)(gold_display,!gold_hidden);
        if(!gold_hidden && (version[0] || room_label[0])){
            char label[sizeof gold_label];
            if(version[0])snprintf(label,sizeof label,"%s Update: OpenTiVo %s",wifi_update?"WiFi":"USB",version);
            else snprintf(label,sizeof label,"%s",room_label);
            if(strcmp(label,gold_label)){
                ((void(*)(void **,void *))0x2fff670)(&view,button);
                view=real_object(view);
                if(view){
                    struct Text text={0},unused={0};
                    ((void(*)(struct Text *,const char *))0x3386e30)(&text,label);
                    ((void(*)(struct Text *,void *,struct Text *))0x28ac918)(&unused,view,&text);
                    snprintf(gold_label,sizeof gold_label,"%s",label);
                }
            }
        }
        return;
    }
    // The native Gold query appends a plugin; it is not a replace operation.
    // Retain its original button after the first result, then change only its
    // native visibility/text as USB candidates are withdrawn or replaced.
    // Appending it again leaves duplicate native focus/display-tree children.
    if(!gold_hidden && central_model && visible(central_view) && !update_modal &&
       !((void **)central_model)[27] && time(NULL)>=gold_query_retry){
        void *unused=NULL;gold_query_retry=time(NULL)+5;
        ((void(*)(void **,void *))0x1df828c)(&unused,central_model);
    }
}
static void limited_menu(int updating)
{
    void *menu=view_menu();
    if(!menu || !root_creator)return;
    if((*(uintptr_t **)menu)[183]!=0x27f6afc){
        static int warned;if(!warned++)fprintf(stderr,"OPENTIVO_UPDATE_MENU_UNRECOGNIZED vtable=%p\n",*(void **)menu);
        return;
    }
    void *map=*(void **)0x4d43834,*original=*(void **)0x4d44040;
    if(!map || !original)return;
    void *key=NULL,*unused=NULL;
    ((void(*)(void *,int))0x337d258)(&key,*(int *)0x4d45b8c);
    if(!root_ids){
        ((void(*)(void **,void *,void **))(*(uintptr_t **)map)[39])(&root_ids,map,&key);
        root_ids=real_object(root_ids);
        if(!root_ids || *(uintptr_t *)root_ids!=*(uintptr_t *)original ||
           ((int *)root_ids)[1]<2 || ((int *)root_ids)[1]>64){root_ids=NULL;return;}
        saved_count=((int *)root_ids)[1];
        memcpy(saved_ids,((void **)root_ids)[3],(size_t)saved_count*sizeof(int));
    }
    // Existing native menu creators retain this array. Update its contents
    // rather than replacing a map value while they still refer to the old one.
    int *ids=((int **)root_ids)[3];
    for(int i=0;i<saved_count;i++){
        int id=saved_ids[i];void *key=NULL,*button=NULL;
        if(id<0 || id>=128 || saved_signals[id])continue;
        ((void(*)(void *,int))0x337d258)(&key,id);
        ((void(*)(void **,void *,void **))0x27f6740)(&button,menu,&key);
        if(button)saved_signals[id]=((void **)real_object(button))[35];
    }
    if(updating){((int *)root_ids)[1]=2;ids[0]=*(int *)0x4d45bbc;ids[1]=*(int *)0x4d45b80;}
    else{memcpy(ids,saved_ids,(size_t)saved_count*sizeof(int));((int *)root_ids)[1]=saved_count;}
    // Reinitialize the original FlyoutMenu. Its init method retains the
    // proxy action signals and performs the native component conversions;
    // appending a freshly built interface directly breaks its focus tree.
    struct {int length;const char *text;} name={0};
    void *flyouts=((void **)menu)[38],*container=((void **)menu)[39];
    int floating=((unsigned char *)menu)[160];
    ((void(*)(void *,void *))0x1dc443c)(&name,central_view);
    ((void(*)(void **,void *))0x32393ac)(&unused,menu);
    // Keep the action-signal map (0x8c), but discard the old component
    // cache. Reusing detached buttons leaves stale native parent/focus links.
    void *components=NULL;
    ((void(*)(void **))0x2626aec)(&components);
    ((void **)menu)[36]=components;
    ((void(*)(void **,void *,void *,void **,void **,void **,int,int,int))0x27f770c)(
        &unused,menu,&name,&root_creator,&flyouts,&container,floating,0,0);
    for(int i=0;i<saved_count;i++){
        int id=saved_ids[i];void *key=NULL,*button=NULL;
        if(id<0 || id>=128 || !saved_signals[id])continue;
        ((void(*)(void *,int))0x337d258)(&key,id);
        ((void(*)(void **,void *,void **))0x27f6740)(&button,menu,&key);
        if(button)((void **)real_object(button))[35]=saved_signals[id];
    }
    guide_button=NULL;
    if(updating){
        void *key=NULL,*button=NULL;
        ((void(*)(void *,int))0x337d258)(&key,*(int *)0x4d45b80);
        ((void(*)(void **,void *,void **))0x27f6740)(&button,menu,&key);
        guide_button=real_object(button);
    }
    // Menu composition changes outside the native screen Enter path. Queue
    // the same original layout/property validation for the retained screen
    // and its parent, so sibling decorations redraw on this transition too.
    ((void(*)(void **,void *))0x3251700)(&unused,menu);
    ((void(*)(void **,void *))0x3251ad4)(&unused,central_view);
    ((void(*)(void **,void *))0x324fa98)(&unused,central_view);
    limited=updating;
    focus_pending=3;
    fprintf(stderr,"OPENTIVO_UPDATE_LIMITED_MENU enabled=%d ids=%d,%d count=%d creator=%p\n",updating,ids[0],ids[1],((int *)root_ids)[1],*(void **)real_object(root_creator));
}
static void restore_frame_focus(void)
{
    if(!central_view || update_modal || !visible(central_view))return;
    void *group=NULL,*frame=NULL,*unused=NULL;
    ((void(*)(void **,void *,int))0x323a308)(&group,central_view,0);
    group=real_object(group);if(!group)return;
    ((void(*)(void **,void *))0x27eab20)(&frame,group);
    frame=real_object(frame);if(!frame)return;
    void *klass=NULL;struct Text name={0};
    ((void(*)(void **,void **))0x3298594)(&klass,&frame);
    if(!klass)return;
    ((void(*)(struct Text *,void **))0x32970f8)(&name,&klass);
    if(!name.data || name.length<22 || name.length>200 ||
       !memmem(name.data,(size_t)name.length,"StaticFrameHighlighter",22))return;
    double alpha=((double(*)(void *))0x324eaa0)(frame);
    // Removing the old leaf can finish an outer native focus-out fade even
    // after the replacement menu has focus. Restore that retained native
    // highlighter's own alpha, only once the menu focus request has finished.
    if(alpha<0.999)((double(*)(void *,double))0x324eab4)(frame,1.0);
    fprintf(stderr,"OPENTIVO_UPDATE_FRAME alpha=%.3f restored=%d\n",alpha,alpha<0.999);
    (void)unused;
}
static void poll_central(void **out,void *self)
{
    (void)self;*out=NULL;
    void *menu=view_menu();
    if(!root_creator && menu)root_creator=((void **)menu)[37];
    char current[96],version[96];int updating=release_id(current,sizeof current,version,sizeof version);
    room_label[0]=0;if(!updating && !current[0])room_request(current,sizeof current);
    if(update_modal && time(NULL)-update_opened>3 && !visible(modal_view))finish_update_confirmation(0);
    else if(update_modal && (updating || !current[0] || time(NULL)-update_opened>300))close_update_modal(0);
    extern int opentivo_update_discovery_visibility(int);
    int hidden=opentivo_update_discovery_visibility(updating);
    // 1 is specifically Central for the updater's boot-health contract;
    // 2 permits progress in My Shows without covering Guide's own metadata.
    heartbeat(visible_screen(),hidden);
    refresh_gold(updating,current,version);
    if(updating!=limited)limited_menu(updating);
    if(focus_pending && visible(central_view) && !update_modal && !--focus_pending && menu){
        void *empty=NULL;
        void *request=dlsym(RTLD_DEFAULT,"_ZN3com4tivo4iris9framework13Container_obj12requestFocusEN2hx9ObjectPtrINS2_23IFocusableComponent_objEEENS5_INS2_13Direction_objEEE");
        if(request)((int(*)(void *,void **,void **))request)(menu,&empty,&empty);
        restore_frame_focus();
    }
}
static void ensure_roots(void)
{
    if(roots)return;
    void(*add)(void **)=(void(*)(void **))0x333ca34;
    add(&central_view);add(&central_model);add(&central_timer);add(&central_controller);add(&clock_view);add(&dimming_view);add(&root_creator);add(&root_ids);add(&gold_button);add(&gold_display);add(&guide_button);add(&central_task);add(&central_global);add(&update_modal);add(&update_plane);add(&modal_base_controller);add(&modal_model_interface);add(&modal_view_interface);add(&modal_buttons);add(&modal_empty);add(&modal_callback);add(&modal_button);add(&modal_model);add(&modal_view);add(&modal_controller);add(&modal_klass);add(&modal_cookie);
    for(unsigned i=0;i<128;i++)add(&saved_signals[i]);
    roots=1;
}
static void capture_gold(void **out,void *self,void **element,void *name,void **image,void **action)
{
    ((void(*)(void **,void *,void **,void *,void **,void **))0x1dc9578)(out,self,element,name,image,action);
    ensure_roots();gold_button=*out;gold_label[0]=0;
}
static void capture_view(void **out,void **feature,void **activation,void **capability)
{
    view_new(out,feature,activation,capability);ensure_roots();central_view=*out;central_controller=NULL;
    void *menu=view_menu();
    root_creator=menu?((void **)menu)[37]:NULL;limited=0;root_ids=NULL;saved_count=0;
    gold_button=gold_display=guide_button=NULL;gold_label[0]=0;gold_query_retry=0;
    memset(saved_signals,0,sizeof saved_signals);
    if(!central_timer){
        void *callback=NULL,*timer=NULL;
        ((void(*)(void **,void *,void(*)(void **,void *)))0x33805ac)(&callback,*out,poll_central);
        ((void(*)(void **,double))0x77249c)(&timer,500.0);
        ((void **)timer)[7]=callback;central_timer=timer;
    }
}
static void capture_model(void **out,void **controller,void **apps,void **global,void **message)
{
    model_new(out,controller,apps,global,message);ensure_roots();central_model=*out;
    central_task=real_object(*controller);central_global=*global;
    void *plane=*(void **)0x4cfaba4;struct {int length;const char *text;} name={0};
    ((void(*)(void *,void **))0x32e8b38)(&name,&plane);
    fprintf(stderr,"OPENTIVO_TRANSITION_PLANE primary=%.*s\n",name.length,name.text);
}
static void activate_gold(void **out,void *model,void **action,void **properties)
{
    void *object=NULL;struct {int length;const char *data;} text={0};
    if(action && *action){
        ((void(*)(void **,void **))0x7c1350)(&object,action);
        if(object)((void(*)(void *,void **,int))0x251d848)(&text,&object,0);
    }
    if(text.data && text.length>0 && text.length<65536 &&
       memmem(text.data,(size_t)text.length,"tivo:mx.2147482990",18)){
        show_update_modal();*out=NULL;return;
    }
    gold_action(out,model,action,properties);
}
static int writable(uintptr_t slot)
{
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    return !mprotect((void *)(slot&~(page-1)),page,PROT_READ|PROT_WRITE);
}
__attribute__((constructor)) static void install_central_host(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore7central21CentralScreenView_obj5__newEN2hx9ObjectPtrINS0_6shared6common29IFeatureAvailabilityModel_objEEENS5_INS7_31IApplicationActivationModel_objEEENS5_INS7_20ICapabilityModel_objEEE")!=0x1dc9a28 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore7central22CentralScreenModel_obj5__newEN2hx9ObjectPtrINS2_34ICentralTaskControllerInternal_objEEENS5_INS1_10appsupport36IEnableOrDisableNetworkAppsModel_objEEENS5_INS0_6applib9templates19IBaseGlobalData_objEEENS5_INS1_8messages17IMessageModel_objEEE")!=0x1df9be0 ||
       *(uintptr_t *)(0x48b9378+604)!=0x1dfa330)return;
    view_new=(ViewNew)0x1dc9a28;model_new=(ModelNew)0x1df9be0;gold_action=(GoldAction)0x1dfa330;
    original_go_back=(void *)0x2b1d524;
    original_button_activate=(void *)0x3009678;
    unsigned patched=0;
    for(uintptr_t slot=0x4a7f640;slot<0x4ced0dc;slot+=4){
        uintptr_t before=*(uintptr_t *)slot,after=0;
        if(before==0x1dc9a28)after=(uintptr_t)capture_view;
        else if(before==0x1df9be0)after=(uintptr_t)capture_model;
        else if(before==0x1dfa330)after=(uintptr_t)activate_gold;
        else if(before==0x1dc9578)after=(uintptr_t)capture_gold;
        else if(before==0x2b1d524)after=(uintptr_t)update_go_back;
        else if(before==0x3009678)after=(uintptr_t)activate_button;
        if(after && writable(slot)){*(uintptr_t *)slot=after;patched++;}
    }
    // Base-task interface delegates dispatch Back through concrete vtables,
    // which precede the GOT. Intercept only this exact original method and
    // only act while our own modal belongs to the captured Central task.
    for(uintptr_t slot=0x46bca60;slot<0x4a7f640;slot+=4){
        if(*(uintptr_t *)slot==0x2b1d524 && writable(slot))*(uintptr_t *)slot=(uintptr_t)update_go_back;
        else if(*(uintptr_t *)slot==0x3009678 && writable(slot))*(uintptr_t *)slot=(uintptr_t)activate_button;
    }
    uintptr_t slot=0x48b9378+604;
    if(writable(slot))*(uintptr_t *)slot=(uintptr_t)activate_gold;
    slot=0x48b71b8+1024;
    if(*(uintptr_t *)slot==0x1dc9578 && writable(slot))*(uintptr_t *)slot=(uintptr_t)capture_gold;
    // Scope lifecycle observation to the verified Central controller vtable;
    // other native screens and their transition implementations stay intact.
    uintptr_t controller_vtable=0x48b9f50;
    if(*(uintptr_t *)(controller_vtable+184)==0x2b3d4a8 &&
       *(uintptr_t *)(controller_vtable+172)==0x2b3e32c &&
       *(uintptr_t *)(controller_vtable+196)==0x2b3b490 &&
       *(uint32_t *)0x2b3b490==0x03e00008 &&
       *(uint32_t *)0x2b3b494==0x90820018 &&
       writable(controller_vtable+184) && writable(controller_vtable+172)){
        original_controller_freeze=(void *)0x2b3d4a8;
        original_controller_post=(void *)0x2b3e32c;
        original_controller_frozen=(void *)0x2b3b490;
        *(uintptr_t *)(controller_vtable+184)=(uintptr_t)central_freeze;
        *(uintptr_t *)(controller_vtable+172)=(uintptr_t)central_post_transition;
        fprintf(stderr,"OPENTIVO_CENTRAL_VISIBILITY lifecycle=1\n");
    }
    uintptr_t clock_slot=0x4880310+164;
    uintptr_t dimming_table=0x487da40;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore6layers20DimmingLayerView_obj5__newEv")==0x1bb9b60 &&
       *(uintptr_t *)(dimming_table+300)==0x324eaa0 &&
       *(uintptr_t *)(dimming_table+296)==0x324eab4 && writable(dimming_table+296)){
        original_dimming_alpha=(void *)0x324eab4;
        *(uintptr_t *)(dimming_table+296)=(uintptr_t)dimming_alpha;
        fprintf(stderr,"OPENTIVO_BATTERY_DIMMING lifecycle=1\n");
    }
    if(*(uintptr_t *)clock_slot==0x1bcba28 &&
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore6layers18ClockLayerView_obj5__newEN2hx9ObjectPtrINS0_4core2pf7signals12Bindable_objEEE")==0x1bc3860 &&
       *(uint32_t *)0x1bcba28==0x3c1c0301 &&
       *(uint32_t *)0x1bcba2c==0x279c1d2c && writable(clock_slot)){
        original_clock_view_new=(void *)0x1bc3860;
        original_clock_animate=(void *)0x1bcba28;
        *(uintptr_t *)clock_slot=(uintptr_t)clock_animate;
        // The constructor GOT scan above predates this optional guard.
        for(uintptr_t candidate=0x4a7f640;candidate<0x4ced0dc;candidate+=4)
            if(*(uintptr_t *)candidate==0x1bc3860 && writable(candidate))*(uintptr_t *)candidate=(uintptr_t)capture_clock_view;
        fprintf(stderr,"OPENTIVO_BATTERY_CLOCK lifecycle=1\n");
    }
    fprintf(stderr,"OPENTIVO_CENTRAL_HOST installed=%u\n",patched);
}
