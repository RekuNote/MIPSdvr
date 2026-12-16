/* Expose the original Watch now and bookmark actions for library series.
 * In tcdui b-tcdclient-20-7-4-mr, SeriesMenuModel::update (0x303538c)
 * omits its existing addBookmarkingMenu slot. That helper (0x31cb784) also
 * requires episode content that SeriesActionsService deliberately omits.
 * Before this class's inherited OnePass builder, use the original MenuBuilder,
 * ContentLocator and menuAddToMyShows callback. Collection identity stays a
 * series; only an owned collection with known available episodes gets a row.
 * SeriesMenuModel also omits ProgramMenuDelegate's Watch now builder. Run
 * that builder on a real ProgramMenuDelegate, using the same builder,
 * callbacks and task model, only when an actual episode IP-VOD group exists.
 * Its current virtual slot retains the download-route menu adapter.
 * No executable instructions, layout, rendering or navigation are replaced. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef OPENTE3_SERIES_BOOKMARK_TEST
#include <dlfcn.h>
#include <sys/mman.h>
#include <unistd.h>
#endif

struct BookmarkText {int length;const char *data;};
#ifndef FW_ADDRESS
#define FW_ADDRESS(address) ((void *)(uintptr_t)(address))
#endif
static void (*original_series_onepass)(void *,void *,void **);
static void *(*original_bookmark_telemetry)(void **,void *);
static uintptr_t bookmark_method(void *object,unsigned offset)
{
#ifdef SERIES_BOOKMARK_METHOD
    return SERIES_BOOKMARK_METHOD(object,offset);
#else
    uintptr_t result;memcpy(&result,(char *)*(void **)object+offset,sizeof result);return result;
#endif
}

/* Collection serialization is valid JSON. Keep nested values bounded and
 * ignore delimiters inside strings when selecting an offer-group example. */
static int bookmark_container(const struct BookmarkText *json,int start,struct BookmarkText *value)
{
    char stack[64];int depth=0,quoted=0;
    for(int p=start;p<json->length;p++){
        char c=json->data[p];
        if(quoted){if(c=='\\')p++;else if(c=='"')quoted=0;continue;}
        if(c=='"'){quoted=1;continue;}
        if(c=='{' || c=='['){if(depth==64)return 0;stack[depth++]=c;}
        else if(c=='}' || c==']'){
            if(!depth || stack[--depth]!=(c=='}'?'{':'['))return 0;
            if(!depth){value->data=json->data+start;value->length=p-start+1;return p+1;}
        }
    }
    return 0;
}

/* Read only a plain, top-level serialized Trio field. Nested fields, escaped
 * names/values, duplicate fields and nonliteral booleans cannot enable a row. */
static int bookmark_field(const struct BookmarkText *json,const char *name,
                          struct BookmarkText *value,int *boolean)
{
    int depth=0,found=0;
    value->length=0;value->data=NULL;*boolean=0;
    for(int i=0;i<json->length;i++){
        char c=json->data[i];
        if(c=='{' || c=='['){depth++;continue;}
        if(c=='}' || c==']'){depth--;continue;}
        if(c!='"')continue;
        int start=++i,escaped=0;
        while(i<json->length && json->data[i]!='"'){
            if(json->data[i]=='\\'){escaped=1;i++;}i++;
        }
        if(i>=json->length)return 0;
        if(depth!=1 || escaped || i-start!=(int)strlen(name) ||
           memcmp(json->data+start,name,(size_t)(i-start)))continue;
        int p=i+1;
        while(p<json->length && strchr(" \t\r\n",json->data[p]))p++;
        if(p>=json->length || json->data[p++]!=':')continue;
        if(found++)return 0;
        while(p<json->length && strchr(" \t\r\n",json->data[p]))p++;
        if(p>=json->length)return 0;
        if(json->data[p]=='"'){
            start=++p;
            while(p<json->length && json->data[p]!='"' && json->data[p]!='\\')p++;
            if(p>=json->length || json->data[p]!='"')return 0;
            value->data=json->data+start;value->length=p-start;
        }else if(json->data[p]=='{' || json->data[p]=='['){
            if(!bookmark_container(json,p,value))return 0;
        }else if(json->data[p]>='0' && json->data[p]<='9'){
            start=p;while(p<json->length && json->data[p]>='0' && json->data[p]<='9')p++;
            value->data=json->data+start;value->length=p-start;
        }else if(p+4<json->length && !memcmp(json->data+p,"true",4) &&
                 strchr(" \t\r\n,}",json->data[p+4]))*boolean=1;
    }
    return found==1;
}
static int bookmark_text_is(const struct BookmarkText *text,const char *value)
{return text->data && text->length==(int)strlen(value) && !memcmp(text->data,value,(size_t)text->length);}
static int bookmark_local_collection_id(const struct BookmarkText *id)
{
    if(!id->data || id->length<9 || id->length>18 || memcmp(id->data,"tivo:cl.",8))return 0;
    uint32_t number=0;
    for(int i=8;i<id->length;i++){
        unsigned digit=(unsigned)(id->data[i]-'0');
        if(digit>9 || number>(UINT32_MAX-digit)/10)return 0;
        number=number*10+digit;
    }
    return number>=0x20000000u && number<0x40000000u;
}
/* The original confirmation telemetry (not the bookmark operation) treats
 * every ContentLocator as a single-content locator. A valid series locator
 * has collectionId/key223 and no contentId/key43. Its null Id cast is then
 * dereferenced at 0x1057c5c. Do not invent an episode ID for a saved series:
 * omit only this optional telemetry call for our local collection identity.
 * The native confirmation and its dismissal remain with their controller. */
