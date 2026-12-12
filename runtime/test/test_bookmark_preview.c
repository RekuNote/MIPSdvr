/* Pure image-factory ABI fixture. No mounts, devices or guest execution. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static char *fixture_directory;
static void *fixture_address(uintptr_t);
static uintptr_t fixture_method(void *,unsigned);
static void *fixture_collection(void *);
static int fixture_bind(void *,void *);
static int fixture_complete(void *);
#define OPENTE3_BOOKMARK_PREVIEW_TEST
#define BOOKMARK_PREVIEW_DIRECTORY fixture_directory
#define FW_ADDRESS(address) fixture_address((uintptr_t)(address))
#define BOOKMARK_PREVIEW_METHOD fixture_method
#define BOOKMARK_PREVIEW_COLLECTION fixture_collection
#define BOOKMARK_PREVIEW_BIND fixture_bind
#define BOOKMARK_PREVIEW_COMPLETE fixture_complete
#include "../native/bookmark_preview.c"
static void *model[64],*msi[6],*collection[6],*recording[6],*rfi[6];
static int msi_fields,collection_fields,recording_fields,rfi_fields,id,parsed_id,content,image,trio,folder;
static unsigned images[4]={0,3,3,0};
static int factory_calls,original_calls,title_calls,parsed_calls,has_images=1,has_content,bad_collection;
static int msi_images,recording_images,rfi_images,image_complete;
static int native_folder=1;
static struct BookmarkPreviewText identity,receipt_identity;
static void get_field(void **out,void *self,unsigned key)
{
    assert(self==&msi_fields || self==&collection_fields || self==&recording_fields || self==&rfi_fields);*out=NULL;
    if(key==484 || key==223)*out=self==&collection_fields?&parsed_id:&id;
    else if(key==1422)*out=native_folder?&folder:NULL;
    else if(key==43)*out=has_content?&content:NULL;
    else {assert(key==12);*out=(self==&msi_fields?msi_images:self==&recording_fields?recording_images:self==&rfi_fields?rfi_images:has_images)?images:NULL;}
}
static void scalar_text(struct BookmarkPreviewText *out,void **value)
{assert(*value==&id || *value==&parsed_id);*out=*value==&parsed_id && receipt_identity.data?receipt_identity:identity;}
static int scalar_bool(void **value){assert(*value==&folder);return native_folder;}
static void make_string(struct BookmarkPreviewText *out,const char *text)
{static char managed[32769];out->length=(int)strlen(text);assert(out->length<32769);memcpy(managed,text,(size_t)out->length+1);out->data=managed;}
static void parse(void **out,struct BookmarkPreviewText *text,int flags)
{assert(flags==0 && text->length>2 && text->data[0]=='{');parsed_calls++;*out=&trio;}
static void *fixture_collection(void *object){assert(object==&trio);return bad_collection?NULL:collection;}
static int width(void *self){assert(self==model);return 200;}
static int height(void *self){assert(self==model);return 150;}
static void array(void **out,void **value){assert(*value==images);*out=images;}
static void converter(void **out,void **value){assert(*value==images);*out=images;}
static int fixture_bind(void *value,void *pictures){assert(value==&image && pictures==images);factory_calls++;return 1;}
static int fixture_complete(void *value){assert(value==&image);return image_complete;}
static void *original(void **out,void *self){assert(self==model);original_calls++;model[23]=&image;*out=&image;return out;}
static void *original_title(void **out,void *self){assert(self==model);title_calls++;model[23]=&image;*out=&image;return out;}
static uintptr_t fixture_method(void *self,unsigned offset)
{
    if((self==&msi_fields || self==&collection_fields || self==&recording_fields || self==&rfi_fields) && offset==156)return (uintptr_t)get_field;
    if(self==model && offset==372)return (uintptr_t)width;
    if(self==model && offset==376)return (uintptr_t)height;
    assert(!"unexpected native dispatch");return 0;
}
static void *fixture_address(uintptr_t address)
{
    switch(address){case 0x3385c54:return (void*)scalar_text;case 0x3386e30:return (void*)make_string;
        case 0x251ea50:return (void*)parse;case 0x6a5d90:return (void*)array;case 0x20f2014:return (void*)converter;
        case 0x6a48d4:return (void*)scalar_bool;}
    assert(!"unexpected firmware address");return NULL;
}
static void run(int expected)
{
    int before=factory_calls,forwarded=original_calls,forwarded_title=title_calls;void *out=NULL;
    assert(bookmark_preview_image(&out,model)==&out);
    assert(factory_calls==before+expected && original_calls==forwarded+1);
    assert(out==&image);
    assert(bookmark_preview_image_and_title(&out,model)==&out);
    assert(factory_calls==before+2*expected && original_calls==forwarded+1 && title_calls==forwarded_title+1);
    assert(out==&image);
}
static void native_receipt(unsigned n,unsigned header_n,long long expires,int account_mismatch)
{
    char path[1024],account[65],current[65];memset(account,'a',64);account[64]=0;
    memset(current,account_mismatch?'b':'a',64);current[64]=0;
    snprintf(path,sizeof path,"%s/%u.native-account",fixture_directory,n);
    FILE *file=fopen(path,"wb");assert(file);fprintf(file,"1 %u %s\n",n,current);fclose(file);
    snprintf(path,sizeof path,"%s/%u.native-art",fixture_directory,n);
    file=fopen(path,"wb");assert(file);fprintf(file,"1 %u %u %lld %s\n{\"type\":\"collection\"}",header_n,header_n,expires,account);fclose(file);
}
int main(int argc,char **argv)
{
    assert(argc==2);fixture_directory=argv[1];bookmark_preview_original=original;bookmark_preview_title_original=original_title;
    model[39]=msi;msi[5]=&msi_fields;collection[5]=&collection_fields;
    recording[5]=&recording_fields;rfi[5]=&rfi_fields;
    identity=(struct BookmarkPreviewText){17,"tivo:cl.536870913"};identity.length=(int)strlen(identity.data);
    run(0);assert(!parsed_calls); /* No explicit bookmark receipt. */
    char path[1024];snprintf(path,sizeof path,"%s/536870913.bookmark.json",fixture_directory);
    FILE *file=fopen(path,"wb");assert(file);fputs("{\"type\":\"collection\"}",file);fclose(file);
    run(1);assert(model[23]==&image && model[39]==msi && !model[14] && !model[12]);
    has_content=1;run(0);has_content=0;has_images=0;run(0);has_images=1;
    bad_collection=1;run(0);bad_collection=0;
    identity=(struct BookmarkPreviewText){18,"tivo:cl.1073741824"};run(0); /* Owned DVR range. */
    /* Native folders and native recordings reuse only their own ready art.
     * Their IDs, relation pointers and the original cached image stay put. */
    identity=(struct BookmarkPreviewText){15,"tivo:cl.7279160"};identity.length=(int)strlen(identity.data);
    msi_images=1;run(1);assert(model[39]==msi && !model[14] && !model[12]);
    images[1]=0;run(0);images[1]=65;run(0);images[1]=3;
    model[14]=recording;recording_images=1;msi_images=0;run(1);
    assert(model[14]==recording && model[39]==msi && model[23]==&image);
    image_complete=1;run(0);image_complete=0; /* Keep an existing real recording poster. */
    model[14]=NULL;model[12]=rfi;rfi_images=1;run(1);
    assert(model[12]==rfi && model[39]==msi);model[12]=NULL;rfi_images=0;recording_images=0;
    run(0); /* No native art: retain the original fallback, never borrow another collection. */
    /* Real MyShowsItem schema: no image key12, no fabricated RFI/Recording.
     * Only its own exact native collection receipt can fill the original image. */
    native_receipt(7279160,7279160,(long long)time(NULL)+3600,0);run(1);
    assert(model[39]==msi && !model[14] && !model[12] && model[23]==&image);
    native_receipt(7279160,7279160,(long long)time(NULL)+3600,1);run(0);
    native_receipt(7279160,7279160,(long long)time(NULL)-1,0);run(0);
    native_receipt(7279160,7279160,(long long)time(NULL)+10000,0);run(0);
    native_receipt(7279160,7339409,(long long)time(NULL)+3600,0);run(0);
    native_receipt(7279160,7279160,(long long)time(NULL)+3600,0);
    receipt_identity=(struct BookmarkPreviewText){15,"tivo:cl.7339409"};run(0);receipt_identity.data=NULL;
    native_folder=0;run(0);native_folder=1;
    identity=(struct BookmarkPreviewText){15,"tivo:cl.7339409"};identity.length=(int)strlen(identity.data);
    native_receipt(7339409,7339409,(long long)time(NULL)+3600,0);run(1);
    assert(model[39]==msi && !model[14] && !model[12]);
    unsigned number=0;identity=(struct BookmarkPreviewText){17,"tivo:cl.536870913"};assert(bp_number(&identity,&number));
    identity=(struct BookmarkPreviewText){18,"tivo:cl.42949672960"};assert(!bp_number(&identity,&number));
    uint32_t f[]={0x3c1c02a9,0x279cef18,0x0399e021,0x27bdff58};
    uint32_t p[]={0x3c1c0263,0x279c2ba0,0x0399e021,0x27bdffc8};
    uint32_t g[]={0x3c1c01d8,0x279c9ea0,0x0399e021,0x27bdffb8};
    assert(bp_guard(f,p,g));f[1]^=1;assert(!bp_guard(f,p,g));
    puts("native and saved collection art, both original getters and DVR forwarding passed");return 0;
}
