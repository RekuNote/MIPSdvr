/* Select original native discovery views using exact, private art receipts.
 * Only CandyInfo's two presentation dimensions change. Its real collection
 * type, Candy DTO, title/year, actions, flyout and navigation remain original. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifndef OPENTE3_DISCOVERY_CARDS_TEST
#include <dlfcn.h>
#include <sys/mman.h>
#include <unistd.h>
#endif
#ifndef DC_DIRECTORY
#define DC_DIRECTORY "/.opente3/myshows-previews"
#endif
#ifndef DC_ADDRESS
#define DC_ADDRESS(a) ((void *)(uintptr_t)(a))
#endif
struct DcText {int length;const char *data;};
static void *(*dc_original)(void **,void *,void **);
static void *dc_field(void *item,unsigned key)
{
#ifdef DC_FIELD
    return DC_FIELD(item,key);
#else
    void *fields=item?((void **)item)[5]:NULL,*out=NULL;
    if(fields)((void (*)(void **,void *,unsigned))(*(uintptr_t **)fields)[39])(&out,fields,key);
    return out;
#endif
}
static void *dc_real(void *value)
{
#ifdef DC_REAL
    return DC_REAL(value);
#else
    return value?((void *(*)(void *))(*(uintptr_t **)value)[4])(value):NULL;
#endif
}
static int dc_hex(const char *text,size_t n)
{for(size_t i=0;i<n;i++)if(!((text[i]>='0' && text[i]<='9') || (text[i]>='a' && text[i]<='f')))return 0;return 1;}
static int dc_proxy(struct DcText text,char key[33])
{
    static const char prefix[]="http://10.0.2.2:11405/art/";size_t p=sizeof prefix-1;
    if(!text.data || (text.length!=(int)(p+36) && text.length!=(int)(p+44)) ||
       memcmp(text.data,prefix,p) || !dc_hex(text.data+p,32) || memcmp(text.data+p+32,".jpg",4))return 0;
    if(text.length==(int)(p+44) && memcmp(text.data+p+36,"?ready=1",8))return 0;
    memcpy(key,text.data+p,32);key[32]=0;return 1;
}
static unsigned dc_number(struct DcText text)
{
    if(!text.data || text.length<9 || text.length>18 || memcmp(text.data,"tivo:cl.",8))return 0;
    unsigned n=0;for(int i=8;i<text.length;i++){
        unsigned digit=(unsigned)(text.data[i]-'0');
        if(digit>9 || n>(0x7fffffffu-digit)/10)return 0;
        n=n*10+digit;
    }return n;
}
static int dc_receipt(unsigned number,const char *key,char *mode)
{
    char path[160],saved_key[33],scope[65],current[65],extra;long long expires=0;unsigned version=0;
    snprintf(path,sizeof path,"%s/%u.discovery",DC_DIRECTORY,number);FILE *file=fopen(path,"r");if(!file)return 0;
    int valid=fscanf(file,"%u %c %32s %64s %lld %c",&version,mode,saved_key,scope,&expires,&extra)==5;fclose(file);
    long long now=(long long)time(NULL);
    if(!valid || version!=1 || (*mode!='P' && *mode!='W') || strlen(saved_key)!=32 || strlen(scope)!=64 ||
       !dc_hex(saved_key,32) || !dc_hex(scope,64) || strcmp(saved_key,key) || expires<=now || expires>now+1800)return 0;
    snprintf(path,sizeof path,"%s/discovery.scope",DC_DIRECTORY);file=fopen(path,"r");if(!file)return 0;
    valid=fscanf(file,"%64s %c",current,&extra)==1;fclose(file);
    return valid && strlen(current)==64 && dc_hex(current,64) && !strcmp(current,scope);
}
static void *dc_view(void **out,void *style,void **info)
{
    void *real=info?dc_real(*info):NULL;
    if(!real || *(uintptr_t *)real!=0x4897748)return dc_original(out,style,info);
#ifdef DC_CANDY
    void *candy=DC_CANDY(real);
#else
    void *candy=((void **)real)[7];
#endif
    void *identifier=dc_real(dc_field(candy,826)),*identity=dc_field(identifier,223);
    struct DcText text={0};if(identity)((void (*)(struct DcText *,void **))DC_ADDRESS(0x3385c54))(&text,&identity);
    unsigned number=dc_number(text);if(!number)return dc_original(out,style,info);
    void *pictures=dc_field(candy,823),*array=NULL,*first=NULL,*url=NULL;
    if(pictures)((void (*)(void **,void **))DC_ADDRESS(0x6a5d90))(&array,&pictures);
    if(!array || !((unsigned *)array)[1] || ((unsigned *)array)[1]>8)return dc_original(out,style,info);
    ((void (*)(void **,void *,int))DC_ADDRESS(0x6a49fc))(&first,array,0);
    url=dc_field(first,400);text=(struct DcText){0};
    if(url)((void (*)(struct DcText *,void **))DC_ADDRESS(0x3385c54))(&text,&url);
    char key[33],mode;if(!dc_proxy(text,key) || !dc_receipt(number,key,&mode))return dc_original(out,style,info);
    /* These are the original ResCandy image sizes, not collection metadata. */
    int width=mode=='P'?83:167,height=125;
    memcpy((char *)real+32,&width,4);memcpy((char *)real+36,&height,4);
    void *view=NULL;
    ((void (*)(void **,void *))DC_ADDRESS(mode=='P'?0x1c84770:0x1c7b548))(&view,style);
    ((void (*)(void **,void **))DC_ADDRESS(mode=='P'?0x1c5e618:0x1c5e5a4))(out,&view);
    static unsigned shown;if(shown++<8)fprintf(stderr,"OPENTE3_DISCOVERY_CARD_VIEW portrait=%d original_view=1\n",mode=='P');
    return out;
}
#ifndef OPENTE3_DISCOVERY_CARDS_TEST
__attribute__((constructor)) static void install_discovery_cards(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore9discovery13CandyInfo_obj5__newEN2hx9ObjectPtrINS0_4core4trio9Candy_objEEE")!=0x1c96e40 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore9discovery18CandyViewMovie_obj5__newE6String")!=0x1c84770 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore9discovery15CandyViewTv_obj5__newE6String")!=0x1c7b548)return;
    const uint32_t *entry=DC_ADDRESS(0x1c52644);
    if(entry[0]!=0x3c1c02f8 || entry[1]!=0x279cb330 || entry[2]!=0x0399e021 || entry[3]!=0x27bdff58)return;
    const uintptr_t slots[]={0x41a4acc,0x4bc7bd0};
    for(unsigned i=0;i<2;i++)if(*(uintptr_t *)slots[i]!=0x1c52644)return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);if(!page || page==(uintptr_t)-1)return;
    for(unsigned i=0;i<2;i++)if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    dc_original=DC_ADDRESS(0x1c52644);for(unsigned i=0;i<2;i++)*(uintptr_t *)slots[i]=(uintptr_t)dc_view;
    FILE *file=fopen("/etc/opente3-discovery-card-capability","w");if(file){fputs("1\n",file);fclose(file);}
    fprintf(stderr,"OPENTE3_DISCOVERY_CARD_VIEW_READY slots=2\n");
}
#endif
