/* Feed existing programme art to the original MyShows image factory.
 * Native series folders and saved-series groups otherwise select the folder
 * placeholder. Change only the image input, preserving the original model,
 * identities, counts, navigation, widgets and renderer. No recordings or
 * recordingFolderItem objects are constructed. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifndef OPENTE3_BOOKMARK_PREVIEW_TEST
#include <dlfcn.h>
#include <sys/mman.h>
#include <unistd.h>
#endif
#ifndef FW_ADDRESS
#define FW_ADDRESS(address) ((void *)(uintptr_t)(address))
#endif
#ifndef BOOKMARK_PREVIEW_DIRECTORY
#define BOOKMARK_PREVIEW_DIRECTORY "/.opente3/myshows-previews"
#endif
struct BookmarkPreviewText {int length;const char *data;};
static void *(*bookmark_preview_original)(void **,void *);
static void *(*bookmark_preview_title_original)(void **,void *);
/* Bounded observations of our own wrapper's control flow. Do not inspect
 * other processes or print DTO strings, pointers, URLs or file contents. */
enum BpStage {BP_ENTER,BP_NO_IMAGE,BP_COMPLETE,BP_EXISTING,BP_MSI_ID,
    BP_COLLECTION_ID,BP_ID_MISMATCH,BP_CONTENT,BP_NO_RECEIPT,BP_RECEIPT_READ,
    BP_COLLECTION_CAST,BP_RECEIPT_ID,BP_RECEIPT_MISMATCH,BP_RECEIPT_IMAGES,BP_APPLIED,BP_NATIVE_SCOPE,BP_STAGE_COUNT};
