/* Use the stock 200x150 TV-cover size inside the original preview frame.
 * The movie's portrait placeholder otherwise limits a 4:3 cover to 133x100.
 * Only method pointers change; the original layouts/renderer draw the result.
 * Discovery/Gold Star models retain their original dimensions.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

typedef int (*Dimension)(void *);
static Dimension episode_width,episode_height,vod_width,vod_height,recording_width,recording_height;
static int landscape_preview(void *self)
{
    if(!self)return 0;
    const uintptr_t *table=*(const uintptr_t **)self;
    if(!table)return 0;
    const uintptr_t *type=(const uintptr_t *)table[-1];
    if(!type)return 0;
    const char *name=(const char *)type[1];
    return name && strstr(name,"PreviewPane") && !strstr(name,"GoldStar") &&
           !strstr(name,"Discovery") && !strstr(name,"Candy");
}
static int wider(void *self,Dimension original)
{int value=original(self);int match=landscape_preview(self);
 return value>0 && value<=200 && match?200:value;}
static int taller(void *self,Dimension original)
{int value=original(self);int match=landscape_preview(self);
 return value>0 && value<=200 && match?150:value;}
static int ew(void *self){return wider(self,episode_width);}
static int eh(void *self){return taller(self,episode_height);}
static int vw(void *self){return wider(self,vod_width);}
static int vh(void *self){return taller(self,vod_height);}
static int rw(void *self){return wider(self,recording_width);}
static int rh(void *self){return taller(self,recording_height);}

/* Detail/watch pages use the actions model's image helper, independently of
 * the My Shows preview model above. Its exported ABI is (out,self,item,w,h).
 * Only the stock portrait request changes; discovery's 167x125 is untouched. */
typedef void (*ActionImage)(void *,void *,void *,int,int);
static ActionImage record_image,content_image,offer_image;
static void action_record_image(void *out,void *self,void *item,int width,int height)
{if(width==133 && height==200){width=200;height=150;}record_image(out,self,item,width,height);}
static void action_content_image(void *out,void *self,void *item,int width,int height)
{if(width==133 && height==200){width=200;height=150;}content_image(out,self,item,width,height);}
static void action_offer_image(void *out,void *self,void *item,int width,int height)
{if(width==133 && height==200){width=200;height=150;}offer_image(out,self,item,width,height);}

/* Actions pages position their art independently of the image-info helper.
 * Widening just the image leaves the old portrait slot's left edge in place.
 * Give the original view a GC-owned landscape rectangle with the same centre.
 */
static void (*set_action_bounds)(void *,void *,void **);
static void action_bounds(void *out,void *self,void **bounds)
{
    void *volatile copy=NULL;void *none=NULL;void **use=bounds;
    if(bounds && *bounds){
        const unsigned char *r=*bounds;
        double height,width,x,y;
        memcpy(&height,r+8,8);memcpy(&width,r+16,8);
        memcpy(&x,r+24,8);memcpy(&y,r+32,8);
        static unsigned seen;
        if(seen++<8)fprintf(stderr,"OPENTE3_ACTION_ART_BOUNDS x=%g y=%g w=%g h=%g\n",x,y,width,height);
        if(width==133.0 && height==200.0){
            ((void (*)(void **,void **,void **,void **,void **))0x3278ff8)(
                (void **)&copy,&none,&none,&none,&none);
            height=150.0;width=200.0;x-=33.5;
            unsigned char *p=(void *)copy;
            memcpy(p+8,&height,8);memcpy(p+16,&width,8);
            memcpy(p+24,&x,8);memcpy(p+32,&y,8);
            use=(void **)&copy;
        }
    }
    set_action_bounds(out,self,use);
}

__attribute__((constructor)) static void install_action_art_bounds(void)
{
    if(!getenv("OPENTE3_LINUX_USER") || getenv("OPENTE3_COMPACT_PREVIEW"))return;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN6openfl4geom13Rectangle_obj5__newE7DynamicS2_S2_S2_")!=0x3278ff8 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib7actions4view26SynopsisAndPreviewView_obj17setPgdImageBoundsEN2hx9ObjectPtrIN6openfl4geom13Rectangle_objEEE")!=0x2fb3768)return;
    uintptr_t slots[]={0x4a395f8,0x4a3af80,0x4a3b3d0,0x4a3b820,0x4a3bc70,0x4a3d388,
        0x4a3d7c8,0x4a3dc18,0x4a3e070,0x4a3e4c0,0x4a3e900,0x4a3ed50,0x4a3f1a8,
        0x4a3f5f8,0x4a3fa38,0x4a9cf9c,0x4adbca4};
    for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++)if(*(uintptr_t *)slots[i]!=0x2fb3768)return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++)
        if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    set_action_bounds=(void *)0x2fb3768;
    for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++)*(uintptr_t *)slots[i]=(uintptr_t)action_bounds;
}

