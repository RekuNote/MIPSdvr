/* Feed native Apps/My Shows entries through their existing UiAction pipeline.
 * Only our unique YouTube action is redirected; original code, fonts, assets,
 * focus and navigation draw the entries. No executable code bytes are patched. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include "native_app_visibility.h"
#include "android_action.h"
struct Text {int length;const char *data;};
static void (*original_idle)(void **,void *,double);
static void (*original_transition)(void **,void *,void **,void **,void **,void *);
static void (*original_atlas_enter)(void *);
static void (*original_guide_enter)(void *);
static void (*original_guide_exit)(void *);
static void (*original_ui_start)(void **,void *);
static void (*original_additional)(void **,void *);
static void (*original_folders)(void **,void *);
static void (*original_deleted)(void **,void *,void **);
static void *ordering_controller;
static int folders_deferred;
struct NullableInt {unsigned char is_null,padding[3];int value;};
static void (*original_button_data)(void **,void *,void **);
static void (*original_populate)(void **,void *,void **,void **);
static void (*original_view_layout)(void **,void *,int,int);
extern int opente3_control_request(const char *);
extern void opentivo_host_scene_event(const char *);
static int app_active(const char *path)
{FILE *file=fopen(path,"r");if(!file)return 0;int value=fgetc(file);fclose(file);return value>='0' && value<='9';}
static int active(void)
{return app_active("/etc/opentivo-youtube/active") || app_active("/etc/opentivo-netflix/active") || app_active("/etc/opentivo-android/active");}
static void note_transition(void)
{
    if(!active())return;
    struct timespec now;clock_gettime(CLOCK_MONOTONIC,&now);
    const char *path=app_active("/etc/opentivo-android/active")?"/etc/opentivo-android-events":
        app_active("/etc/opentivo-netflix/active")?"/etc/opentivo-netflix-events":"/etc/opentivo-youtube-events";
    FILE *file=fopen(path,"w");
    if(file){fprintf(file,"%ld.%09ld\n",(long)now.tv_sec,now.tv_nsec);fclose(file);}
}
static void folders(void **out,void *self)
{
    if(ordering_controller==self && !access("/etc/opentivo-youtube/ready.json",R_OK)){
        folders_deferred=1;*out=NULL;return;
    }
    original_folders(out,self);
}
static void deleted(void **out,void *self,void **list)
{
    original_deleted(out,self,list);
    if(ordering_controller==self && folders_deferred){
        void *unused=NULL;folders_deferred=0;original_folders(&unused,self);
    }
}
static void additional(void **out,void *self)
{
    /* Reuse the original optional-app factory, after Recently Deleted. The
       host supplies only YouTube in that area. Preserve asynchronous calls,
       nested builds and accounts where the native Deleted folder is absent. */
    void *previous=ordering_controller;int prior_deferred=folders_deferred;
    ordering_controller=self;folders_deferred=0;
    original_additional(out,self);
    if(folders_deferred){void *unused=NULL;folders_deferred=0;original_folders(&unused,self);}
    ordering_controller=previous;folders_deferred=prior_deferred;
}
// Screen entry hooks are shared with the host overlay's visibility boundary.
void opentivo_youtube_native_transition(void){note_transition();}
static void atlas_enter(void *self)
{opentivo_host_scene_event("atlas-enter");note_transition();original_atlas_enter(self);}
static void guide_enter(void *self)
{opentivo_host_scene_event("guide-enter");note_transition();original_guide_enter(self);}
static void guide_exit(void *self)
{opentivo_host_scene_event("guide-exit");original_guide_exit(self);}
static void install_screen_lifecycle(void)
{
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN11AtlasScreen5EnterEv")!=0x19dc0dc ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN15TvGuideHdWidget5EnterEv")!=0x10d5d5c ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN15TvGuideHdWidget4ExitEv")!=0x10d5574)return;
    original_atlas_enter=(void *)0x19dc0dc;
    original_guide_enter=(void *)0x10d5d5c;
    original_guide_exit=(void *)0x10d5574;
    uintptr_t size=(uintptr_t)sysconf(_SC_PAGESIZE);
    unsigned patched=0;
    /* These virtual entries and every GOT copy were verified in this exact
       tivoapp. The guide's own GOT bank contains no Enter/Exit pointers. */
    static const uintptr_t slots[]={
        0x2d5e604,0x2dbb76c,0x2e23124,0x2efdac8,0x2f1d7bc,0x2f2d7dc,
        0x2d7c340,0x2e9a124,0x2f2f868,0x2d7c344,0x2e91fc8,0x2f27334};
    for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++){
        uintptr_t slot=slots[i];
        uintptr_t before=*(uintptr_t *)slot,after=0;
        if(before==0x19dc0dc)after=(uintptr_t)atlas_enter;
        else if(before==0x10d5d5c)after=(uintptr_t)guide_enter;
        else if(before==0x10d5574)after=(uintptr_t)guide_exit;
        if(after && !mprotect((void *)(slot&~(size-1)),size,PROT_READ|PROT_WRITE)){
            *(uintptr_t *)slot=after;patched++;
        }
    }
    fprintf(stderr,"OPENTIVO_YOUTUBE_SCREEN installed=%u\n",patched);
}
static void idle(void **out,void *self,double elapsed)
{
    // App navigation is deliberately not sent into the firmware beneath it.
    // Its elapsed-idleness timer must therefore wait while the app owns output.
    static int held;
    if(active()){
        if(!held)fprintf(stderr,"OPENTIVO_YOUTUBE_IDLE_HELD elapsed=%.1f\n",elapsed);
        held=1;*out=NULL;return;
    }
    held=0;
    original_idle(out,self,elapsed);
}
static void transition(void **out,void *self,void **plane,void **klass,void **direction,void *immediate)
{
    if(active() && plane && *plane==*(void **)0x4cfaba4){
        note_transition();
    }
    original_transition(out,self,plane,klass,direction,immediate);
}
static int application_action(void **action,const char *uri)
{
    void *object=NULL;struct Text text={0};
    if(action && *action){
        ((void(*)(void **,void **))0x7c1350)(&object,action);
        if(object)((void(*)(void *,void **,int))0x251d848)(&text,&object,0);
    }
    return text.data && text.length>0 && text.length<65536 &&
       memmem(text.data,(size_t)text.length,uri,strlen(uri))!=NULL;
}
static int youtube_action(void **action){return application_action(action,"opentivo:youtube");}
static int refuse_retired_action(void *out,void *self,void **action)
{
    void *object=NULL;struct Text json={0};
    if(action && *action)((void(*)(void **,void **))0x7c1350)(&object,action);
    if(object)((void(*)(void *,void **,int))0x251d848)(&json,&object,0);
    return json.length>0 && native_app_refuse_retired(json.data,(size_t)json.length,out,self,
                                                    (void(*)(void *,void *))0x21b3024);
}
static void ui_start(void **out,void *self)
{
    /* The native Apps and My Shows actions both create this URI task. Inspect
       its own request before the stock suspending-screen lifecycle starts;
       external host apps must not leave the firmware buffering remote keys. */
    /* Mirror reallyDoStart's original cached UiNavigate field. Some native
       tasks supply it in their constructor and inherit an abstract creator. */
    void *request=((void **)self)[0x54/4];
    if(!request){
        ((void(*)(void **,void *))(*(uintptr_t **)self)[0x238/4])(&request,self);
        ((void **)self)[0x54/4]=request;
    }
    /* An old resolved row/bookmark must return through the original native
     * back route before a retired client can suspend the working menus. */
    if(refuse_retired_action(out,self,&request))return;
    if(application_action(&request,"opentivo:android:")){
        void *object=NULL;struct Text json={0};char package[224],route[280];
        ((void(*)(void **,void **))0x7c1350)(&object,&request);
        if(object)((void(*)(void *,void **,int))0x251d848)(&json,&object,0);
        ((void(*)(void **,void *))0x21b3024)(out,self);
        if(json.length>0 && android_action_package(json.data,(size_t)json.length,package,sizeof package)){
            snprintf(route,sizeof route,"/control/app/android/%s/start",package);
            opente3_control_request(route);
        }
        return;
    }
    int netflix=application_action(&request,"opentivo:netflix");
    if(netflix || youtube_action(&request)){
        ((void(*)(void **,void *))0x21b3024)(out,self);
        int accepted=opente3_control_request(netflix?"/control/app/netflix/start":"/control/app/youtube/start");
        fprintf(stderr,"OPENTIVO_APP_NATIVE_LAUNCH app=%s accepted=%d\n",netflix?"netflix":"youtube",accepted);
        return;
    }
    original_ui_start(out,self);
}
static void image_asset(void **out,const char *url,int width,int height)
{
    struct Text name={0};
    /* ImageAsset retains its filename. Allocate it through the firmware's
       String constructor so its original GC can mark the stored string. */
    ((void(*)(struct Text *,const char *))0x3386e30)(&name,url);
    struct NullableInt w={0,{0},width},h={0,{0},height};
    ((void(*)(void **,struct Text *,struct NullableInt *,struct NullableInt *))0x327dfcc)(out,&name,&w,&h);
}
static void *real_object(void *value)
{return value?((void *(*)(void *))(*(uintptr_t **)value)[0x10/4])(value):NULL;}
static void button_data(void **out,void *self,void **data)
{
    original_button_data(out,self,data);
    if(!data || !*data)return;
    void *type=NULL,*object=NULL;struct Text json={0};
    void **klass=dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core4trio13UiElement_obj8__mClassE");
    if(!klass || !*klass)return;
    ((void(*)(void **,void **))0x6c4a18)(&type,klass);
    if(!((int(*)(void **,void **))0x32e900c)(data,&type))return;
    ((void(*)(void **,void **))0x7c1350)(&object,data);
    if(!object)return;
    ((void(*)(void *,void **,int))0x251d848)(&json,&object,0);
    if(!json.data || json.length<1 || json.length>65536 ||
       !memmem(json.data,(size_t)json.length,"tivo:ue.2147482986",sizeof("tivo:ue.2147482986")-1) ||
       !memmem(json.data,(size_t)json.length,"opentivo:youtube",sizeof("opentivo:youtube")-1))return;
    void *generic=NULL,*view=NULL,*image=NULL,*unused=NULL,*volatile icon=NULL;
    ((void(*)(void **,void *))0x2fff670)(&generic,self);
    ((void(*)(void **,void **))0xe74428)(&view,&generic);
    view=real_object(view);if(!view)return;
    ((void(*)(void **,void *))0x28b79dc)(&image,view);image=real_object(image);
    if(!image || *(uintptr_t *)image!=0x49e9478)return;
    image_asset((void **)&icon,"http://10.0.2.2:11408/app/youtube/icon-32.png",32,32);
    ((void(*)(void **,void *,void **))0x290b278)(&unused,image,(void **)&icon);
    ((void(*)(void **,void *,void **))0x290b5f4)(&unused,image,(void **)&icon);
    ((void(*)(void **,void *,void **))0x2914910)(&unused,image,(void **)&icon);
    fprintf(stderr,"OPENTIVO_YOUTUBE_MYSHOWS_ICON native=1\n");
}
static void component_size(void *component,int width,int height)
{
    void *unused=NULL;
    ((void(*)(void **,void *,int))0x324e78c)(&unused,component,width);
    ((void(*)(void **,void *,int))0x324e730)(&unused,component,height);
}
static void populate(void **out,void *self,void **cell,void **element)
{
    original_populate(out,self,cell,element);
    if(!youtube_action(element))return;
    void *base=NULL,*generic=NULL,*view=NULL,*image=NULL,*text=NULL,*unused=NULL,*volatile focused=NULL,*volatile normal=NULL;
    /* Repeat the original two-stage cast: the list cell is IBaseButton;
       getView returns the separate IconTextButtonView component. */
    ((void(*)(void **,void **))0xa935a8)(&base,cell);
    if(!base)return;
    ((void(*)(void **,void *))(*(uintptr_t **)base)[0x234/4])(&generic,base);
    ((void(*)(void **,void **))0xe74428)(&view,&generic);
    if(!view)return;
    ((void(*)(void **,void *))(*(uintptr_t **)view)[0x1cc/4])(&image,view);
    ((void(*)(void **,void *))(*(uintptr_t **)view)[0x1c8/4])(&text,view);
    void *button=real_object(view);image=real_object(image);text=real_object(text);
    if(!button || !image || !text || *(uintptr_t *)image!=0x49e9478)return;
    image_asset((void **)&normal,"http://10.0.2.2:11408/app/youtube/wordmark-normal-112.png",112,25);
    image_asset((void **)&focused,"http://10.0.2.2:11408/app/youtube/wordmark-focused-112.png",112,25);
    ((void(*)(void **,void *,void **))0x290b278)(&unused,image,(void **)&normal);
    ((void(*)(void **,void *,void **))0x290b5f4)(&unused,image,(void **)&focused);
    /* The original tri-state image switches its own assets with native focus.
       Apply the current state once, including cells already highlighted. */
    unsigned offset=((unsigned char *)image)[0xc4]?0xbc:((unsigned char *)image)[0xc5]?0xc0:0xb8;
    void *selected=*(void **)((char *)image+offset);
    ((void(*)(void **,void *,void **))0x2914910)(&unused,image,&selected);
}
static void view_layout(void **out,void *self,int width,int height)
{
    original_view_layout(out,self,width,height);
    if((*(uintptr_t *)self!=0x49e36e0 && *(uintptr_t *)self!=0x49e2750) || height<25 || height>100)return;
    void *image=NULL,*text=NULL,*unused=NULL;
    ((void(*)(void **,void *))0x28b79dc)(&image,self);
    image=real_object(image);
    if(!image || *(uintptr_t *)image!=0x49e9478)return;
    void *asset=*(void **)((char *)image+0xb8);
    if(!asset)return;
    const struct Text *name=(const struct Text *)((char *)asset+4);
    if(!name->data || name->length<1 || name->length>2048)return;
    if(memmem(name->data,(size_t)name->length,"/app/youtube/icon-32.png",sizeof("/app/youtube/icon-32.png")-1)){
        /* The My Shows icon uses a square asset in a taller native row. Its
         * default top alignment puts it above the text baseline. Center the
         * existing component after each original layout; this never accumulates
         * an offset or changes the folder/wordmark assets. */
        ((double(*)(void *,double))0x324ed00)(image,(height-32)/2.0+1.0);
        return;
    }
    int android_icon=memmem(name->data,(size_t)name->length,"http://10.0.2.2:11408/app/android/",sizeof("http://10.0.2.2:11408/app/android/")-1) &&
        memmem(name->data,(size_t)name->length,"/icon.png",sizeof("/icon.png")-1);
    if(!android_icon && !memmem(name->data,(size_t)name->length,"/app/youtube/wordmark-normal-112.png",sizeof("/app/youtube/wordmark-normal-112.png")-1))return;
    ((void(*)(void **,void *))0x28c63f4)(&text,self);text=real_object(text);if(!text)return;
    int natural_width=width;
    /* A native menu may allocate its frame to a parent container while the
       row view retains its measured width. Resolve that original allocation
       through Component.getParent, without guessing a screen/menu width. */
    void *ancestor=self;int allocated_width=0;
    for(unsigned depth=0;!allocated_width && ancestor && depth<4;depth++){
        void *parent=NULL;
        ((void(*)(void **,void *))0x324e828)(&parent,ancestor);
        ancestor=real_object(parent);
        if(ancestor){
            int allocated=((int(*)(void *))0x3248304)(ancestor);
            if(allocated>=300 && allocated<=700)allocated_width=allocated;
        }
    }
    if(allocated_width)width=allocated_width;
    static unsigned layouts;
    if(layouts++<4)fprintf(stderr,"OPENTIVO_YOUTUBE_ART native_layout=%dx%d allocated=%d\n",natural_width,height,width);
    if(width<300 || width>700)return;
    int art_width=android_icon?32:112,art_height=android_icon?32:25;
    component_size(image,art_width,art_height);
    ((double(*)(void *,double))0x324edbc)(image,(double)(width-40-art_width));
    ((double(*)(void *,double))0x324ed00)(image,(height-art_height)/2.0);
    /* Match the native Apps labels' leading inset. Keep the text's right
       boundary unchanged so the wordmark retains its original clearance. */
    ((double(*)(void *,double))0x324edbc)(text,44.0);
    ((void(*)(void **,void *,int))0x324e78c)(&unused,text,width-220);
    /* Parent layout ran before these constraints. Update the original text
       component's completed bounds too, so its focused glyph cache uses the
       available label width on this frame. */
    ((void(*)(void **,void *,int,int))0x3253a88)(&unused,text,width-220,height);
}
__attribute__((constructor)) static void install_youtube(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    const char *installer=getenv("OPENTIVO_LIVE_INSTALLER");
    if(installer && !strcmp(installer,"1"))return;
    install_screen_lifecycle();
    if(
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib9templates24BaseScreenController_obj18handleIdlenessTimeEd")!=0x2b33458 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4iris9framework18TaskController_obj10transitionEN2hx9ObjectPtrINS2_19TransitionPlane_objEEENS5_INS4_9Class_objEEENS5_INS2_23TransitionDirection_objEEENS4_4NullIbEE")!=0x2b25afc)return;
    original_idle=(void *)0x2b33458;original_transition=(void *)0x2b25afc;
    original_ui_start=dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore10suspending32BaseUiNavigateTaskController_obj13reallyDoStartEv");
    if((uintptr_t)original_ui_start!=0x21afca4 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore10suspending38BaseSuspendingScreenTaskController_obj6goBackEv")!=0x21b3024)return;
    const uint32_t *start=(const uint32_t *)original_ui_start;
    if(start[12]!=0x8ca20054 || start[14]!=0x14400008 ||
       start[17]!=0x8c590238 || start[22]!=0xae620054)return;
    original_additional=dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore7myshows31MyShowsMainScreenController_obj27appendAdditionalListPluginsEv");
    original_folders=dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore7myshows31MyShowsMainScreenController_obj26appendVideoProviderFoldersEv");
    original_deleted=dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore7myshows31MyShowsMainScreenController_obj31appendRecentlyDeletedListPluginEN2hx9ObjectPtrINS0_6applib7widgets14IQueryList_objEEE");
    int reorder_ready=(uintptr_t)original_additional==0x19eaa08 &&
        (uintptr_t)original_folders==0x19ee220 && (uintptr_t)original_deleted==0x19eaf6c;
    original_button_data=dlsym(RTLD_DEFAULT,"_ZN3com4tivo4iris7widgets10Button_obj8set_dataE7Dynamic");
    original_populate=(void *)0x1d5bd74;
    int art_ready=(uintptr_t)original_button_data==0x3008518 &&
        *(uintptr_t *)(0x48acb80+0xa4)==0x1d5bd74 &&
        (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core6locale14ImageAsset_obj5__newE6StringN2hx4NullIiEES7_")==0x327dfcc &&
        *(uintptr_t *)(0x49e9478+0x298)==0x290b5f4 &&
        (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN6StringC1EPKc")==0x3386e30 &&
        *(uintptr_t *)(0x49e36e0+0x178)==0x3239a44 &&
        *(uintptr_t *)(0x49e2750+0x178)==0x3239a44;
    original_view_layout=(void *)0x3239a44;
    unsigned patched=0;
    uintptr_t size=(uintptr_t)sysconf(_SC_PAGESIZE);
    for(uintptr_t slot=0x46bca60;slot<0x4ced0dc;slot+=4){
        uintptr_t before=*(uintptr_t *)slot,after=0;
        if(before==0x2b33458)after=(uintptr_t)idle;
        else if(before==0x2b25afc)after=(uintptr_t)transition;
        else if(before==0x21afca4)after=(uintptr_t)ui_start;
        else if(reorder_ready && before==0x19eaa08)after=(uintptr_t)additional;
        else if(reorder_ready && before==0x19ee220)after=(uintptr_t)folders;
        else if(reorder_ready && before==0x19eaf6c)after=(uintptr_t)deleted;
        else if(art_ready && before==0x3008518)after=(uintptr_t)button_data;
        else if(art_ready && before==0x1d5bd74)after=(uintptr_t)populate;
        if(!after)continue;
        if(!mprotect((void *)(slot&~(size-1)),size,PROT_READ|PROT_WRITE)){
            *(uintptr_t *)slot=after;patched++;
        }
    }
    if(art_ready){
        const uintptr_t slots[]={0x49e36e0+0x178,0x49e2750+0x178};
        for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++){
            uintptr_t slot=slots[i];
            if(!mprotect((void *)(slot&~(size-1)),size,PROT_READ|PROT_WRITE)){
                *(uintptr_t *)slot=(uintptr_t)view_layout;patched++;
            }
        }
    }
    fprintf(stderr,"OPENTIVO_YOUTUBE_ACTION installed=%u\n",patched);
}
