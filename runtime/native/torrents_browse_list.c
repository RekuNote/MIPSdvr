/* Select an existing Encore text list only for the private Torrents job and
 * finished tabs. Rendering, preview population, focus and activation stay in
 * the original Browse implementation. No download state or timer lives here. */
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

static void *torrent_list_pointer(void *base,unsigned offset)
{void *value;memcpy(&value,(char *)base+offset,sizeof value);return value;}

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
         **text_slot=FW_ADDRESS(0x4a1931c);
    if(torrent_list_pointer(slot,0)!=FW_ADDRESS(0x1f3421c) ||
       torrent_list_pointer(preview_slot,0)!=FW_ADDRESS(0x1ee4ca0) ||
       torrent_list_pointer(pane_slot,0)!=FW_ADDRESS(0x2cd76fc) ||
       torrent_list_pointer(text_slot,0)!=FW_ADDRESS(0x2d86f58) ||
       torrent_list_pointer(FW_ADDRESS(0x48cdb28),216)!=FW_ADDRESS(0x1ede13c) ||
       memcmp(FW_ADDRESS(0x1f3421c),get_type,sizeof get_type) ||
       memcmp(FW_ADDRESS(0x1f31c60),get_mix,sizeof get_mix) ||
       memcmp(FW_ADDRESS(0x1ee4ca0),preview_gate,sizeof preview_gate) ||
       memcmp(FW_ADDRESS(0x1ee36d0),get_main,sizeof get_main) ||
       memcmp(FW_ADDRESS(0x1ede13c),get_middle,sizeof get_middle) ||
       memcmp(FW_ADDRESS(0x2cd76fc),create_pane,sizeof create_pane) ||
       memcmp(FW_ADDRESS(0x2cd50b8),create_mix,sizeof create_mix) ||
       memcmp(FW_ADDRESS(0x2d86f58),show_text,sizeof show_text) ||
       memcmp(FW_ADDRESS(0x2ddc34c),get_args,sizeof get_args))return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!page || (page&(page-1)) ||
       mprotect((void *)((uintptr_t)slot&~(page-1)),page,PROT_READ|PROT_WRITE) ||
       mprotect((void *)((uintptr_t)preview_slot&~(page-1)),page,PROT_READ|PROT_WRITE) ||
       mprotect((void *)((uintptr_t)pane_slot&~(page-1)),page,PROT_READ|PROT_WRITE) ||
       mprotect((void *)((uintptr_t)text_slot&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    original_torrent_list_type=FW_ADDRESS(0x1f3421c);
    original_torrent_has_preview=FW_ADDRESS(0x1ee4ca0);
    original_torrent_preview_pane=FW_ADDRESS(0x2cd76fc);
    original_torrent_mix_show_text=FW_ADDRESS(0x2d86f58);
    *slot=(void *)torrent_browse_list_type;
    *preview_slot=(void *)torrent_browse_has_preview;
    *pane_slot=(void *)torrent_browse_preview_pane;
    *text_slot=(void *)torrent_mix_show_text;
}
#endif
