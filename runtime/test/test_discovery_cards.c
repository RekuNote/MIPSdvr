/* Production view selection with synthetic DTOs only: no mounts/devices. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static char *directory;static void *address(uintptr_t);static void *field(void *,unsigned);
static unsigned char model[104];static int candy,identifier,identity,pictures,picture,url,view;
static void *real(void *value){return value;}
static void *fixture_candy(void *value){assert(value==model);return &candy;}
#define OPENTE3_DISCOVERY_CARDS_TEST
#define DC_DIRECTORY directory
#define DC_ADDRESS(a) address((uintptr_t)(a))
#define DC_FIELD(item,key) field(item,key)
#define DC_REAL(value) real(value)
#define DC_CANDY(value) fixture_candy(value)
#include "../native/discovery_cards.c"
static int original_calls,movie_calls,tv_calls,cast_calls;static unsigned array[4]={0,3,3,0};
static const char *identity_text="tivo:cl.536870913";
static const char *url_text="http://10.0.2.2:11405/art/0123456789abcdef0123456789abcdef.jpg?ready=1";
static void *field(void *item,unsigned key)
{
    if(item==&candy && key==826)return &identifier;
    if(item==&identifier && key==223)return &identity;
    if(item==&candy && key==823)return &pictures;
    if(item==&picture && key==400)return &url;
    assert(!"unexpected original DTO field");return NULL;
}
static void scalar(struct DcText *out,void **value)
{const char *text=*value==&identity?identity_text:url_text;out->length=(int)strlen(text);out->data=text;}
static void get_array(void **out,void **value){assert(*value==&pictures);*out=array;}
static void first(void **out,void *value,int index){assert(value==array && index==0);*out=&picture;}
static void movie(void **out,void *style){assert(style==&identifier);movie_calls++;*out=&view;}
static void tv(void **out,void *style){assert(style==&identifier);tv_calls++;*out=&view;}
static void cast(void **out,void **value){assert(*value==&view);cast_calls++;*out=*value;}
static void *address(uintptr_t value)
{
    switch(value){case 0x3385c54:return scalar;case 0x6a5d90:return get_array;case 0x6a49fc:return first;
        case 0x1c84770:return movie;case 0x1c7b548:return tv;case 0x1c5e618:case 0x1c5e5a4:return cast;}
    assert(!"unexpected original function");return NULL;
}
static void *original(void **out,void *style,void **info)
{assert(style==&identifier && *info==model);original_calls++;*out=&view;return out;}
static void receipt(char mode,const char *key,const char *scope,int expired)
{
    char path[1024];snprintf(path,sizeof path,"%s/536870913.discovery",directory);
    FILE *file=fopen(path,"w");assert(file);fprintf(file,"1 %c %s %s %lld\n",mode,key,scope,(long long)time(NULL)+(expired?-1:1200));fclose(file);
}
static void run(int selected,int width)
{
    unsigned char before[sizeof model];memcpy(before,model,sizeof model);void *info=model,*out=NULL;
    int old_original=original_calls,old_movie=movie_calls,old_tv=tv_calls;
    assert(dc_view(&out,&identifier,&info)==&out && out==&view && info==model);
    assert(original_calls==old_original+(selected==0));assert(movie_calls==old_movie+(selected==1));assert(tv_calls==old_tv+(selected==2));
    if(selected){int value;memcpy(&value,model+32,4);assert(value==width);memcpy(&value,model+36,4);assert(value==125);}
    for(unsigned i=0;i<sizeof model;i++)if(!selected || i<32 || i>=40)assert(model[i]==before[i]);
}
int main(int argc,char **argv)
{
    assert(argc==2);directory=argv[1];memset(model,0x5a,sizeof model);*(uintptr_t *)model=0x4897748;dc_original=original;
    const char *key="0123456789abcdef0123456789abcdef",*scope="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    run(0,0);char path[1024];snprintf(path,sizeof path,"%s/discovery.scope",directory);FILE *file=fopen(path,"w");assert(file);fprintf(file,"%s\n",scope);fclose(file);
    receipt('P',key,scope,0);run(1,83); /* A real series keeps its model/DTO/actions, with the original portrait view. */
    receipt('W',key,scope,0);run(2,167); /* A real movie keeps its type but uses the original wide view. */
    receipt('P',key,scope,0);run(1,83); /* Reusing the exact info never retains the previous wide view. */
    receipt('W',key,scope,0);run(2,167); /* Nor may a portrait remain selected after a wide update. */
    receipt('P',key,scope,1);run(0,0);
    receipt('P',"ffffffffffffffffffffffffffffffff",scope,0);run(0,0);
    receipt('P',key,"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",0);run(0,0);
    receipt('P',key,scope,0);url_text="https://remote.invalid/art/0123456789abcdef0123456789abcdef.jpg";run(0,0);
    assert(movie_calls==2 && tv_calls==2 && cast_calls==4);
    puts("original portrait/wide views preserve real info, actions and every non-layout byte");return 0;
}