static void *bookmark_confirmation_telemetry(void **out,void *controller)
{
    if(controller && *(uintptr_t*)controller==0x477eb78u){
        void *model=NULL,*locator=NULL,*scalar=NULL,*id=NULL;
        struct BookmarkText external={0},collection={0};
        ((void(*)(void**,void*))bookmark_method(controller,472))(&model,controller);
        if(model){
            ((void(*)(struct BookmarkText*,void*))bookmark_method(model,204))(&external,model);
            if(!external.data){
                ((void(*)(void**,void*))bookmark_method(model,220))(&locator,model);
                void *fields=locator?((void**)locator)[5]:NULL;
                if(fields){
                    ((void(*)(void**,void*,int))bookmark_method(fields,156))(&scalar,fields,43);
                    ((void(*)(void**,void**))FW_ADDRESS(0x793d68))(&id,&scalar);
                    if(!id){
                        scalar=NULL;
                        ((void(*)(void**,void*,int))bookmark_method(fields,156))(&scalar,fields,223);
                        ((void(*)(void**,void**))FW_ADDRESS(0x793d68))(&id,&scalar);
                        if(id){
                            ((void(*)(struct BookmarkText*,void*))bookmark_method(id,48))(&collection,id);
                            if(bookmark_local_collection_id(&collection)){
                                static unsigned seen;
                                if(seen++<4)fprintf(stderr,"OPENTE3_SERIES_BOOKMARK telemetry_collection_only=1\n");
                                return out;
                            }
                        }
                    }
                }
            }
        }
    }
    return original_bookmark_telemetry(out,controller);
}
static int bookmark_telemetry_guard(const uint32_t *code,uint32_t slot,uint32_t getter,
                                    uint32_t field_instruction,uint32_t crash_instruction)
{
    return code && code[0]==0x3c1c03c2u && code[1]==0x279c09b4u &&
        code[2]==0x0399e021u && code[3]==0x27bdfe80u &&
        slot==0x1057a94u && getter==0x10540b8u &&
        field_instruction==0x2406002bu && crash_instruction==0x8ca20000u;
}
static int bookmark_series_available(const struct BookmarkText *json)
{
    struct BookmarkText kind,id,availability;int ignored,available;
    if(!json->data || json->length<2 || json->length>1048576 ||
       !bookmark_field(json,"collectionType",&kind,&ignored) ||
       !bookmark_text_is(&kind,"series") ||
       !bookmark_field(json,"collectionId",&id,&ignored) ||
       !bookmark_field(json,"hasBroadbandOffers",&availability,&available) ||
       !available || availability.data || id.length<9 || id.length>18 ||
       memcmp(id.data,"tivo:cl.",8))return 0;
    uint32_t number=0;
    for(int i=8;i<id.length;i++){
        unsigned digit=(unsigned)(id.data[i]-'0');
        if(digit>9 || number>214748364u)return 0;
        number=number*10+digit;
    }
    return number>=0x20000000u && number<0x40000000u;
}
static int series_watch_available(const struct BookmarkText *json)
{
    struct BookmarkText groups={0};int ignored;
    if(!bookmark_series_available(json) ||
       !bookmark_field(json,"broadbandOfferGroupForCollectionId",&groups,&ignored) ||
       !groups.data || groups.length<2 || groups.data[0]!='[')return 0;
    for(int p=1;p<groups.length-1;){
        while(p<groups.length-1 && strchr(" \t\r\n,",groups.data[p]))p++;
        if(p>=groups.length-1)break;
        struct BookmarkText group={0},count={0},example={0},kind={0},episode={0},asset={0},id={0},offer={0};
        int positive=0,is_episode=0;
        if(groups.data[p]!='{' || !(p=bookmark_container(&groups,p,&group)))return 0;
        if(!bookmark_field(&group,"count",&count,&ignored) || !count.data || count.length>6)continue;
        for(int n=0;n<count.length;n++){
            if(count.data[n]<'0' || count.data[n]>'9'){positive=0;break;}
            positive=positive*10+count.data[n]-'0';
        }
        if(!positive || !bookmark_field(&group,"example",&example,&ignored) || !example.data || example.data[0]!='{' ||
           !bookmark_field(&example,"transportType",&kind,&ignored) || !bookmark_text_is(&kind,"ipVod") ||
           !bookmark_field(&example,"isEpisode",&episode,&is_episode) || !is_episode || episode.data ||
           !bookmark_field(&example,"offerId",&offer,&ignored) || offer.length<9 ||
           memcmp(offer.data,"tivo:of.",8) ||
           !bookmark_field(&example,"assetForAssetId",&asset,&ignored) || !asset.data || asset.data[0]!='{' ||
           !bookmark_field(&asset,"assetId",&id,&ignored) || id.length!=offer.length ||
           memcmp(id.data,"tivo:as.",8) || memcmp(id.data+8,offer.data+8,(size_t)id.length-8))continue;
        /* The episode must retain the local catalog's owned media identity. */
        char number[11];
        if(offer.length-8>10)continue;
        memcpy(number,offer.data+8,(size_t)offer.length-8);number[offer.length-8]=0;
        uint32_t n=0;int valid=1;
        for(int i=0;number[i];i++){
            unsigned digit=(unsigned)(number[i]-'0');
            if(digit>9 || n>214748364u){valid=0;break;}n=n*10+digit;
        }
        if(valid && n>=0x20000000u && n<0x40000000u)return 1;
    }
    return 0;
}
static int add_series_watch_now(void *delegate,void **data,const struct BookmarkText *json)
{
    static __thread int active;
    if(active || !series_watch_available(json))return 0;
    void *builder=NULL,*callbacks=NULL,*tsm=NULL,*program=NULL,*unused=NULL;
    ((void (*)(void **,void *))bookmark_method(delegate,156))(&builder,delegate);
    ((void (*)(void **,void *))bookmark_method(delegate,152))(&callbacks,delegate);
    ((void (*)(void **,void *))FW_ADDRESS(0x31c8b58))(&tsm,delegate);
    if(!builder || !callbacks || !tsm)return 0;
    /* SeriesMenuDelegate is only 0x38 bytes. The Program builder writes past
     * that size, so construct its real original class instead of casting. */
    ((void (*)(void **,void **,void **,void **))FW_ADDRESS(0x30a3f14))(&program,&builder,&callbacks,&tsm);
    if(!program)return 0;
    active=1;
    ((void (*)(void **,void *,void **))bookmark_method(program,284))(&unused,program,data);
    active=0;
    return 1;
}
static int add_series_bookmark(void *delegate,void **data)
{
    if(!delegate || !data || !*data)return 0;
    void *collection=NULL,*trio=NULL;
    ((void (*)(void **,void *))bookmark_method(*data,200))(&collection,*data);
    if(!collection)return 0;
    ((void (*)(void **,void **))FW_ADDRESS(0x7c1350))(&trio,&collection);
    if(!trio)return 0;
    struct BookmarkText json={0};
    ((void (*)(struct BookmarkText *,void **,int))FW_ADDRESS(0x251d848))(&json,&trio,0);
    if(!bookmark_series_available(&json))return 0;
    add_series_watch_now(delegate,data,&json);
    void *fields=((void **)collection)[5],*value=NULL,*id=NULL;
    if(!fields)return 0;
    ((void (*)(void **,void *,int))bookmark_method(fields,156))(&value,fields,223);
    if(!value)return 0;
    ((void (*)(void **,void **))FW_ADDRESS(0x793d68))(&id,&value);
    if(!id)return 0;
    void *locator=NULL,*no_content=NULL,*builder=NULL,*callback=NULL,*argument=NULL;
    ((void (*)(void **,void **,void **))FW_ADDRESS(0x243b5c4))(&locator,&id,&no_content);
    if(!locator)return 0;
    ((void (*)(void **,void *))bookmark_method(delegate,156))(&builder,delegate);
    if(!builder)return 0;
    ((void (*)(void **,void *))FW_ADDRESS(0x31c780c))(&callback,delegate);
    if(!callback)return 0;
    ((void (*)(void **,void **))FW_ADDRESS(0x104a28c))(&argument,&locator);
    if(!argument)return 0;
    /* ADD_STREAMING_EPISODE is the native simple bookmark row label used
     * by movies. Resolve its original locale text, rather than adding text. */
    const struct BookmarkText *label=FW_ADDRESS(0x4d9b2d4);
    if(!label->data || label->length<=0)return 0;
    void *unused=NULL,*option=NULL;struct BookmarkText no_description={0};
    ((void (*)(void **,void *,const struct BookmarkText *,void **,void **,
               void **,const struct BookmarkText *,void **))bookmark_method(builder,152))(
        &unused,builder,label,&callback,&argument,&option,&no_description,&option);
    return 1;
}
static void series_onepass_with_bookmark(void *out,void *delegate,void **data)
{
    add_series_bookmark(delegate,data);
    original_series_onepass(out,delegate,data);
}

