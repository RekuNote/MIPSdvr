/* Original confirmation telemetry ABI, with no firmware/device calls. */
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

static uintptr_t controller=0x477eb78u,other=0x1234u;
static int model,fields,content_scalar,content_id,collection_scalar,collection_id;
static void *locator[6];
static int has_model=1,has_locator=1,has_content,has_collection=1,bad_content;
static unsigned originals,reads;
static struct BookmarkText external,collection_text;
static void get_model(void **out,void *self){assert(self==&controller);*out=has_model?&model:NULL;}
static void get_external(struct BookmarkText *out,void *self){assert(self==&model);*out=external;}
static void get_locator(void **out,void *self){assert(self==&model);*out=has_locator?locator:NULL;}
static void get_field(void **out,void *self,int key){
    assert(self==&fields);reads++;
    if(key==43)*out=has_content?&content_scalar:NULL;
    else{assert(key==223);*out=has_collection?&collection_scalar:NULL;}
}
static void cast_id(void **out,void **scalar){
    *out=!*scalar?NULL:*scalar==&collection_scalar?&collection_id:bad_content?NULL:&content_id;
}
static void id_string(struct BookmarkText *out,void *self){assert(self==&collection_id);*out=collection_text;}
static void *original(void **out,void *self){assert(self==&controller || self==&other);originals++;return out;}
static uintptr_t fixture_method(void *self,unsigned offset){
    if(self==&controller && offset==472)return (uintptr_t)get_model;
    if(self==&model && offset==204)return (uintptr_t)get_external;
    if(self==&model && offset==220)return (uintptr_t)get_locator;
    if(self==&fields && offset==156)return (uintptr_t)get_field;
    if(self==&collection_id && offset==48)return (uintptr_t)id_string;
    assert(!"unexpected original dispatch");return 0;
}
static void *fixture_address(uintptr_t address){assert(address==0x793d68u);return (void*)cast_id;}
static void text(const char *value){collection_text=(struct BookmarkText){(int)strlen(value),value};}
static void run(int forwarded){
    unsigned before=originals;void *sentinel=&model;
    assert(bookmark_confirmation_telemetry(&sentinel,&controller)==&sentinel);
    assert(sentinel==&model); /* Original optional telemetry does not set output. */
    assert(originals==before+(unsigned)forwarded);
}
int main(void){
    locator[5]=&fields;original_bookmark_telemetry=original;
    text("tivo:cl.536870913");run(0); /* Exact collection-only series reproducer. */
    run(0); /* Repeated confirmation remains safe without changing the locator. */
    assert(locator[5]==&fields && !has_content);
    has_content=1;run(1); /* Ordinary content retains original telemetry. */
    bad_content=1;run(0);bad_content=0;has_content=0;
    external=(struct BookmarkText){8,"provider"};reads=0;run(1);assert(!reads);external=(struct BookmarkText){0};
    const char *ids[]={"tivo:cl.12","tivo:cl.1073741824","tivo:cl.4294967297","tivo:cl.536870913x",
        "tivo:ct.536870913","tivo:cl.","tivo:cl.-536870913"};
    for(unsigned i=0;i<sizeof ids/sizeof *ids;i++){text(ids[i]);run(1);}
    text("tivo:cl.536870913");has_collection=0;run(1);has_collection=1;
    has_locator=0;run(1);has_locator=1;
    has_model=0;run(1);has_model=1;
    locator[5]=NULL;run(1);locator[5]=&fields;
    unsigned before=originals;void *out=NULL;bookmark_confirmation_telemetry(&out,&other);assert(originals==before+1);
    uint32_t code[]={0x3c1c03c2u,0x279c09b4u,0x0399e021u,0x27bdfe80u};
    assert(bookmark_telemetry_guard(code,0x1057a94u,0x10540b8u,0x2406002bu,0x8ca20000u));
    for(unsigned i=0;i<4;i++){code[i]^=1;assert(!bookmark_telemetry_guard(code,0x1057a94u,0x10540b8u,0x2406002bu,0x8ca20000u));code[i]^=1;}
    assert(!bookmark_telemetry_guard(code,0,0x10540b8u,0x2406002bu,0x8ca20000u));
    assert(!bookmark_telemetry_guard(code,0x1057a94u,0,0x2406002bu,0x8ca20000u));
    assert(!bookmark_telemetry_guard(code,0x1057a94u,0x10540b8u,0,0x8ca20000u));
    assert(!bookmark_telemetry_guard(code,0x1057a94u,0x10540b8u,0x2406002bu,0));
    puts("collection-only confirmation safe; original content telemetry preserved");return 0;
}
