/* Select an existing Encore text list only for the private Torrents job and
 * finished tabs. Rendering, preview population, focus and activation stay in
 * the original Browse implementation. A scoped UI-thread timer invalidates
 * only its original query minder; the provider supplies all download state. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef OPENTE3_TORRENT_LIST_TEST
#include <dlfcn.h>
#include <sys/mman.h>
#include <unistd.h>
#endif

#ifndef FW_ADDRESS
#define FW_ADDRESS(address) ((void *)(uintptr_t)(address))
#endif
struct TorrentListText {int length;const char *data;};
static void (*original_torrent_list_type)(void **,void *);
static int (*original_torrent_has_preview)(void *,void **);
static void (*original_torrent_preview_pane)(void **,void *,void **);
static int (*original_torrent_mix_show_text)(void *);
static void (*original_torrent_query_properties)(void **,void *,void **);
static void (*original_torrent_list_freeze)(void **,void *);
static void (*original_torrent_list_destroy)(void **,void *);
static void torrent_list_watch(void *,unsigned);

static void *torrent_list_pointer(void *base,unsigned offset)
{
#ifdef OPENTE3_TORRENT_LIST_POINTER
    return OPENTE3_TORRENT_LIST_POINTER(base,offset);
#else
    void *value;memcpy(&value,(char *)base+offset,sizeof value);return value;
#endif
}

/* Read just a root string field from Trio's own JSON. Nested objects, escaped
 * values, partial IDs and prefix matches cannot select the private list. */
static int torrent_list_json_text(struct TorrentListText *out,
                                  const struct TorrentListText *json,const char *key)
{
    out->length=0;out->data=NULL;int depth=0;
    for(int i=0;i<json->length;i++){
        char c=json->data[i];
        if(c=='{' || c=='['){depth++;continue;}
        if(c=='}' || c==']'){depth--;continue;}
        if(c!='"')continue;
        int start=++i,escaped=0;
        while(i<json->length && json->data[i]!='"'){
            if(json->data[i]=='\\'){escaped=1;i++;}i++;
        }
        if(depth!=1 || escaped || i-start!=(int)strlen(key) ||
           memcmp(json->data+start,key,(size_t)(i-start)))continue;
        int p=i+1;
        while(p<json->length && strchr(" \n\r\t",json->data[p]))p++;
        if(p>=json->length || json->data[p++]!=':')continue;
        while(p<json->length && strchr(" \n\r\t",json->data[p]))p++;
        if(p>=json->length || json->data[p++]!='"')return 0;
        start=p;
        while(p<json->length && json->data[p]!='"' && json->data[p]!='\\')p++;
        if(p>=json->length || json->data[p]!='"')return 0;
        out->data=json->data+start;out->length=p-start;return 1;
    }
    return 0;
}
static int torrent_list_serialize(struct TorrentListText *json,void *object)
{
    void *trio=NULL;json->data=NULL;json->length=0;
    ((void (*)(void **,void **))FW_ADDRESS(0x7c1350))(&trio,&object);
    if(!trio)return 0;
    ((void (*)(struct TorrentListText *,void **,int))FW_ADDRESS(0x251d848))(json,&trio,0);
    return json->data && json->length>=2 && json->length<=1048576;
}
static unsigned torrent_list_json_scope(const struct TorrentListText *json,const char *key)
{
    struct TorrentListText id={0};
    if(!torrent_list_json_text(&id,json,key))return 0;
    static const char progress[]="tivo:mx.1610612738",finished[]="tivo:mx.1610612739";
    if(id.length==(int)sizeof progress-1 && !memcmp(id.data,progress,sizeof progress-1))return 2;
    if(id.length==(int)sizeof finished-1 && !memcmp(id.data,finished,sizeof finished-1))return 3;
    return 0;
}
static unsigned torrent_list_scope(void *mix)
{
    struct TorrentListText json={0};
    return torrent_list_serialize(&json,mix)?torrent_list_json_scope(&json,"mixId"):0;
}
static unsigned torrent_mapping_scope(void *args,void **selected)
{
    *selected=NULL;
    if(!args)return 0;
    void *get_object=torrent_list_pointer(torrent_list_pointer(args,0),152);
    if(!get_object)return 0;
    ((void (*)(void **,void *))get_object)(selected,args);
    struct TorrentListText json={0},type={0};
    if(!*selected || !torrent_list_serialize(&json,*selected) ||
       !torrent_list_json_text(&type,&json,"type") || type.length!=10 ||
       memcmp(type.data,"mixMapping",10))return 0;
    return torrent_list_json_scope(&json,"parentMixId");
}
static void torrent_browse_list_type(void **out,void *model)
{
    original_torrent_list_type(out,model);
    if(!out || !model || torrent_list_pointer(model,0)!=FW_ADDRESS(0x48d43f0))return;
    void *mix=NULL;
    /* Verified get_mix: original model+80, without invoking a changed vtable. */
    ((void (*)(void **,void *))FW_ADDRESS(0x1f31c60))(&mix,model);
    if(!mix)return;
    unsigned scope=torrent_list_scope(mix);
    torrent_list_watch(model,scope);
    if(!scope)return;
    void *text_list=torrent_list_pointer(FW_ADDRESS(0x4d49330),0);
    if(!text_list || torrent_list_pointer(text_list,0)!=FW_ADDRESS(0x48d4338))return;
    int index;memcpy(&index,(char *)text_list+16,sizeof index);
    if(index!=3)return; /* Original THREE_COLUMN_TEXT_LIST, not a rental type. */
    if(*out==text_list)return;
    *out=text_list;
    static unsigned last_scope;static void *last_type;
    if(scope!=last_scope || text_list!=last_type){
        fprintf(stderr,"OPENTE3_TORRENT_LIST mix=%u type=THREE_COLUMN_TEXT_LIST\n",scope);
        last_scope=scope;last_type=text_list;
    }
}