__attribute__((constructor)) static void install_action_art_layout(void)
{
    if(!getenv("OPENTE3_LINUX_USER") || getenv("OPENTE3_COMPACT_PREVIEW"))return;
    struct ImagePatch {const char *name;uintptr_t original,replacement;ActionImage *save;uintptr_t slots[18];} changes[]={
      {"_ZN3com4tivo6applib7actions20BasePreviewModel_obj21getRecordPgdImageInfoEN2hx9ObjectPtrINS0_4core4trio13Recording_objEEEii",0x31c5b38,(uintptr_t)action_record_image,&record_image,
       {0x4615d08,0x4a4166c,0x4a4a99c,0x4a507ac,0x4a50d24,0x4a5205c,0x4a5416c,0x4a566dc,0x4a625ac,0x4a64934,0x4a6625c,0x4a6750c,0x4a6a80c,0x4a93418,0x4abb1a4,0x4acbb30,0x4adb6a8,0}},
      {"_ZN3com4tivo6applib7actions20BasePreviewModel_obj22getContentPgdImageInfoEN2hx9ObjectPtrINS0_4core4trio11Content_objEEEii",0x31c5dfc,(uintptr_t)action_content_image,&content_image,
       {0x4615d70,0x4a41674,0x4a4a9a4,0x4a507b4,0x4a50d2c,0x4a52064,0x4a54174,0x4a566e4,0x4a625b4,0x4a6493c,0x4a66264,0x4a67514,0x4a6a814,0x4a93794,0x4abc310,0x4acc1ec,0x4adbb3c,0}},
      {"_ZN3com4tivo6applib7actions20BasePreviewModel_obj20getOfferPgdImageInfoEN2hx9ObjectPtrINS0_4core4trio9Offer_objEEEii",0x31c5da8,(uintptr_t)action_offer_image,&offer_image,
       {0x4615d50,0x4a41670,0x4a4a9a0,0x4a507b0,0x4a50d28,0x4a52060,0x4a54170,0x4a566e0,0x4a625b0,0x4a64938,0x4a66260,0x4a67510,0x4a6a810,0x4a957a0,0x4abb518,0x4acb614,0x4adb318,0}}
    };
    for(unsigned i=0;i<sizeof(changes)/sizeof(changes[0]);i++){
        if((uintptr_t)dlsym(RTLD_DEFAULT,changes[i].name)!=changes[i].original)return;
        for(unsigned j=0;changes[i].slots[j];j++)if(*(uintptr_t *)changes[i].slots[j]!=changes[i].original)return;
    }
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);unsigned count=0;
    for(unsigned i=0;i<sizeof(changes)/sizeof(changes[0]);i++){
        *changes[i].save=(ActionImage)changes[i].original;
        for(unsigned j=0;changes[i].slots[j];j++){
            uintptr_t slot=changes[i].slots[j];
            if(mprotect((void *)(slot&~(page-1)),page,PROT_READ|PROT_WRITE))return;
            *(uintptr_t *)slot=changes[i].replacement;count++;
        }
    }
    fprintf(stderr,"OPENTE3_ACTION_ART_LAYOUT slots=%u\n",count);
}

/* Use the firmware's TV-style synopsis card for every DVR recording. The
 * recording's real movie/series classification in the provider is unchanged.
 * Native managed String routines preserve Unicode and GC ownership. */