/* A non-folder MyShowsItem still selects RecordingScreenController in the
 * original ActionsModel, regardless of its collection/locator ID kind. For
 * an explicitly saved/local series, pass the same Collection identity to
 * that original actions factory. Its SeriesActionsService then loads the
 * real collection and opens the original season/episode guide. Native
 * recording folders and every recording/content identity stay untouched. */
static int bookmark_navigation_collection(const struct BookmarkText *json,unsigned *number)
{
    struct BookmarkText kind={0},id={0},selected={0},folder={0},content={0};int boolean=0;
    if(!json || !json->data || json->length<2 || json->length>1048576 ||
       !bookmark_field(json,"type",&kind,&boolean) || !bookmark_text_is(&kind,"myShowsItem") ||
       !bookmark_field(json,"collectionType",&kind,&boolean) || !bookmark_text_is(&kind,"series") ||
       !bookmark_field(json,"isFolder",&folder,&boolean) || boolean || folder.data ||
       bookmark_field(json,"contentId",&content,&boolean) ||
       !bookmark_field(json,"collectionId",&id,&boolean) || !bookmark_local_collection_id(&id) ||
       !bookmark_field(json,"myShowsItemId",&selected,&boolean) || selected.length!=id.length ||
       !selected.data || memcmp(selected.data,id.data,(size_t)id.length))return 0;
    unsigned n=0;for(int p=8;p<id.length;p++)n=n*10+(unsigned)(id.data[p]-'0');
    *number=n;return 1;
}