static void bp_trace(unsigned path,unsigned stage,unsigned fields)
{
    static unsigned seen[2][BP_STAGE_COUNT];
    static const char *const names[]={"enter","no_image","complete","existing","msi_id",
        "collection_id","id_mismatch","content","no_receipt","receipt_read",
        "collection_cast","receipt_id","receipt_mismatch","receipt_images","applied","native_scope"};
    if(path<2 && stage<BP_STAGE_COUNT && seen[path][stage]++<8)
        fprintf(stderr,"OPENTE3_MYSHOWS_PREVIEW_PATH getter=%u stage=%s fields=%u\n",path,names[stage],fields);
}
static uintptr_t bp_method(void *self,unsigned offset)
{
#ifdef BOOKMARK_PREVIEW_METHOD
    return BOOKMARK_PREVIEW_METHOD(self,offset);
#else
    return self?*(uintptr_t *)(*(uintptr_t *)self+offset):0;
#endif
}
static void *bp_field(void *item,unsigned key)
{
    void *fields=item?((void **)item)[5]:NULL,*result=NULL;
    if(fields)((void (*)(void **,void *,unsigned))bp_method(fields,156))(&result,fields,key);
    return result;
}
static int bp_number(struct BookmarkPreviewText *text,unsigned *number)
{
    if(!text->data || text->length<9 || text->length>18 || memcmp(text->data,"tivo:cl.",8))return 0;
    unsigned n=0;
    for(int i=8;i<text->length;i++){
        unsigned digit=(unsigned)(text->data[i]-'0');
        if(digit>9 || n>(UINT32_MAX-digit)/10)return 0;
        n=n*10+digit;
    }
    *number=n;return n>0 && n<0x40000000u;
}
static int bp_id(void *item,unsigned key,unsigned *number)
{
    void *value=bp_field(item,key);struct BookmarkPreviewText text={0};
    if(!value)return 0;
    ((void (*)(struct BookmarkPreviewText *,void **))FW_ADDRESS(0x3385c54))(&text,&value);
    return bp_number(&text,number);
}
static void *bp_collection(void *object)
{
#ifdef BOOKMARK_PREVIEW_COLLECTION
    return BOOKMARK_PREVIEW_COLLECTION(object);
#else
    void *real=object?((void *(*)(void *))bp_method(object,16))(object):NULL;
    void *(*cast)(void *,void *,void *,int)=dlsym(RTLD_DEFAULT,"__dynamic_cast");
    return real && cast?cast(real,dlsym(RTLD_DEFAULT,"_ZTIN2hx6ObjectE"),
        dlsym(RTLD_DEFAULT,"_ZTIN3com4tivo4core4trio14Collection_objE"),-1):NULL;
#endif
}
static int bp_bind_images(void *image,void *images)
{
#ifdef BOOKMARK_PREVIEW_BIND
    return BOOKMARK_PREVIEW_BIND(image,images);
#else
    void *real=image?((void *(*)(void *))bp_method(image,16))(image):NULL;
    if(!real || *(uintptr_t *)real!=0x46cad78)return 0;
    /* Original PgdImageInfo.__construct and __Mark own +44/images. +49 is
     * its presentation-only isFolder bit, independent of MyShowsItem. */
    memcpy((char *)real+44,&images,sizeof images);
    ((unsigned char *)real)[49]=0;
    memset((char *)real+8,0,sizeof(void *));
    return 1;
#endif
}
static int bp_image_complete(void *image)
{
#ifdef BOOKMARK_PREVIEW_COMPLETE
    return BOOKMARK_PREVIEW_COMPLETE(image);
#else
    void *real=image?((void *(*)(void *))bp_method(image,16))(image):NULL;
    if(!real || *(uintptr_t *)real!=0x46cad78 || ((unsigned char *)real)[49])return 0;
    void *images=NULL;memcpy(&images,(char *)real+44,sizeof images);
    return images && ((unsigned *)images)[1] && ((unsigned *)images)[1]<=64;
#endif
}
static int bp_bind_field(void *image,void *item)
{
    /* Original Collection/content image factories fetch key 12 before
     * getImageInfosFromImages (8ad2c8/8ad314). Key 265 is the category list
     * used by the MyShowsItem factory, not an image field. */
    void *pictures=bp_field(item,12),*array=NULL,*info=NULL;
    if(!pictures)return 0;
    ((void (*)(void **,void **))FW_ADDRESS(0x6a5d90))(&array,&pictures);
    if(!array || !((unsigned *)array)[1] || ((unsigned *)array)[1]>64)return 0;
    ((void (*)(void **,void **))FW_ADDRESS(0x20f2014))(&info,&array);
    return info && ((unsigned *)info)[1] && ((unsigned *)info)[1]<=64 && bp_bind_images(image,info);
}
static int bp_native_scope(FILE *file,unsigned n)
{
    char line[192],account[65],current[65],extra,path[1024];
    unsigned schema=0,folder=0,collection=0;unsigned long long expires=0;
    if(!fgets(line,sizeof line,file) || !strchr(line,'\n') ||
       sscanf(line,"%u %u %u %llu %64s %c",&schema,&folder,&collection,&expires,account,&extra)!=5 ||
       schema!=1 || folder!=n || collection!=n || strlen(account)!=64 ||
       strspn(account,"0123456789abcdef")!=64)return 0;
    time_t now=time(NULL);
    if(now<0 || expires<(unsigned long long)now || expires>(unsigned long long)now+7200)return 0;
    snprintf(path,sizeof path,"%s/%u.native-account",BOOKMARK_PREVIEW_DIRECTORY,n);
    FILE *marker=fopen(path,"r");if(!marker)return 0;
    int ok=fgets(line,sizeof line,marker)!=NULL;fclose(marker);
    if(!ok || !strchr(line,'\n') || sscanf(line,"%u %u %64s %c",&schema,&folder,current,&extra)!=3)return 0;
    return schema==1 && folder==n && strlen(current)==64 && !strcmp(current,account);
}
static void bp_apply_images(void **out,void *self,unsigned path_kind)
{
    void **model=self;void *msi=model?model[39]:NULL;unsigned n=0,collection_n=0;
    unsigned fields=model?((model[14]?1u:0u)|(msi?2u:0u)|(model[12]?4u:0u)|(model[40]?8u:0u)):0;
    if(!model || !out || !*out){bp_trace(path_kind,BP_NO_IMAGE,fields);return;}
    if(bp_image_complete(*out)){bp_trace(path_kind,BP_COMPLETE,fields);return;}
    /* Both original getter entry points choose among these same three
     * already-owned DTOs. A folder's real series art can be present on its
     * recording or MSI even when the folder image factory discards it.
     * Never synthesize a child or change the model's selected identity. */
    if(bp_bind_field(*out,model[14]) || bp_bind_field(*out,msi) || bp_bind_field(*out,model[12])) {
        static unsigned shown;
        if(shown++<16)fprintf(stderr,"OPENTE3_MYSHOWS_PREVIEW_EXISTING_ART\n");
        bp_trace(path_kind,BP_EXISTING,fields);
        return;
    }
    /* The MSI schema omits image entirely. Natural native folder IDs use a
     * separate exact-ID/account-scoped collection-only receipt; explicit
     * saved-series IDs retain their original bookmark receipt path. */
    if(!bp_id(msi,484,&n)){bp_trace(path_kind,BP_MSI_ID,fields);return;}
    int native=n<0x20000000u;
    if(native){
        void *folder=bp_field(msi,1422);
        if(!folder || !((int (*)(void **))FW_ADDRESS(0x6a48d4))(&folder)){
            bp_trace(path_kind,BP_NATIVE_SCOPE,fields);return;
        }
    }
    if(!bp_id(msi,223,&collection_n)){bp_trace(path_kind,BP_COLLECTION_ID,fields);return;}
    if(n!=collection_n){bp_trace(path_kind,BP_ID_MISMATCH,fields);return;}
    if(bp_field(msi,43)){bp_trace(path_kind,BP_CONTENT,fields);return;}
    char path[1024];snprintf(path,sizeof path,"%s/%u.%s",BOOKMARK_PREVIEW_DIRECTORY,n,native?"native-art":"bookmark.json");
    FILE *file=fopen(path,"rb");
    if(!file){bp_trace(path_kind,BP_NO_RECEIPT,fields);return;}
    if(native && !bp_native_scope(file,n)){fclose(file);bp_trace(path_kind,BP_NATIVE_SCOPE,fields);return;}
    char *json=malloc(32769);
    if(!json){fclose(file);bp_trace(path_kind,BP_RECEIPT_READ,fields);return;}
    size_t length=fread(json,1,32769,file);int failed=ferror(file);fclose(file);
    if(failed || length<2 || length>=32769){free(json);bp_trace(path_kind,BP_RECEIPT_READ,fields);return;}
    json[length]=0;
    /* A managed String copy is required: original image URLs outlive this
     * stack buffer. deserialize(String*,flags) is the original MIPS o32 ABI. */
    struct BookmarkPreviewText text={0};void *trio=NULL;
    ((void (*)(struct BookmarkPreviewText *,const char *))FW_ADDRESS(0x3386e30))(&text,json);
    free(json);
    ((void (*)(void **,struct BookmarkPreviewText *,int))FW_ADDRESS(0x251ea50))(&trio,&text,0);
    void *collection=bp_collection(trio);
    if(!collection){bp_trace(path_kind,BP_COLLECTION_CAST,fields);return;}
    if(!bp_id(collection,223,&collection_n)){bp_trace(path_kind,BP_RECEIPT_ID,fields);return;}
    if(collection_n!=n){bp_trace(path_kind,BP_RECEIPT_MISMATCH,fields);return;}
    if(!bp_bind_field(*out,collection)){bp_trace(path_kind,BP_RECEIPT_IMAGES,fields);return;}
    static unsigned shown;if(shown++<8)fprintf(stderr,"%s\n",native?"OPENTE3_NATIVE_FOLDER_PREVIEW_COLLECTION_ART":"OPENTE3_BOOKMARK_PREVIEW_COLLECTION_ART");
    bp_trace(path_kind,BP_APPLIED,fields);
}
static void *bookmark_preview_image(void **out,void *self)
{
    bp_trace(0,BP_ENTER,self!=NULL);
    void *result=bookmark_preview_original(out,self);
    bp_apply_images(out,self,0);
    return result;
}
static void *bookmark_preview_image_and_title(void **out,void *self)
{
    bp_trace(1,BP_ENTER,self!=NULL);
    void *result=bookmark_preview_title_original(out,self);
    bp_apply_images(out,self,1);
    return result;
}
static int bp_guard(const uint32_t *converter,const uint32_t *parser,const uint32_t *getter)
{
    return converter && parser && getter && converter[0]==0x3c1c02a9u && converter[1]==0x279cef18u &&
        converter[2]==0x0399e021u && converter[3]==0x27bdff58u &&
        parser[0]==0x3c1c0263u && parser[1]==0x279c2ba0u && parser[2]==0x0399e021u && parser[3]==0x27bdffc8u &&
        getter[0]==0x3c1c01d8u && getter[1]==0x279c9ea0u && getter[2]==0x0399e021u && getter[3]==0x27bdffb8u;
}
#ifndef OPENTE3_BOOKMARK_PREVIEW_TEST
__attribute__((constructor)) static void install_bookmark_preview(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core4trio14TrioObject_obj11deserializeE6Stringi")!=0x251ea50 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib11previewpane32PreviewPaneRecordingModelNew_obj45get_previewImageInfoAndSetRfiTitleIfAvailableEv")!=0x2d6d470 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib11previewpane32PreviewPaneRecordingModelNew_obj24get_previewImageInfo_dynEv")!=0x2d63d94 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN6StringC1EPKc")!=0x3386e30 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6shared4util11MdoUtil_obj23getImageInfosFromImagesE5ArrayI7DynamicE")!=0x20f2014 ||
       !dlsym(RTLD_DEFAULT,"_ZTIN3com4tivo4core4trio14Collection_objE") ||
       !bp_guard(FW_ADDRESS(0x20f2014),FW_ADDRESS(0x251ea50),FW_ADDRESS(0x2d6a460)))return;
    /* The property getter and the title-synchronizing getter both reach the
     * original image factory. Cover both native call paths; each wrapper
     * first calls that entry point's own original implementation. */
    const uintptr_t slots[]={0x4540ddc,0x4a175c4};
    const uintptr_t title_slots[]={0x4541110,0x4a13eb0,0x4a175c8,0x4a9cd88,0x4aeb3e0,0x4afa884};
    for(unsigned i=0;i<2;i++)if(*(uintptr_t *)slots[i]!=0x2d6a460)return;
    for(unsigned i=0;i<6;i++)if(*(uintptr_t *)title_slots[i]!=0x2d6d470)return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!page || page==(uintptr_t)-1)return;
    for(unsigned i=0;i<2;i++)if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    for(unsigned i=0;i<6;i++)if(mprotect((void *)(title_slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    bookmark_preview_original=FW_ADDRESS(0x2d6a460);
    bookmark_preview_title_original=FW_ADDRESS(0x2d6d470);
    for(unsigned i=0;i<2;i++)*(uintptr_t *)slots[i]=(uintptr_t)bookmark_preview_image;
    for(unsigned i=0;i<6;i++)*(uintptr_t *)title_slots[i]=(uintptr_t)bookmark_preview_image_and_title;
    fprintf(stderr,"OPENTE3_BOOKMARK_PREVIEW_READY slots=8\n");
}
#endif
