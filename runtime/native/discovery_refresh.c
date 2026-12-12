/* Keep firmware placeholders responsive and refetch the same discovery bar
 * after its permitted artwork finishes. All calls run on the original Haxe
 * event loop; no remote keys, replacement widgets or renderer are involved. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

typedef void (*ChangeScreen)(void *,void *,void **,int,void **);
typedef void (*Callback)(void **,void *);
static ChangeScreen original_change;
/* The tile-background container must stay visible in either theme. Wine's
 * native shadow flag independently suppresses only the obsolete shadow. */
static void (*original_layer_construct)(void *);
static void *update_layer;
static int update_layer_rooted,update_hidden,previous_visible[2];
static void *update_discovery_display(unsigned index)
{
    /* DiscoveryBarLayerView also owns shared decoration images. Its checked
     * constructor stores the widget container at 0xa4 and the tile-background
     * container at 0xa8. Hide these two native children, never the layer. */
    if(!update_layer || index>1)return NULL;
    void *component=((void **)update_layer)[41+index],*display=NULL;
    if(!component)return NULL;
    component=((void *(*)(void *))(*(uintptr_t **)component)[4])(component);
    ((void(*)(void **,void *))0x324e92c)(&display,component);
    return display;
}
int opentivo_update_discovery_visibility(int hidden)
{
    if(!update_layer)return 0;
    int all_hidden=hidden;
    for(unsigned i=0;i<2;i++){
        void *display=update_discovery_display(i);
        if(!display){all_hidden=0;continue;}
        if(hidden){
            if(!update_hidden)previous_visible[i]=((int(*)(void *))0x32e132c)(display);
            ((int(*)(void *,int))0x32e12b4)(display,0);
        }else if(update_hidden){
            ((int(*)(void *,int))0x32e12b4)(display,previous_visible[i]);
        }
        if(((int(*)(void *))0x32e132c)(display))all_hidden=0;
    }
    update_hidden=hidden;
    return all_hidden;
}
static int update_can_focus(void *self)
{
    extern int opentivo_update_gold_focus_blocked(void *);
    if(update_hidden || opentivo_update_gold_focus_blocked(NULL)){
        void *display=NULL,*widgets=NULL,*background=NULL;
        ((void(*)(void **,void *))0x324e92c)(&display,self);
        if(update_hidden){widgets=update_discovery_display(0);background=update_discovery_display(1);}
        for(int i=0;display && i<40;i++){
            if(display==widgets || display==background || opentivo_update_gold_focus_blocked(display))return 0;
            void *parent=NULL;((void(*)(void **,void *))0x32e2b84)(&parent,display);display=parent;
        }
    }
    return ((int(*)(void *))0x3243eb4)(self);
}
static volatile int *native_panel_count=(volatile int *)0x4d3b7cc;
static void discovery_layer_construct(void *self)
{
    /* Set ResLayers' native panel limit before either reflective creation or
     * the normal factory constructs the background images. */
    int before=*native_panel_count;
    if(before>4)*native_panel_count=4;
    original_layer_construct(self);
    if(!update_layer_rooted){((void(*)(void **))0x333ca34)(&update_layer);update_layer_rooted=1;}
    update_layer=self;
    if(update_hidden)opentivo_update_discovery_visibility(1);
    fprintf(stderr,"OPENTE3_DISCOVERY_PANEL_LIMIT before=%d after=%d\n",before,*native_panel_count);
}
static void (*original_background)(void *,void *,void *,int);
static int (*original_shadow)(void *,int);
static int discovery_shadow_visible(int visible)
{
    const char *theme=getenv("OPENTE3_UI_THEME");
    return theme && !strcmp(theme,"wine_red") ? visible : 1;
}
static void discovery_background(void *out,void *self,void *color,int visible)
{
    static unsigned seen;
    int applied=1;
    if(seen++<4)fprintf(stderr,"OPENTE3_DISCOVERY_BACKGROUND requested=%d restored=%d\n",visible,applied);
    original_background(out,self,color,applied);
}
static int discovery_shadow(void *self,int visible)
{
    static unsigned seen;
    int applied=discovery_shadow_visible(visible);
    if(seen++<4)fprintf(stderr,"OPENTE3_DISCOVERY_SHADOW requested=%d restored=%d\n",visible,applied);
    return original_shadow(self,applied);
}
struct Refresh {void *model,*timer,*screen;int height;unsigned revision,idle;};
static struct Refresh active[16];