/* The firmware's first preview gate tests the task's root mix. Torrents is
 * still a left-navigation task, so changing a child's screenType alone cannot
 * enable its right pane. Ask the verified original middle-list getter for the
 * active child instead, and enable the same original preview lifecycle only
 * for In progress / Finished. No pane, text, image, or navigation is drawn here. */
static int torrent_browse_has_preview(void *controller,void **highlight)
{
    int result=original_torrent_has_preview(controller,highlight);
    if(result || !controller || !highlight || !*highlight ||
       torrent_list_pointer(controller,0)!=FW_ADDRESS(0x48cdd60))return result;
    void *main_model=NULL,*middle=NULL,*model=NULL,*mix=NULL;
    ((void (*)(void **,void *))FW_ADDRESS(0x1ee36d0))(&main_model,controller);
    if(!main_model || torrent_list_pointer(main_model,0)!=FW_ADDRESS(0x48cdb28))return result;
    ((void (*)(void **,void *))FW_ADDRESS(0x1ede13c))(&middle,main_model);
    if(!middle)return result;
    void *real=torrent_list_pointer(torrent_list_pointer(middle,0),16);
    if(!real)return result;
    model=((void *(*)(void *))real)(middle);
    if(!model || torrent_list_pointer(model,0)!=FW_ADDRESS(0x48d43f0))return result;
    ((void (*)(void **,void *))FW_ADDRESS(0x1f31c60))(&mix,model);
    if(!mix)return result;
    unsigned scope=torrent_list_scope(mix);
    if(!scope)return result;
    static unsigned last_scope;
    if(last_scope!=scope){
        fprintf(stderr,"OPENTE3_TORRENT_LIST_PREVIEW mix=%u original=%d enabled=1\n",scope,result);
        last_scope=scope;
    }
    return 1;
}

/* Movie/series previews are text-only in the original Browse factory. The
 * existing mix preview has its own image component, sizing and async loader.
 * Select that original pane only for mapping notes in our two private lists;
 * the selected mix and its leaf/activation behavior are never changed. */
static void torrent_browse_preview_pane(void **out,void *analyzer,void **arguments)
{
    if(!out || !analyzer || !arguments || !*arguments ||
       torrent_list_pointer(analyzer,0)!=FW_ADDRESS(0x4a0de60))goto fallback;
    void *args=NULL,*selected=NULL,*mapping=NULL,*child=NULL,*mix=NULL;
    ((void (*)(void **,void **))FW_ADDRESS(0x2c26458))(&args,arguments);
    if(!args)goto fallback;
    unsigned scope=torrent_mapping_scope(args,&selected);
    if(!scope)goto fallback;
    ((void (*)(void **,void **))FW_ADDRESS(0xb91a34))(&mapping,&selected);
    if(!mapping)goto fallback;
    void *fields=torrent_list_pointer(mapping,20);
    if(!fields)goto fallback;
    void *get_field=torrent_list_pointer(torrent_list_pointer(fields,0),156);
    if(!get_field)goto fallback;
    ((void (*)(void **,void *,int))get_field)(&child,fields,475);
    if(!child)goto fallback;
    ((void (*)(void **,void **))FW_ADDRESS(0x811918))(&mix,&child);
    if(!mix)goto fallback;
    ((void (*)(void **,void *,void **,void **))FW_ADDRESS(0x2cd50b8))(out,analyzer,&mix,&args);
    if(*out){
        fprintf(stderr,"OPENTE3_TORRENT_ART_PANE mix=%u type=originalMix\n",scope);
        return;
    }
fallback:
    original_torrent_preview_pane(out,analyzer,arguments);
}