#ifndef OPENTE3_SERIES_BOOKMARK_TEST
static void *(*original_series_myshows_actions)(void **,void *,void **);
static void *series_myshows_actions(void **out,void *controller,void **selected)
{
    void *object=NULL,*collection=NULL,*bindable=NULL,*no_dynamic=NULL;
    struct BookmarkText json={0},text={0},empty={0};unsigned number=0;
    if(selected && *selected){
        ((void(*)(void**,void*))bookmark_method(*selected,192))(&object,*selected);
        if(object)((void(*)(struct BookmarkText*,void**,int))FW_ADDRESS(0x251d848))(&json,&object,0);
        if(bookmark_navigation_collection(&json,&number)){
            char source[192];
            snprintf(source,sizeof source,"{\"type\":\"collection\",\"collectionId\":\"tivo:cl.%u\",\"collectionType\":\"series\",\"levelOfDetail\":\"low\"}",number);
            ((void(*)(struct BookmarkText*,const char*))FW_ADDRESS(0x3386e30))(&text,source);
            ((void(*)(void**,struct BookmarkText*,int))FW_ADDRESS(0x251ea50))(&collection,&text,0);
            if(collection)((void(*)(void**,void**,struct BookmarkText*,void**))FW_ADDRESS(0x249ec10))(&bindable,&collection,&empty,&no_dynamic);
            if(bindable){
                static unsigned seen;if(seen++<8)fprintf(stderr,"OPENTE3_SERIES_MYSHOWS original_collection_actions=1\n");
                return original_series_myshows_actions(out,controller,&bindable);
            }
        }
    }
    return original_series_myshows_actions(out,controller,selected);
}
__attribute__((constructor)) static void install_series_myshows_actions(void)
{
    /* C++ copies inherited slots into each concrete controller's vtable.
     * The three-column UK screen does not dispatch through the base table. */
    static const uintptr_t slots[]={0x484e08cu,0x4859844u,0x485e224u,0x485e784u};
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore7myshows30MyShowsRfiScreenController_objC2Ev")!=0x1a3aabcu ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core4trio22BindableTrioObject_obj5__newEN2hx9ObjectPtrINS2_15ITrioObject_objEEE6String7Dynamic")!=0x249ec10u ||
       *(uint32_t*)0x1a3af04u!=0x27bdffd0u || *(uint32_t*)0x249ec10u!=0x3c1c026bu)return;
    for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++)
        if(*(uintptr_t*)slots[i]!=0x1a3af04u || *(uintptr_t*)(slots[i]-4)!=0x1a3aa64u)return;
    uintptr_t size=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!size)return;
    for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++)
        if(mprotect((void*)(slots[i]&~(size-1)),size,PROT_READ|PROT_WRITE))return;
    original_series_myshows_actions=(void*)0x1a3af04u;
    for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++)*(uintptr_t*)slots[i]=(uintptr_t)series_myshows_actions;
    fprintf(stderr,"OPENTE3_SERIES_MYSHOWS installed=1\n");
}
__attribute__((constructor)) static void install_bookmark_confirmation_telemetry(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore6record38SchedulingConfirmOverlayController_obj5__newEN2hx9ObjectPtrINS0_4iris9framework14TaskCookie_objEEENS5_INS2_34ISchedulingConfirmOverlayModel_objEEENS5_INS2_33ISchedulingConfirmOverlayView_objEEENS5_INS0_6applib6shared20ITaskSharedModel_objEEE")!=0x104f0b0u ||
       !bookmark_telemetry_guard((const uint32_t*)0x1057a94u,*(uint32_t*)0x477ed60u,
          *(uint32_t*)0x477ed50u,*(uint32_t*)0x1057c2cu,*(uint32_t*)0x1057c5cu))return;
    uintptr_t size=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!size || mprotect((void*)(0x477ed60u&~(size-1)),size,PROT_READ|PROT_WRITE))return;
    original_bookmark_telemetry=(void*)0x1057a94u;
    *(uintptr_t*)0x477ed60u=(uintptr_t)bookmark_confirmation_telemetry;
    fprintf(stderr,"OPENTE3_SERIES_BOOKMARK telemetry_guard=1\n");
}
__attribute__((constructor)) static void install_series_bookmark(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib7actions22SeriesMenuDelegate_obj5__newEN2hx9ObjectPtrINS2_16IMenuBuilder_objEEENS5_INS2_21IActionsCallbacks_objEEENS5_INS1_6shared20ITaskSharedModel_objEEE")!=0x3036b68 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib7actions31BaseFindActionsMenuDelegate_obj16menuAddToMyShowsEN2hx9ObjectPtrINS0_4core4trio18ContentLocator_objEEE")!=0x31c9404 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib7actions23ProgramMenuDelegate_obj5__newEN2hx9ObjectPtrINS2_16IMenuBuilder_objEEENS5_INS2_21IActionsCallbacks_objEEENS5_INS1_6shared20ITaskSharedModel_objEEE")!=0x30a3f14 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib7actions23ProgramMenuDelegate_obj15addWatchNowMenuEN2hx9ObjectPtrINS2_20IProgramMenuData_objEEE")!=0x30a41dc ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib7actions31BaseFindActionsMenuDelegate_obj7get_tsmEv")!=0x31c8b58 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core4trio18ContentLocator_obj6createEN2hx9ObjectPtrINS2_6Id_objEEES7_")!=0x243b5c4 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core4trio14TrioObject_obj9serializeEN2hx9ObjectPtrINS2_15ITrioObject_objEEEi")!=0x251d848 ||
       *(uintptr_t *)0x4a4c15c!=0x31ca93c ||
       *(uintptr_t *)0x4a4c338!=0x3038d34 ||
       *(uintptr_t *)0x4a4c33c!=0x3038cec)return;
    uintptr_t size=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!size || mprotect((void *)(0x4a4c15c&~(size-1)),size,PROT_READ|PROT_WRITE))return;
    original_series_onepass=(void *)0x31ca93c;
    *(uintptr_t *)0x4a4c15c=(uintptr_t)series_onepass_with_bookmark;
    fprintf(stderr,"OPENTE3_SERIES_BOOKMARK installed=1 native_menu=1\n");
}
#endif