static unsigned ready_revision(void)
{
    FILE *file=fopen("/etc/opente3-discovery-art-ready","r");
    if(!file)return 0;
    char text[32];size_t size=fread(text,1,sizeof text-1,file);fclose(file);
    unsigned value=0;
    for(size_t i=0;i<size && text[i]>='0' && text[i]<='9';i++)
        value=value*10u+(unsigned)(text[i]-'0');
    return value;
}
static void poll_artwork(void **out,void *model)
{
    *out=NULL;struct Refresh *state=NULL;
    for(unsigned i=0;i<16;i++)if(active[i].model==model){state=&active[i];break;}
    if(!state || !state->timer)return;
    if(!((void **)model)[3]){
        /* Central can reuse this cached model without ChangeScreen being
         * called again. Keep its timer dormant while away, so late artwork
         * still refreshes when the original model becomes active again. */
        if(state->idle<0xffffffffu)++state->idle;
        return;
    }
    state->idle=0;
    unsigned revision=ready_revision();
    if(!revision || revision==state->revision)return;
    state->revision=revision;
    void *memento=NULL,*screen=state->screen,*unused=NULL;
    ((void (*)(void **,void *))0x1c9d140)(&memento,model);
    original_change(&unused,model,&screen,state->height,&memento);
    fprintf(stderr,"OPENTE3_DISCOVERY_ART_REFRESH revision=%u\n",revision);
}
static void change_screen(void *out,void *model,void **screen,int height,void **memento)
{
    struct Refresh *state=NULL;
    for(unsigned i=0;i<16;i++)if(active[i].model==model){state=&active[i];break;}
    if(!state)for(unsigned i=0;i<16;i++)if(!active[i].model){state=&active[i];break;}
    if(!state){
        /* Bound retained native models. Reclaim only an inactive timer if
         * this session has visited more than sixteen discovery contexts. */
        for(unsigned i=0;i<16;i++)if(active[i].idle && (!state || active[i].idle>state->idle))state=&active[i];
        if(state){
            void *unused=NULL;
            ((void (*)(void **,void *))0x77357c)(&unused,state->timer);
            *state=(struct Refresh){0};
        }
    }
    if(!state){original_change(out,model,screen,height,memento);return;}
    state->model=model;state->screen=*screen;state->height=height;
    state->revision=ready_revision();state->idle=0;
    if(!state->timer){
        void *volatile callback=NULL,*volatile timer=NULL;
        ((void (*)(void **,void *,Callback))0x33805ac)((void **)&callback,model,poll_artwork);
        ((void (*)(void **,double))0x77249c)((void **)&timer,500.0);
        /* haxe.Timer's GC-marked dynamic run field, initialized in 0x771f80. */
        ((void **)timer)[7]=(void *)callback;
        state->timer=(void *)timer;
        FILE *capability=fopen("/etc/opente3-discovery-timer-capability","w");
        if(capability){fputs("1\n",capability);fclose(capability);}
    }
    original_change(out,model,screen,height,memento);
}

__attribute__((constructor)) static void install_discovery_refresh(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore9discovery17CandyBarModel_obj5__newEN2hx9ObjectPtrINS0_4core4trio7mindrpc12IContext_objEEEi")!=0x1c9cbfc ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN4haxe9Timer_obj5__newEd")!=0x77249c ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN2hx21CreateMemberFunction0EPNS_6ObjectEPF7DynamicS1_E")!=0x33805ac)return;
    uintptr_t slots[]={0x4897b00};
    for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++)
        if(*(uintptr_t *)slots[i]!=0x1c9dbd0)return;
    original_change=(ChangeScreen)0x1c9dbd0;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4iris9framework22FocusableComponent_obj17canGainStageFocusEv")==0x3243eb4){
        /* Block input to the hidden discovery subtree without changing its
         * shared Iris layout, which also owns Central's native menu frame. */
        for(uintptr_t *slot=(void *)0x46bca60;slot<(uintptr_t *)0x4ced0dc;slot++)
            if(*slot==0x3243eb4 && !mprotect((void *)((uintptr_t)slot&~(page-1)),page,PROT_READ|PROT_WRITE))
                *slot=(uintptr_t)update_can_focus;
    }
    for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++){
        if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
        *(uintptr_t *)slots[i]=(uintptr_t)change_screen;
    }
    fprintf(stderr,"OPENTE3_DISCOVERY_ART_TIMER installed=1\n");
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore6layers25DiscoveryBarLayerView_obj5__newEv")==0x1ba21a8 &&
       *(uintptr_t *)0x487c600==0x1ba032c && *(uintptr_t *)0x487c604==0x1ba038c &&
       *(uintptr_t *)0x4bd7ccc==0x1b9f70c && *(uintptr_t *)0x4bd5eec==0x4d3b7cc){
        if(mprotect((void *)(0x487c600&~(page-1)),page,PROT_READ|PROT_WRITE) ||
           mprotect((void *)(0x4bd7ccc&~(page-1)),page,PROT_READ|PROT_WRITE))return;
        original_layer_construct=(void (*)(void *))0x1b9f70c;
        *(uintptr_t *)0x4bd7ccc=(uintptr_t)discovery_layer_construct;
        original_background=(void (*)(void *,void *,void *,int))0x1ba032c;
        original_shadow=(int (*)(void *,int))0x1ba038c;
        *(uintptr_t *)0x487c600=(uintptr_t)discovery_background;
        *(uintptr_t *)0x487c604=(uintptr_t)discovery_shadow;
        fprintf(stderr,"OPENTE3_DISCOVERY_NATIVE_DECORATION installed=1\n");
    }

}