/* The original image pane normally shows its text only for uiTransition
 * leaves. Its existing text slots are also appropriate for our two lists.
 * Scope through the retained original mapping arguments, never the library
 * mix ID or leaf flag, so ordinary previews keep their original behavior. */
static int torrent_mix_show_text(void *model)
{
    int result=original_torrent_mix_show_text(model);
    if(result || !model || torrent_list_pointer(model,0)!=FW_ADDRESS(0x4a191f0))return result;
    void *args=NULL,*selected=NULL;
    ((void (*)(void **,void *))FW_ADDRESS(0x2ddc34c))(&args,model);
    unsigned scope=torrent_mapping_scope(args,&selected);
    if(!scope)return result;
    fprintf(stderr,"OPENTE3_TORRENT_ART_TEXT mix=%u enabled=1\n",scope);
    return 1;
}

/* Browse normally caches a tab's entire child query in mScreenQueryCache.
 * The stock non-cacheable policy keeps the two changing private tabs fresh;
 * ordinary browse/search/title queries retain their original policy. */
static void torrent_list_query_properties(void **out,void *model,void **mix)
{
    if(model && mix && *mix && torrent_list_pointer(model,0)==FW_ADDRESS(0x48d43f0) &&
       torrent_list_scope(*mix)){
        void *policy=torrent_list_pointer(FW_ADDRESS(0x4d493bc),0);
        if(policy){*out=policy;return;}
    }
    original_torrent_query_properties(out,model,mix);
}

struct TorrentListRefresh {void *model,*timer;unsigned scope,visible,rooted;};
static struct TorrentListRefresh torrent_refresh[8];
static void *torrent_visible_model;
static int torrent_refresh_enabled;

static struct TorrentListRefresh *torrent_refresh_state(void *model)
{
    for(unsigned i=0;i<8;i++)if(torrent_refresh[i].model==model)return &torrent_refresh[i];
    return NULL;
}

static int torrent_list_invalidate(void *model)
{
    void *minder=torrent_list_pointer(model,12);
    if(!minder)return 0;
    void *real=torrent_list_pointer(torrent_list_pointer(minder,0),16);
    if(!real)return 0;
    minder=((void *(*)(void *))real)(minder);
    if(!minder)return 0;
    void *table=torrent_list_pointer(minder,0);
    /* These inherited slots establish the original base layout, including
     * the pending-fetch vector. Never apply that layout to another minder. */
    if(!table || torrent_list_pointer(table,256)!=FW_ADDRESS(0x259a05c) ||
       torrent_list_pointer(table,260)!=FW_ADDRESS(0x2598b68) ||
       torrent_list_pointer(table,284)!=FW_ADDRESS(0x259996c))return 0;
    void *pending=NULL;
    ((void (*)(void **,void *))FW_ADDRESS(0x259996c))(&pending,minder);
    int count=0;if(pending)memcpy(&count,(char *)pending+4,sizeof count);
    if(count || *((unsigned char *)minder+56))return 0;
    /* Invalidate the existing query's item cache, then let the original list
     * plugin refetch through its normal asynchronous Mind transport. The
     * same list state/focus and preview widgets survive this notification. */
    void *unused[2]={0};
    ((void (*)(void *,void *))FW_ADDRESS(0x259a05c))(unused,minder);
    ((void (*)(void *,void *))FW_ADDRESS(0x2598b68))(unused,minder);
    return 1;
}

