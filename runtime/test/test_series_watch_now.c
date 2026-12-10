/* Exercise the actual adapter with fake original firmware collaborators. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static void *fixture_address(uintptr_t);
static uintptr_t fixture_method(void *,unsigned);
#define OPENTE3_SERIES_BOOKMARK_TEST
#define FW_ADDRESS(address) fixture_address((uintptr_t)(address))
#define SERIES_BOOKMARK_METHOD fixture_method
#include "../native/series_bookmark.c"

static int delegate_object,program_object,data_object,builder_object,callbacks_object,tsm_object;
static int fields_object,value_object,id_object,locator_object,callback_object,argument_object;
static void *collection[6],*action_data=&data_object;
static struct BookmarkText serialized,label={8,"Bookmark"};
static char events[32];static unsigned event_count,constructs,reentries;

static void event(char c){assert(event_count+1<sizeof events);events[event_count++]=c;events[event_count]=0;}
static void get_collection(void **out,void *data){assert(data==&data_object);*out=collection;}
static void get_builder(void **out,void *delegate){assert(delegate==&delegate_object);*out=&builder_object;}
static void get_callbacks(void **out,void *delegate){assert(delegate==&delegate_object);*out=&callbacks_object;}
static void get_tsm(void **out,void *delegate){assert(delegate==&delegate_object);*out=&tsm_object;}
static void get_trio(void **out,void **value){assert(*value==collection);*out=collection;}
static void serialize(struct BookmarkText *out,void **value,int flags){assert(*value==collection && !flags);*out=serialized;}
static void get_value(void **out,void *fields,int key){assert(fields==&fields_object && key==223);*out=&value_object;}
static void get_id(void **out,void **value){assert(*value==&value_object);*out=&id_object;}
static void make_locator(void **out,void **id,void **content){assert(*id==&id_object && !*content);*out=&locator_object;}
static void get_callback(void **out,void *delegate){assert(delegate==&delegate_object);*out=&callback_object;}
static void make_argument(void **out,void **locator){assert(*locator==&locator_object);*out=&argument_object;}
static void bookmark_row(void **out,void *builder,const struct BookmarkText *text,void **callback,
                         void **argument,void **option,const struct BookmarkText *description,void **icon)
{
    assert(builder==&builder_object && bookmark_text_is(text,"Bookmark"));
    assert(*callback==&callback_object && *argument==&argument_object && !*option && !description->length && !*icon);
    event('B');*out=NULL;
}
static void make_program(void **out,void **builder,void **callbacks,void **tsm)
{
    assert(*builder==&builder_object && *callbacks==&callbacks_object && *tsm==&tsm_object);
    constructs++;*out=&program_object;
}
static void live_watch_slot(void **out,void *program,void **data)
{
    assert(program==&program_object && program!=&delegate_object && data==&action_data);
    event('W');
    /* Re-entering while the live original/wrapped builder runs adds no row. */
    reentries+=(unsigned)!add_series_watch_now(&delegate_object,data,&serialized);
    *out=NULL;
}
static void onepass(void *out,void *delegate,void **data)
{(void)out;assert(delegate==&delegate_object && data==&action_data);event('O');}
static uintptr_t fixture_method(void *object,unsigned offset)
{
    if(object==&data_object && offset==200)return (uintptr_t)get_collection;
    if(object==&delegate_object && offset==156)return (uintptr_t)get_builder;
    if(object==&delegate_object && offset==152)return (uintptr_t)get_callbacks;
    if(object==&fields_object && offset==156)return (uintptr_t)get_value;
    if(object==&builder_object && offset==152)return (uintptr_t)bookmark_row;
    if(object==&program_object && offset==284)return (uintptr_t)live_watch_slot;
    assert(!"unexpected virtual method");return 0;
}
static void *fixture_address(uintptr_t address)
{
    switch(address){
    case 0x7c1350:return (void *)get_trio;
    case 0x251d848:return (void *)serialize;
    case 0x793d68:return (void *)get_id;
    case 0x243b5c4:return (void *)make_locator;
    case 0x31c780c:return (void *)get_callback;
    case 0x104a28c:return (void *)make_argument;
    case 0x4d9b2d4:return &label;
    case 0x31c8b58:return (void *)get_tsm;
    case 0x30a3f14:return (void *)make_program;
    }
    assert(!"unexpected firmware address");return NULL;
}

#define PREFIX "{\"collectionType\":\"series\",\"collectionId\":\"tivo:cl.536870913\",\"hasBroadbandOffers\":true,"
#define EXAMPLE "\"transportType\":\"ipVod\",\"isEpisode\":true,\"offerId\":\"tivo:of.536870914\",\"assetForAssetId\":{\"assetId\":\"tivo:as.536870914\"}"
#define GROUPS "\"broadbandOfferGroupForCollectionId\":[{\"count\":1,\"example\":{" EXAMPLE "}}]}"
static void run(const char *json,const char *expected)
{
    serialized=(struct BookmarkText){(int)strlen(json),json};event_count=constructs=reentries=0;events[0]=0;
    series_onepass_with_bookmark(NULL,&delegate_object,&action_data);
    assert(!strcmp(events,expected));
    assert(constructs==(unsigned)(strchr(expected,'W')!=NULL));
    assert(reentries==constructs);
}
int main(void)
{
    collection[5]=&fields_object;original_series_onepass=onepass;
    run(PREFIX GROUPS,"WBO");
    run(PREFIX GROUPS,"WBO"); /* A fresh rebuild has exactly one Watch now. */
    run(PREFIX "\"broadbandOfferGroupForCollectionId\":[]}","BO");
    run(PREFIX "\"broadbandOfferGroupForCollectionId\":[{\"count\":0,\"example\":{" EXAMPLE "}}]}","BO");
    run(PREFIX "\"broadbandOfferGroupForCollectionId\":[{\"count\":1,\"example\":{\"transportType\":\"dod\",\"isEpisode\":true}}]}","BO");
    run(PREFIX "\"broadbandOfferGroupForCollectionId\":[{\"count\":1,\"example\":{\"transportType\":\"ipVod\",\"isEpisode\":false,\"offerId\":\"tivo:of.536870914\",\"assetForAssetId\":{\"assetId\":\"tivo:as.536870914\"}}}]}","BO");
    run(PREFIX "\"broadbandOfferGroupForCollectionId\":[{\"count\":1,\"example\":{\"transportType\":\"ipVod\",\"isEpisode\":true,\"offerId\":\"tivo:of.536870914\",\"assetForAssetId\":{\"assetId\":\"tivo:as.536870915\"}}}]}","BO");
    run("{\"collectionType\":\"series\",\"collectionId\":\"tivo:cl.4\",\"hasBroadbandOffers\":true," GROUPS,"O");
    run("{\"collectionType\":\"movie\",\"collectionId\":\"tivo:cl.536870913\",\"hasBroadbandOffers\":true," GROUPS,"O");
    run("{\"collectionType\":\"series\",\"collectionId\":\"tivo:cl.536870913\",\"hasBroadbandOffers\":false," GROUPS,"O");
    run(PREFIX "\"collectionId\":\"tivo:cl.536870913\"," GROUPS,"O");
    run(PREFIX "\"notes\":{\"broadbandOfferGroupForCollectionId\":[{\"count\":1,\"example\":{" EXAMPLE "}}]}}","BO");
    puts("series Watch now: 12 fixture cases passed");return 0;
}