struct PreviewText {int length;const char *data;};
static void (*record_description)(struct PreviewText *,void *);
static void (*make_text)(struct PreviewText *,const char *);
static void (*join_text)(struct PreviewText *,const struct PreviewText *,const struct PreviewText *);
static void (*recording_completed)(void **,void *);
static void *preview_real(void *object)
{return object?((void *(*)(void *))(*(uintptr_t **)object)[4])(object):NULL;}
static void *preview_cast(void *object,const char *target)
{
    void *(*cast)(void *,void *,void *,int)=dlsym(RTLD_DEFAULT,"__dynamic_cast");
    void *source=dlsym(RTLD_DEFAULT,"_ZTIN2hx6ObjectE"),*type=dlsym(RTLD_DEFAULT,target);
    return object && cast && source && type?cast(object,source,type,-1):NULL;
}
static int recording_seconds(void *self)
{
    void **model=self;void *item=model[14]?model[14]:model[39]?model[39]:model[12];
    if(!item)return 0;
    void *data=((void **)item)[5];if(!data)return 0;
    void **table=*(void ***)data;void *value=NULL;
    ((void (*)(void **,void *,int))table[39])(&value,data,46);
    return value?((int (*)(void **))0x6a48b0)(&value):0;
}
static void describe_recording(struct PreviewText *out,void *self)
{
    record_description(out,self);
    int seconds=recording_seconds(self);if(seconds<=0 || seconds>604800)return;
    int minutes=(seconds+59)/60;char label[64];
    if(seconds<60)snprintf(label,sizeof label,"%d sec",seconds);
    else if(minutes<60)snprintf(label,sizeof label,"%d min",minutes);
    else if(minutes%60)snprintf(label,sizeof label,"%d hr %d min",minutes/60,minutes%60);
    else snprintf(label,sizeof label,"%d hr",minutes/60);
    if(out->length>0 && out->data)strcat(label," - ");
    struct PreviewText prefix,combined;make_text(&prefix,label);
    if(out->length>0 && out->data){join_text(&combined,&prefix,out);*out=combined;}
    else *out=prefix;
}
struct PreviewNullInt {unsigned char empty,pad[3];int value;};
struct PreviewNullBool {unsigned char empty,value;};
static void *native_synopsis_format(const char *name)
{
    void **named=dlsym(RTLD_DEFAULT,name);
    if(!named || !*named)return NULL;
    void *util=NULL,*format=NULL;
    ((void(*)(void **))0x2a72a94)(&util);if(!util)return NULL;
    struct PreviewNullInt color={0,{0},(int)0xff000000};
    struct PreviewNullBool highlight={1,0};
    /* Exact original createTextComponent theme lookup and default arguments. */
    ((void(*)(void **,void *,void **,void *,void *))(*(uintptr_t **)util)[568/4])(&format,util,named,&color,&highlight);
    static unsigned checked;
    if(format && checked++<4)fprintf(stderr,"OPENTE3_RECORDING_PREVIEW_THEME color=%08x\n",((unsigned(*)(void *))0x1c5feb0)(format));
    return format;
}
static void recording_complete(void **out,void *self)
{
    static unsigned diagnostic;
    unsigned allocated=0,matched=0,applied=0;
    void *raw_model=NULL,*raw_view=NULL;
    ((void(*)(void **,void *))0x2d7580c)(&raw_model,self);
    void *model=preview_cast(preview_real(raw_model),"_ZTIN3com4tivo6applib11previewpane32PreviewPaneRecordingModelNew_objE");
    ((void(*)(void **,void *))0x2d74864)(&raw_view,self);
    void *view=preview_cast(preview_real(raw_view),"_ZTIN3com4tivo6applib11previewpane23PreviewPaneViewBase_objE");
    if(model && view){
        struct PreviewText description={0};record_description(&description,model);
        const char *text_type="_ZTIN3com4tivo4iris9framework17TextComponent_objE";
        /* All ten field offsets and setters are independently verified from
         * the original exported set_bodyNText methods. Generic cards allocate
         * only the components they use, so no secondary widget is assumed. */
        static const uintptr_t setters[]={0x2e457d4,0x2e456f8,0x2e4561c,0x2e45540,0x2e45464,
            0x2e45388,0x2e4518c,0x2e45dec,0x2e45d10,0x2e45c34};
        for(unsigned i=0;i<10 && description.length>0 && description.data;i++){
            void *component=preview_cast(preview_real(((void **)view)[45+i]),text_type);if(!component)continue;
            allocated++;
            struct PreviewText text={0};((void(*)(struct PreviewText *,void *))0x28fd34c)(&text,component);
            if(text.length<description.length || !text.data ||
               memcmp(text.data+text.length-description.length,description.data,(size_t)description.length))continue;
            matched=1;void *white=native_synopsis_format("_ZN3com4tivo6applib4util19NamedTextFormat_obj21EncoreFontPreviewBodyE"),*unused=NULL;if(!white)break;
            ((void(*)(void **,void *,void **))0x28feec0)(&unused,component,&white);
            ((void(*)(struct PreviewText *,void *,struct PreviewText *))setters[i])(&text,view,&description);
            int seconds=recording_seconds(model);
            void *secondary=i?preview_cast(preview_real(((void **)view)[45]),text_type):NULL;
            struct PreviewText existing={0};
            if(secondary)((void(*)(struct PreviewText *,void *))0x28fd34c)(&existing,secondary);
            if(secondary && existing.length==0 && seconds>0 && seconds<=604800){
                int minutes=(seconds+59)/60;char label[64];
                if(seconds<60)snprintf(label,sizeof label,"%d sec",seconds);
                else if(minutes<60)snprintf(label,sizeof label,"%d min",minutes);
                else if(minutes%60)snprintf(label,sizeof label,"%d hr %d min",minutes/60,minutes%60);
                else snprintf(label,sizeof label,"%d hr",minutes/60);
                struct PreviewText duration={0};make_text(&duration,label);
                void *muted=native_synopsis_format("_ZN3com4tivo6applib4util19NamedTextFormat_obj24EncoreFontPreviewDetailsE");
                if(muted)((void(*)(void **,void *,void **))0x28feec0)(&unused,secondary,&muted);
                ((void(*)(struct PreviewText *,void *,struct PreviewText *))setters[0])(&existing,view,&duration);
            }else if(seconds>0 && seconds<=604800){
                /* Other original card layouts may lack an empty secondary
                 * field, or already use it for a real episode title. Keep
                 * both facts together in the same white synopsis instead. */
                struct PreviewText combined={0};describe_recording(&combined,model);
                ((void(*)(struct PreviewText *,void *,struct PreviewText *))setters[i])(&text,view,&combined);
            }
            applied=1;fprintf(stderr,"OPENTE3_RECORDING_PREVIEW_NATIVE_STYLE body=%u\n",i+1);break;
        }
    }
    if(diagnostic++<8)fprintf(stderr,"OPENTE3_RECORDING_PREVIEW_STYLE_CHECK model=%d view=%d allocated=%u matched=%u applied=%u\n",!!model,!!view,allocated,matched,applied);
    recording_completed(out,self);
}
__attribute__((constructor)) static void install_uniform_recording_preview(void)
{
    const char *name="_ZN3com4tivo6applib11previewpane32PreviewPaneRecordingModelNew_obj15get_descriptionEv";
    if(!getenv("OPENTE3_LINUX_USER") || (uintptr_t)dlsym(RTLD_DEFAULT,name)!=0x2d6f1b0)return;
    const char *movie="_ZN3com4tivo6applib11previewpane7myshows31MyShowsPreviewPanePopulator_obj17populateMovie_dynEv";
    if((uintptr_t)dlsym(RTLD_DEFAULT,movie)!=0x2c8b07c || *(uintptr_t *)0x4a0aa50!=0x2c8c60c ||
       *(uintptr_t *)0x4a0aa64!=0x2c8d19c || *(uintptr_t *)0x4a0aa40!=0x2d75b8c)return;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN6StringC1EPKc")!=0x3386e30 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZNK6StringplES_")!=0x3386918)return;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4iris9framework17TextComponent_obj13getTextFormatEv")!=0x28feeb0 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4iris9framework17TextComponent_obj13setTextFormatEN2hx9ObjectPtrINS2_23TextComponentFormat_objEEE")!=0x28feec0 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4iris9framework23TextComponentFormat_obj9get_colorEv")!=0x1c5feb0)return;
    uintptr_t slots[]={0x4541230,0x4a13eb4,0x4a175cc,0x4a9abe0,0x4aebe90,0x4af9ab0};
    for(unsigned i=0;i<6;i++)if(*(uintptr_t *)slots[i]!=0x2d6f1b0)return;
    record_description=(void (*)(struct PreviewText *,void *))0x2d6f1b0;
    make_text=(void (*)(struct PreviewText *,const char *))0x3386e30;
    join_text=(void (*)(struct PreviewText *,const struct PreviewText *,const struct PreviewText *))0x3386918;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    for(unsigned i=0;i<6;i++){
        if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
        *(uintptr_t *)slots[i]=(uintptr_t)describe_recording;
    }
    if(mprotect((void *)(0x4a0aa50&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    /* Same populator class, same (out,self) ABI. Its stock synopsis layout
     * accepts the recording model used by both movie and episode cards. */
    *(uintptr_t *)0x4a0aa50=0x2c8d19c;
    recording_completed=(void (*)(void **,void *))0x2d75b8c;
    *(uintptr_t *)0x4a0aa40=(uintptr_t)recording_complete;
    fprintf(stderr,"OPENTE3_RECORDING_PREVIEW_SYNOPSIS slots=7\n");
}

__attribute__((constructor)) static void install_thumbnail_layout(void)
{
    if(!getenv("OPENTE3_LINUX_USER") || getenv("OPENTE3_COMPACT_PREVIEW"))return;
    struct Patch {const char *name;uintptr_t original,replacement;Dimension *save;uintptr_t slots[6];uintptr_t exported;} changes[]={
      {"_ZN3com4tivo6applib11previewpane30PreviewPaneEpisodeModelNew_obj20getPreviewImageWidthEv",0x2dcbed8,(uintptr_t)ew,&episode_width,
       {0x455412c,0x4a1d8c8,0x4a1dff8,0x4a1e3d8,0x4a9ee6c,0x4aebc34}},
      {"_ZN3com4tivo6applib11previewpane30PreviewPaneEpisodeModelNew_obj21getPreviewImageHeightEv",0x2dcee9c,(uintptr_t)eh,&episode_height,
       {0x45543e8,0x4a1d8cc,0x4a1dffc,0x4a1e3dc,0x4a9b604,0x4aeb158}},
      {"_ZN3com4tivo6applib11previewpane30PreviewPaneVodBaseModelNew_obj20getPreviewImageWidthEv",0x2d278f0,(uintptr_t)vw,&vod_width,
       {0x4a11644,0x4a121e4,0x4a127f4,0x4a9dae4,0x4af9a98,0}},
      {"_ZN3com4tivo6applib11previewpane30PreviewPaneVodBaseModelNew_obj21getPreviewImageHeightEv",0x2d287f0,(uintptr_t)vh,&vod_height,
       {0x4a11648,0x4a121e8,0x4a127f8,0x4a94a78,0x4afab40,0}},
      /* The recording model overrides the episode dimensions. Its exported
       * dynamic-method wrapper identifies this exact firmware build. */
      {"_ZN3com4tivo6applib11previewpane32PreviewPaneRecordingModelNew_obj24getPreviewImageWidth_dynEv",0x2d6a884,(uintptr_t)rw,&recording_width,
       {0x4540e6c,0x4a175bc,0,0,0,0},0x2d63e1c},
      {"_ZN3com4tivo6applib11previewpane32PreviewPaneRecordingModelNew_obj25getPreviewImageHeight_dynEv",0x2d6f644,(uintptr_t)rh,&recording_height,
       {0x4541298,0x4a175c0,0,0,0,0},0x2d63dd8}
    };
    for(unsigned i=0;i<sizeof(changes)/sizeof(changes[0]);i++){
        if((uintptr_t)dlsym(RTLD_DEFAULT,changes[i].name)!=(changes[i].exported?changes[i].exported:changes[i].original))return;
        for(unsigned j=0;j<6 && changes[i].slots[j];j++)
            if(*(uintptr_t *)changes[i].slots[j]!=changes[i].original)return;
    }
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);unsigned count=0;
    for(unsigned i=0;i<sizeof(changes)/sizeof(changes[0]);i++){
        *changes[i].save=(Dimension)changes[i].original;
        for(unsigned j=0;j<6 && changes[i].slots[j];j++){
            uintptr_t slot=changes[i].slots[j];
            if(mprotect((void *)(slot&~(page-1)),page,PROT_READ|PROT_WRITE))return;
            *(uintptr_t *)slot=changes[i].replacement;count++;
        }
    }
    fprintf(stderr,"OPENTE3_LANDSCAPE_PREVIEW slots=%u\n",count);
}

#include "myshows_preview_metadata.h"