static void torrent_list_poll(void **out,void *model)
{
    *out=NULL;
    struct TorrentListRefresh *state=torrent_refresh_state(model);
    if(!state || !state->timer || !state->visible || torrent_visible_model!=model ||
       torrent_list_pointer(model,0)!=FW_ADDRESS(0x48d43f0))return;
    void *mix=torrent_list_pointer(model,80);
    unsigned scope=mix?torrent_list_scope(mix):0;
    if(scope!=state->scope || !scope)return;
    if(torrent_list_invalidate(model))
        fprintf(stderr,"OPENTE3_TORRENT_LIST_REFRESH mix=%u method=originalInvalidate\n",scope);
}

static void torrent_list_watch(void *model,unsigned scope)
{
    if(!torrent_refresh_enabled)return;
    /* Finished is read afresh when the tab is opened. Keep only In progress
       on the timer so its changing rows stay current without flicker. */
    if(scope!=2){torrent_visible_model=NULL;return;}
    struct TorrentListRefresh *state=torrent_refresh_state(model);
    if(!state){
        for(unsigned i=0;i<8;i++)if(!torrent_refresh[i].model){state=&torrent_refresh[i];break;}
        if(!state)return;
        /* Both retained Haxe objects are registered before storing pointers.
         * Destroy releases this slot for later Browse sessions. */
        if(!state->rooted){
            ((void (*)(void **))FW_ADDRESS(0x333ca34))(&state->model);
            ((void (*)(void **))FW_ADDRESS(0x333ca34))(&state->timer);
            state->rooted=1;
        }
        state->model=model;
    }
    state->scope=scope;state->visible=1;torrent_visible_model=model;
    if(!state->timer){
        void *volatile callback=NULL,*volatile timer=NULL;
        ((void (*)(void **,void *,void (*)(void **,void *)))FW_ADDRESS(0x33805ac))(
            (void **)&callback,model,torrent_list_poll);
        ((void (*)(void **,double))FW_ADDRESS(0x77249c))((void **)&timer,5000.0);
        if(!timer)return;
        ((void **)timer)[7]=(void *)callback;
        state->timer=(void *)timer;
        fprintf(stderr,"OPENTE3_TORRENT_LIST_TIMER mix=%u intervalMs=5000\n",scope);
    }
}

static void torrent_list_freeze(void **out,void *model)
{
    struct TorrentListRefresh *state=torrent_refresh_state(model);
    if(state)state->visible=0;
    if(torrent_visible_model==model)torrent_visible_model=NULL;
    original_torrent_list_freeze(out,model);
}

static void torrent_list_destroy(void **out,void *model)
{
    struct TorrentListRefresh *state=torrent_refresh_state(model);
    if(state){
        if(state->timer){void *unused[2]={0};
            ((void (*)(void *,void *))FW_ADDRESS(0x77357c))(unused,state->timer);}
        state->timer=NULL;state->model=NULL;state->visible=state->scope=0;
        /* Roots refer to these stable static slots and remain registered. */
    }
    if(torrent_visible_model==model)torrent_visible_model=NULL;
    original_torrent_list_destroy(out,model);
}

