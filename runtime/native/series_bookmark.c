/* Expose the original bookmark action for explicitly selected library series.
 * In tcdui b-tcdclient-20-7-4-mr, SeriesMenuModel::update (0x303538c)
 * omits its existing addBookmarkingMenu slot. That helper (0x31cb784) also
 * requires episode content that SeriesActionsService deliberately omits.
 * Before this class's inherited OnePass builder, use the original MenuBuilder,
 * ContentLocator and menuAddToMyShows callback. Collection identity stays a
 * series; only an owned collection with known available episodes gets a row.
 * No executable instructions, layout, rendering or navigation are replaced. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

struct BookmarkText {int length;const char *data;};
#ifndef FW_ADDRESS
#define FW_ADDRESS(address) ((void *)(uintptr_t)(address))
#endif
static void (*original_series_onepass)(void *,void *,void **);
static uintptr_t bookmark_method(void *object,unsigned offset)
{uintptr_t result;memcpy(&result,(char *)*(void **)object+offset,sizeof result);return result;}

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
        }else if(p+4<json->length && !memcmp(json->data+p,"true",4) &&
                 strchr(" \t\r\n,}",json->data[p+4]))*boolean=1;
    }
    return found==1;
}
static int bookmark_text_is(const struct BookmarkText *text,const char *value)
{return text->data && text->length==(int)strlen(value) && !memcmp(text->data,value,(size_t)text->length);}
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

#ifndef OPENTE3_SERIES_BOOKMARK_TEST
__attribute__((constructor)) static void install_series_bookmark(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib7actions22SeriesMenuDelegate_obj5__newEN2hx9ObjectPtrINS2_16IMenuBuilder_objEEENS5_INS2_21IActionsCallbacks_objEEENS5_INS1_6shared20ITaskSharedModel_objEEE")!=0x3036b68 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib7actions31BaseFindActionsMenuDelegate_obj16menuAddToMyShowsEN2hx9ObjectPtrINS0_4core4trio18ContentLocator_objEEE")!=0x31c9404 ||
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
