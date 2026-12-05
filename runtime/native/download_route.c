/* Owned local-download offers use the Premiere's original broadband download
 * confirmation/task, instead of launching an external provider application. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
struct Text {int length;const char *data;};
#ifndef FW_ADDRESS
#define FW_ADDRESS(address) ((void *)(uintptr_t)(address))
#endif
#define FW_VALUE(address) (*(void **)FW_ADDRESS(address))
static void (*original_download)(void *,void *,void **);
static void (*original_watch)(void *,void *,void **);
static void (*original_app_start)(void *,void *);
static void (*original_version_rows)(void **,void *,void **);
static uintptr_t method(void *object,unsigned offset)
{uintptr_t value;memcpy(&value,(char *)*(void **)object+offset,sizeof value);return value;}
static int json_text(struct Text *out,const struct Text *json,const char *key)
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
        if(depth!=1 || escaped || i-start!=(int)strlen(key) || memcmp(json->data+start,key,i-start))continue;
        int p=i+1;
        while(p<json->length && (json->data[p]==' ' || json->data[p]=='\n' || json->data[p]=='\r' || json->data[p]=='\t'))p++;
        if(p>=json->length || json->data[p++]!=':')continue;
        while(p<json->length && (json->data[p]==' ' || json->data[p]=='\n' || json->data[p]=='\r' || json->data[p]=='\t'))p++;
        if(p>=json->length || json->data[p++]!='"')return 0;
        start=p;
        while(p<json->length && json->data[p]!='"' && json->data[p]!='\\')p++;
        if(p>=json->length || json->data[p]!='"')return 0;
        out->data=json->data+start;out->length=p-start;return 1;
    }
    return 0;
}
static int matches(struct Text *text,const char *literal)
{return text->data && text->length==(int)strlen(literal) && !memcmp(text->data,literal,text->length);}
static int serialize_offer(struct Text *json,void *offer)
{
    void *trio=NULL,*object=offer;
    json->data=NULL;json->length=0;
    ((void (*)(void **,void **))FW_ADDRESS(0x7c1350))(&trio,&object);
    if(!trio)return 0;
    ((void (*)(struct Text *,void **,int))FW_ADDRESS(0x251d848))(json,&trio,0);
    return json->data && json->length>=2 && json->length<=1048576;
}
static int offer_number(const struct Text *id,unsigned *value)
{
    if(!id->data || id->length<10 || id->length>20 || memcmp(id->data,"tivo:of.",8))return 0;
    *value=0;
    for(int i=8;i<id->length;i++){
        unsigned digit=(unsigned)(id->data[i]-'0');
        if(digit>9 || *value>214748364u)return 0;
        *value=*value*10+digit;
    }
    return 1;
}
static int owned_download(void *offer)
{
    struct Text source,transport,id,json={0};
    /* Trio's schema fields aren't Haxe reflection properties. Use the
     * firmware's own serializer, retaining its field names and enum values. */
    if(!serialize_offer(&json,offer))return 0;
    json_text(&source,&json,"sourceName");json_text(&transport,&json,"transportType");
    json_text(&id,&json,"offerId");
    if(!matches(&source,"Download to My Shows") || !matches(&transport,"dod"))return 0;
    unsigned value;
    return offer_number(&id,&value) && value>=0x70000000u && value<=0x7fffffffu;
}
static int version_label(void *offer,char *out,size_t capacity)
{
    struct Text source,transport,id,label,json={0};unsigned number;
    if(!serialize_offer(&json,offer))return 0;
    json_text(&source,&json,"sourceName");json_text(&transport,&json,"transportType");
    json_text(&id,&json,"offerId");json_text(&label,&json,"subtitle");
    if(!offer_number(&id,&number))return 0;
    int owned=matches(&transport,"ipVod") && number>=0x20000000u && number<0x40000000u;
    owned|=matches(&source,"Download to My Shows") && matches(&transport,"dod") &&
           number>=0x70000000u && number<=0x7fffffffu;
    if(!owned || !label.data || label.length<=9 || label.length>150 ||
       memcmp(label.data,"Version: ",9) || capacity<=(size_t)label.length-9)return 0;
    for(int i=9;i<label.length;i++)if((unsigned char)label.data[i]<32 || (unsigned char)label.data[i]>126)return 0;
    memcpy(out,label.data+9,label.length-9);out[label.length-9]=0;return 1;
}
static int array_length(void *array)
{int count;memcpy(&count,(char *)array+sizeof(void *),sizeof count);return count;}
static void array_get(void **out,void *array,int at)
{((void (*)(void **,void *,int))FW_ADDRESS(0x6a49fc))(out,array,at);}
static void array_new(void **out)
{((void (*)(void **,int,int))FW_ADDRESS(0x6a5bb0))(out,0,0);}
static void array_push(void *array,void **value)
{((void (*)(void *,void **))FW_ADDRESS(0x6a5138))(array,value);}
static void version_rows(void **out,void *controller,void **offers)
{
    int count=offers && *offers?array_length(*offers):0;
    char label[160];
    if(count<1 || count>200){original_version_rows(out,controller,offers);return;}
    /* The firmware normally combines a provider's HD/SD prices into one row.
     * Explicit library versions each retain their own offer and native row. */
    for(int i=0;i<count;i++){
        void *offer=NULL;array_get(&offer,*offers,i);
        if(!offer || !version_label(offer,label,sizeof label)){
            original_version_rows(out,controller,offers);return;
        }
    }
    void *volatile combined=NULL;array_new((void **)&combined);
    for(int i=0;i<count;i++){
        void *volatile offer=NULL,*volatile single=NULL,*volatile rows=NULL;
        array_get((void **)&offer,*offers,i);
        array_new((void **)&single);array_push((void *)single,(void **)&offer);
        original_version_rows((void **)&rows,controller,(void **)&single);
        if(!rows)continue;
        int row_count=array_length((void *)rows);
        if(row_count<0 || row_count>200){original_version_rows(out,controller,offers);return;}
        for(int j=0;j<row_count;j++){
            void *row=NULL;array_get(&row,(void *)rows,j);
            if(row && *(void **)row==FW_ADDRESS(0x4902828) &&
               version_label((void *)offer,label,sizeof label)){
                struct Text old={0},suffix={0},joined={0};char tail[164];
                memcpy(&old,(char *)row+sizeof(void *),sizeof old);
                if(old.data && old.length>0 && old.length<=500){
                    snprintf(tail,sizeof tail," - %s",label);
                    ((void (*)(struct Text *,const char *))FW_ADDRESS(0x3386e30))(&suffix,tail);
                    ((void (*)(struct Text *,const struct Text *,const struct Text *))FW_ADDRESS(0x3386918))(&joined,&old,&suffix);
                    memcpy((char *)row+sizeof(void *),&joined,sizeof joined);
                }
            }
            array_push((void *)combined,&row);
        }
    }
    *out=(void *)combined;
}
static int route_owned(void *out,void *controller,void **offer)
{
    if(offer && *offer && owned_download(*offer)){
        void *volatile factory=NULL,*volatile task=NULL,*volatile download=NULL;
        void *kind=FW_VALUE(0x4d188c0),*trio=NULL,*unused=NULL;
        if(!kind)return 0;
        ((void (*)(void **,void *))FW_ADDRESS(0x2b25594))((void **)&factory,controller);
        if(!factory)return 0;
        ((void (*)(void **,void *,void **))method((void *)factory,156))((void **)&task,(void *)factory,&kind);
        if(!task)return 0;
        ((void (*)(void **,void **))FW_ADDRESS(0xa33a40))((void **)&download,(void **)&task);
        if(download){
            void *command=FW_VALUE(0x4d15fb4);
            ((void (*)(void **,void **))FW_ADDRESS(0x7c1350))(&trio,offer);
            ((void (*)(void **,void *,void **,void **))method((void *)download,196))(
                &unused,(void *)download,&command,&trio);
            /* Starting the native child here preserves Get From as its parent.
             * The outer Actions task is already running this utility child,
             * so its idle-state-only goBroadbandDownloadEpisode is inapplicable. */
            ((void (*)(void *,void *,void **))FW_ADDRESS(0x2b25770))(out,controller,(void **)&task);
            fprintf(stderr,"OPENTE3_LOCAL_DOWNLOAD native_task_started=1\n");
            return 1;
        }
        fprintf(stderr,"OPENTE3_LOCAL_DOWNLOAD native_task_unavailable=1\n");
    }
    return 0;
}
static void route_download(void *out,void *controller,void **offer)
{
    if(route_owned(out,controller,offer))return;
    original_download(out,controller,offer);
}
static void route_watch(void *out,void *controller,void **offer)
{
    if(route_owned(out,controller,offer))return;
    original_watch(out,controller,offer);
}
static void route_app_start(void *out,void *controller)
{
    /* Watch-now's partner popup starts AppLaunch directly, before the Get
     * From utility callbacks above. Keep the original child-task lifecycle,
     * but use its stock local download task for our explicit DOD offers. */
    void *model=controller?((void **)controller)[17]:NULL;
    if(model){
        void *command=NULL,*offer=NULL;
        ((void (*)(void **,void *))method(model,156))(&command,model);
        if(command && (command==FW_VALUE(0x4d4abe8) || command==FW_VALUE(0x4d4abec))){
            ((void (*)(void **,void *))method(model,172))(&offer,model);
            if(route_owned(out,controller,&offer))return;
        }
    }
    original_app_start(out,controller);
}
#ifndef OPENTE3_DOWNLOAD_ROUTE_TEST
__attribute__((constructor)) static void install_local_download_route(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore9applaunch18AppLaunchModel_obj5__newEN2hx9ObjectPtrINS0_4core4trio7mindrpc12IContext_objEEE")!=0x1fbfbf8 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4iris9framework18TaskController_obj24get_parentTaskControllerEv")!=0x2b243e0 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4iris9framework18TaskController_obj12startSubTaskEN2hx9ObjectPtrINS2_19ITaskController_objEEE")!=0x2b25770 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core4trio14TrioObject_obj9serializeEN2hx9ObjectPtrINS2_15ITrioObject_objEEEi")!=0x251d848 ||
       *(uintptr_t *)0x49072b4!=0x2130fec || *(uintptr_t *)0x49072bc!=0x21318b8 ||
       *(uintptr_t *)0x48e5448!=0x1fb9504 || *(uintptr_t *)0x4902604!=0x20fff90)return;
    original_download=(void *)0x2130fec;original_watch=(void *)0x21318b8;
    original_app_start=(void *)0x1fb9504;
    original_version_rows=(void *)0x20fff90;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(mprotect((void *)(0x49072b4&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    if(mprotect((void *)(0x48e5448&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    if(mprotect((void *)(0x4902604&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    *(uintptr_t *)0x49072b4=(uintptr_t)route_download;
    *(uintptr_t *)0x49072bc=(uintptr_t)route_watch;
    *(uintptr_t *)0x48e5448=(uintptr_t)route_app_start;
    *(uintptr_t *)0x4902604=(uintptr_t)version_rows;
    fprintf(stderr,"OPENTE3_LOCAL_DOWNLOAD installed=1 quick_menu=1 version_rows=1\n");
}
#endif