#ifndef OPENTE3_TORRENT_LIST_TEST
__attribute__((constructor)) static void install_torrent_browse_list(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore6browse14BrowseList_obj5__newEb")!=0x1f4470c ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore6browse18BrowseListType_obj22THREE_COLUMN_TEXT_LISTE")!=0x4d49330 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core4trio14TrioObject_obj9serializeEN2hx9ObjectPtrINS2_15ITrioObject_objEEEi")!=0x251d848)return;
    static const uint32_t get_type[]={0x8ca30024,0x00801021,0x03e00008,0xac830000};
    static const uint32_t get_mix[]={0x8ca30050,0x00801021,0x03e00008,0xac830000};
    static const uint32_t preview_gate[]={0x3c1c02cc,0x279cbb40,0x0399e021,0x27bdffa0};
    static const uint32_t get_main[]={0x3c1c02cc,0x279cd110,0x0399e021,0x27bdffd8};
    static const uint32_t get_middle[]={0x27bdffe0,0xafbf001c,0xafb00018,0xafbc0010};
    static const uint32_t create_pane[]={0x3c1c01e2,0x279cca30,0x0399e021,0x27bdfdb8};
    static const uint32_t create_mix[]={0x3c1c01e2,0x279cf074,0x0399e021,0x27bdff90};
    static const uint32_t show_text[]={0x3c1c01d6,0x279cd3a8,0x0399e021,0x27bdffd0};
    static const uint32_t get_args[]={0x8ca30008,0x00801021,0x03e00008,0xac830000};
    void **slot=FW_ADDRESS(0x48d44a0),**preview_slot=FW_ADDRESS(0x48cdf3c),**pane_slot=FW_ADDRESS(0x4a0df00),
         **text_slot=FW_ADDRESS(0x4a1931c),**query_slot=FW_ADDRESS(0x48d4490),
         **freeze_slot=FW_ADDRESS(0x48d4508),**destroy_slot=FW_ADDRESS(0x48d450c);
    if(torrent_list_pointer(slot,0)!=FW_ADDRESS(0x1f3421c) ||
       torrent_list_pointer(preview_slot,0)!=FW_ADDRESS(0x1ee4ca0) ||
       torrent_list_pointer(pane_slot,0)!=FW_ADDRESS(0x2cd76fc) ||
       torrent_list_pointer(text_slot,0)!=FW_ADDRESS(0x2d86f58) ||
       torrent_list_pointer(query_slot,0)!=FW_ADDRESS(0x1f37494) ||
       torrent_list_pointer(freeze_slot,0)!=FW_ADDRESS(0x1f3a064) ||
       torrent_list_pointer(destroy_slot,0)!=FW_ADDRESS(0x1f353c4) ||
       torrent_list_pointer(FW_ADDRESS(0x48cdb28),216)!=FW_ADDRESS(0x1ede13c) ||
       memcmp(FW_ADDRESS(0x1f3421c),get_type,sizeof get_type) ||
       memcmp(FW_ADDRESS(0x1f31c60),get_mix,sizeof get_mix) ||
       memcmp(FW_ADDRESS(0x1ee4ca0),preview_gate,sizeof preview_gate) ||
       memcmp(FW_ADDRESS(0x1ee36d0),get_main,sizeof get_main) ||
       memcmp(FW_ADDRESS(0x1ede13c),get_middle,sizeof get_middle) ||
       memcmp(FW_ADDRESS(0x2cd76fc),create_pane,sizeof create_pane) ||
       memcmp(FW_ADDRESS(0x2cd50b8),create_mix,sizeof create_mix) ||
       memcmp(FW_ADDRESS(0x2d86f58),show_text,sizeof show_text) ||
       memcmp(FW_ADDRESS(0x2ddc34c),get_args,sizeof get_args) ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN4haxe9Timer_obj5__newEd")!=0x77249c ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core12queryminders23ResultSetMinderBase_obj15beginInvalidateEv")!=0x259a05c ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core12queryminders23ResultSetMinderBase_obj16finishInvalidateEv")!=0x2598b68)return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!page || (page&(page-1)) ||
       mprotect((void *)((uintptr_t)slot&~(page-1)),page,PROT_READ|PROT_WRITE) ||
       mprotect((void *)((uintptr_t)preview_slot&~(page-1)),page,PROT_READ|PROT_WRITE) ||
       mprotect((void *)((uintptr_t)pane_slot&~(page-1)),page,PROT_READ|PROT_WRITE) ||
       mprotect((void *)((uintptr_t)text_slot&~(page-1)),page,PROT_READ|PROT_WRITE) ||
       mprotect((void *)((uintptr_t)query_slot&~(page-1)),page,PROT_READ|PROT_WRITE) ||
       mprotect((void *)((uintptr_t)freeze_slot&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    original_torrent_list_type=FW_ADDRESS(0x1f3421c);
    original_torrent_has_preview=FW_ADDRESS(0x1ee4ca0);
    original_torrent_preview_pane=FW_ADDRESS(0x2cd76fc);
    original_torrent_mix_show_text=FW_ADDRESS(0x2d86f58);
    original_torrent_query_properties=FW_ADDRESS(0x1f37494);
    original_torrent_list_freeze=FW_ADDRESS(0x1f3a064);
    original_torrent_list_destroy=FW_ADDRESS(0x1f353c4);
    *slot=(void *)torrent_browse_list_type;
    *preview_slot=(void *)torrent_browse_has_preview;
    *pane_slot=(void *)torrent_browse_preview_pane;
    *text_slot=(void *)torrent_mix_show_text;
    *query_slot=(void *)torrent_list_query_properties;
    *freeze_slot=(void *)torrent_list_freeze;
    *destroy_slot=(void *)torrent_list_destroy;
    torrent_refresh_enabled=1;
}
#endif
