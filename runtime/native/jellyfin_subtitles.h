/* Original Premiere subtitle menu, populated by the authenticated Jellyfin
 * transport. Only data dispatch slots are redirected on this exact firmware. */
#define SUBTITLE_ID_BASE 0x60000000
struct JellyfinSubtitle { int index;char name[193]; };
static __thread struct JellyfinSubtitle subtitle_rows[64];
static __thread char subtitle_identity[33];
static __thread int subtitle_stock_description;
static int subtitle_count(void)
{
    subtitle_identity[0]=0;
    if(!jellyfin_vod_active())return 0;
    FILE *active=fopen("/run/opente3-vod-active","r");if(!active)return 0;
    char identity[33]={0};int ok=fscanf(active,"%32[0-9a-f]",identity);fclose(active);
    if(ok!=1 || strlen(identity)!=32)return 0;
    FILE *file=fopen("/run/opente3-vod-subtitle-tracks.tsv","r");if(!file)return 0;
    char line[512];int count=0;
    if(!fgets(line,sizeof line,file) || strncmp(line,identity,32) || line[32]!='\n'){fclose(file);return 0;}
    memcpy(subtitle_identity,identity,33);
    while(count<64 && fgets(line,sizeof line,file)){
        char *end;long index=strtol(line,&end,10);
        if(index<0 || index>65535 || *end!='\t')continue;
        end++;end[strcspn(end,"\r\n")]=0;
        subtitle_rows[count].index=(int)index;
        snprintf(subtitle_rows[count].name,sizeof subtitle_rows[count].name,"%s",end);count++;
    }
    fclose(file);return count;
}
static int subtitle_selection(int *index)
{
    int count=subtitle_count();if(!count){*index=-1;return 0;}
    *index=subtitle_rows[0].index;
    FILE *file=fopen("/run/opente3-vod-subtitles","r");if(!file)return 0;
    char identity[33];int enabled=0,chosen=-1;
    int ok=fscanf(file,"%32s %d %d",identity,&enabled,&chosen);fclose(file);
    if(ok!=3 || strcmp(identity,subtitle_identity))return 0;
    for(int i=0;i<count;i++)if(subtitle_rows[i].index==chosen){*index=chosen;return !!enabled;}
    return 0;
}
static int subtitle_choose(int enabled,int index)
{
    if(!subtitle_identity[0])return 0;
    char temporary[128];snprintf(temporary,sizeof temporary,"/run/opente3-vod-subtitles.%ld.tmp",(long)getpid());
    FILE *file=fopen(temporary,"w");if(!file)return 0;
    int failed=fprintf(file,"%s %d %d\n",subtitle_identity,!!enabled,index)<0;
    if(fclose(file))failed=1;
    if(failed || rename(temporary,"/run/opente3-vod-subtitles")){unlink(temporary);return 0;}
    return 1;
}
static void (*original_subtitle_languages)(void*,void**,void*);
static void subtitle_languages(void *self,void **streams,void *array)
{
    /* The stock availability paragraph lists broadcast CC services itself.
       Jellyfin's opaque track IDs belong only in the native track picker. */
    if(subtitle_stock_description)return;
    int count=subtitle_count();if(!count){original_subtitle_languages(self,streams,array);return;}
    typedef int (*Add)(void*,const void*);
    Add add=(Add)firmware_symbol("/lib/libtmk.so","_ZN18TmkGenericIntArray3AddEPKv");
    if(!add)return;
    for(int i=0;i<count;i++){int code=SUBTITLE_ID_BASE+subtitle_rows[i].index;add(array,&code);}
}
static void *(*original_language_model)(void**,void*,long);
static void *subtitle_language_model(void **out,void *pool,long code)
{
    int count=subtitle_count(),found=-1;
    for(int i=0;i<count;i++)if(code==SUBTITLE_ID_BASE+subtitle_rows[i].index){found=i;break;}
    if(found<0)return original_language_model(out,pool,code);
    typedef void (*Get)(void**,void*);
    typedef void *(*New)(unsigned,void*);
    typedef void (*Text)(void*,const char*);
    typedef void (*Release)(void*);
    Get get=(Get)dlsym(RTLD_DEFAULT,"_ZN22TvPresentationDocument3GetEP10TmkMempool");
    New allocate=(New)firmware_symbol("/lib/libtmk.so","_ZN7TmkCorenwEjP10TmkMempool");
    Text text=(Text)firmware_symbol("/lib/libtmk.so","_ZN9TmkStringC1EPKc");
    Release release=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    void *document=NULL;if(get)get(&document,NULL);
    void *list=document?*(void**)((uint8_t*)document+1276):NULL;
    void *first=list && *(void**)((uint8_t*)list+44)?**(void***)((uint8_t*)list+44):NULL;
    *out=NULL;
    if(first && allocate && text){
        /* The resource owns valid TvModelListOfStringsItemInt objects:
           vtable/pool/refcount, original TmkString at +12, integer at +16.
           Clone the native model type and construct an owned string. */
        void *model=allocate(20,pool);
        if(model){
            memcpy(model,first,20);((void**)model)[1]=pool;((uint32_t*)model)[2]=1;
            text((uint8_t*)model+12,subtitle_rows[found].name);((int*)model)[4]=(int)code;
            *out=model;
        }
    }
    if(document && release)release(document);
    return out;
}
static void *(*original_current_subtitle)(void**,void*,void**);
static void *current_subtitle(void **out,void *pool,void **listener)
{
    int index;if(!subtitle_count())return original_current_subtitle(out,pool,listener);
    subtitle_selection(&index);return subtitle_language_model(out,pool,SUBTITLE_ID_BASE+index);
}
/* The Track row finds its starting entry by object, not by value: stock
   language strings are shared objects. Ours are built for each list, so hand
   the row its own entry for the saved track or it stays on the first one. */
static void *subtitle_list_entry(void **rows,int count,void *item)
{
    for(int i=0;rows && item && i<count;i++)
        if(rows[i] && ((int*)rows[i])[4]==((int*)item)[4])return rows[i];
    return item;
}
static void (*original_subtitle_value)(void*,void**);
static void subtitle_value(void *area,void **item)
{
    if(!item || !*item || !subtitle_count()){original_subtitle_value(area,item);return;}
    void *document=*(void**)((uint8_t*)area+288);
    void *line=document?*(void**)((uint8_t*)document+120):NULL;
    void *field=line?*(void**)((uint8_t*)line+332):NULL;
    void *list=field?*(void**)((uint8_t*)field+392):NULL;
    void *entry=*item;
    if(list){
        int (*size)(void*)=*(int(**)(void*))(*(uint8_t**)list+44);
        entry=subtitle_list_entry(*(void***)((uint8_t*)list+44),size(list),*item);
    }
    original_subtitle_value(area,&entry);
}
static int (*original_subtitle_state)(void*),(*original_subtitle_layout)(void*);
static int (*original_subtitle_on)(void*);
static int (*original_subtitle_available)(void*);
static int subtitle_available(void *self){return subtitle_count()?1:original_subtitle_available(self);}

static void *(*original_audio_streams)(void**,void*),*(*original_audio_stream)(void**,void*);
static void *jellyfin_audio_streams(void **out,void *self)
{
    if(!jellyfin_vod_active())return original_audio_streams(out,self);
    char identity[33]={0},path[128];FILE *file=fopen("/run/opente3-vod-active","r");
    if(!file)return original_audio_streams(out,self);
    int ok=fscanf(file,"%32[0-9a-f]",identity);fclose(file);
    if(ok!=1 || strlen(identity)!=32)return original_audio_streams(out,self);
    snprintf(path,sizeof path,"/run/opente3-vod-audio.%s.idl",identity);
    file=fopen(path,"rb");if(!file)return original_audio_streams(out,self);
    unsigned char data[16384];size_t count=fread(data,1,sizeof data,file);fclose(file);
    typedef unsigned (*Unmarshal)(void*,const void*,unsigned long,void**);
    Unmarshal unmarshal=(Unmarshal)firmware_symbol("/lib/libtvbustmk.so","_ZN12TvMarshalTmk14UnmarshalEventEP10TmkMempoolPKvmR3refI14TvIdlStructTmkE");
    void *value=NULL;
    if(!count || !unmarshal || unmarshal(((void**)self)[1],data,count,&value) || !value)
        return original_audio_streams(out,self);
    *out=value;return out;
}
static void *jellyfin_audio_stream(void **out,void *self)
{
    if(!jellyfin_vod_active())return original_audio_stream(out,self);
    void *available=NULL;jellyfin_audio_streams(&available,self);
    if(!available)return original_audio_stream(out,self);
    typedef unsigned (*Pid)(void*);typedef void (*Release)(void*);
    Pid get=(Pid)firmware_symbol("/lib/libmediabusclients.so","_ZN27TvVideoOutputListenerClient11GetAudioPidEv");
    Release release=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    unsigned pid=get?get(self):0;void *chosen=NULL;
    unsigned count=*(uint16_t*)((uint8_t*)available+38);void **rows=*(void***)((uint8_t*)available+32);
    for(unsigned i=0;rows && i<count;i++)if(rows[i]){
        if(!chosen)chosen=rows[i];
        if(*(uint16_t*)((uint8_t*)rows[i]+18)==pid){chosen=rows[i];break;}
    }
    if(chosen)__atomic_add_fetch((uint32_t*)((uint8_t*)chosen+8),1,__ATOMIC_SEQ_CST);
    if(release)release(available);*out=chosen;return out;
}
__attribute__((constructor)) static void install_jellyfin_audio_streams(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    uintptr_t *table=firmware_symbol("/lib/libmediabusclients.so","_ZTV27TvVideoOutputListenerClient");
    void *all=firmware_symbol("/lib/libmediabusclients.so","_ZN27TvVideoOutputListenerClient24GetAvailableAudioStreamsEv");
    void *one=firmware_symbol("/lib/libmediabusclients.so","_ZN27TvVideoOutputListenerClient14GetAudioStreamEv");
    if(!table || !all || !one || table[2+152/4]!=(uintptr_t)all || table[2+160/4]!=(uintptr_t)one)return;
    uintptr_t first=(uintptr_t)(table+2+152/4),last=(uintptr_t)(table+2+160/4),page=sysconf(_SC_PAGESIZE);
    if(mprotect((void*)(first&~(page-1)),(last&~(page-1))-(first&~(page-1))+page,PROT_READ|PROT_WRITE))return;
    original_audio_streams=all;original_audio_stream=one;
    table[2+152/4]=(uintptr_t)jellyfin_audio_streams;table[2+160/4]=(uintptr_t)jellyfin_audio_stream;
    fprintf(stderr,"OPENTE3_JELLYFIN_AUDIO_MENU ready\n");
}
static int subtitle_state(void *self){int index;return subtitle_count()?subtitle_selection(&index):original_subtitle_state(self);}
static int subtitle_on(void *self){int index;return subtitle_count()?subtitle_selection(&index):original_subtitle_on(self);}
static int subtitle_layout(void *self){int count=subtitle_count();return count?(subtitle_stock_description?0:count>1):original_subtitle_layout(self);}
/* The feedback adapter observes only the original, currently dispatched CC
   key; it does not alter decoder audio or sounds for other controls. */
#include "subtitle_feedback.h"
static int (*original_set_subtitle)(void*,unsigned char);
static void refresh_subtitle_description(void *self);
static int set_subtitle(void *self,unsigned char enabled)
{
    int count=subtitle_count(),index;
    if(!count)return original_set_subtitle(self,enabled);
    /* Jellyfin's subtitle renderer owns this VOD choice. The original method
       also sends broadcast caption user-event 42, which has no matching IP
       service and can produce an error sound. Keep its original widgets. */
    subtitle_selection(&index);int chosen=subtitle_choose(enabled,index);
    subtitle_feedback_result(chosen);
    refresh_subtitle_description(self);return 0;
}
static int (*original_subtitle_toggle_option)(void*);
static int subtitle_toggle_option(void *self)
{
    int count=subtitle_count(),index;
    if(!count)return original_subtitle_toggle_option(self);
    /* A one-track item uses OnSelectToggleOption directly, bypassing
       SetSubtitleState and the multitrack panel's ToggleSubtitleState. */
    int enabled=subtitle_selection(&index);int chosen=subtitle_choose(!enabled,index);
    subtitle_feedback_result(chosen);
    if(chosen)refresh_subtitle_description(self);
    return chosen;
}
static int (*original_selected_subtitle)(void*,void*);
static int selected_subtitle(void *self,void *item)
{
    if(item){
        int code=((int*)item)[4],count=subtitle_count();
        for(int i=0;i<count;i++)if(code==SUBTITLE_ID_BASE+subtitle_rows[i].index){
            int index;int enabled=subtitle_selection(&index);
            subtitle_feedback_result(subtitle_choose(enabled,subtitle_rows[i].index));return 0;
        }
    }
    return original_selected_subtitle(self,item);
}
static void *(*original_subtitle_text)(void*,void*);
static void *subtitle_text(void *out,void *self)
{
    if(!subtitle_count())return original_subtitle_text(out,self);
    /* Use the firmware's original strings, formatting and state paragraph.
       Its multitrack branch otherwise leaves that paragraph empty. Keep the
       native track chooser layout for actual selection, not for this text. */
    int previous=subtitle_stock_description;subtitle_stock_description=1;
    void *result=original_subtitle_text(out,self);
    subtitle_stock_description=previous;return result;
}
static void refresh_subtitle_description(void *self)
{
    /* The native multitrack panel caches this paragraph on focus gain.
       Refresh its own text widget when its caption button changes state. */
    void *area=((void**)self)[12],*widget=((void**)self)[4];
    typedef void (*Set)(void*,const void*);typedef void (*Destroy)(void*);
    typedef void (*Dirty)(void*,unsigned char);
    Set set=(Set)dlsym(RTLD_DEFAULT,"_ZN20TvBannerSubtitleArea18SetDescriptionTextERK9TmkString");
    Destroy destroy=(Destroy)firmware_symbol("/lib/libtmk.so","_ZN9TmkStringD1Ev");
    Dirty dirty=(Dirty)dlsym(RTLD_DEFAULT,"_ZN12TvBaseWidget8SetDirtyEb");
    if(area && set && destroy){void *text=NULL;subtitle_text(&text,self);set(area,&text);destroy(&text);}
    /* A single-track item can have no multitrack paragraph container. Its
       original icon/status widget must still invalidate after the choice. */
    if(widget && dirty)dirty(widget,1);
}
__attribute__((constructor)) static void install_jellyfin_subtitles(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    struct {const char *name;uintptr_t address,replacement;void **original;} hooks[]={
        {"_ZNK27TvIconWellClosedCaptionItem29GetAlternateSubtitleLanguagesER3refI24TvNpkAvailableStreamsTmkER11TmkIntArrayI17TvNpkLanguageCodeE",0x15b8618,(uintptr_t)subtitle_languages,(void**)&original_subtitle_languages},
        {"_ZN18TvPresentationUtil21GetLanguageCodeStringEP10TmkMempooll",0x23977d0,(uintptr_t)subtitle_language_model,(void**)&original_language_model},
        {"_ZN18TvPresentationUtil23GetCurrentSubtitleValueEP10TmkMempoolR3refI27TvVideoOutputListenerClientE",0x23a13c4,(uintptr_t)current_subtitle,(void**)&original_current_subtitle},
        {"_ZN20TvBannerSubtitleArea15SetCurrentValueER3refI27TvModelListOfStringsItemIntE",0x15ed804,(uintptr_t)subtitle_value,(void**)&original_subtitle_value},
        {"_ZN27TvIconWellClosedCaptionItem23GetCurrentSubtitleStateEv",0x15b4590,(uintptr_t)subtitle_state,(void**)&original_subtitle_state},
        {"_ZNK27TvIconWellClosedCaptionItem23IsClosedCaptionTurnedOnEv",0x15b4440,(uintptr_t)subtitle_on,(void**)&original_subtitle_on},
        {"_ZNK27TvIconWellClosedCaptionItem24FDisplayMultitrackLayoutEv",0x15b47ac,(uintptr_t)subtitle_layout,(void**)&original_subtitle_layout},
        {"_ZNK27TvIconWellClosedCaptionItem24IsClosedCaptionAvailableEv",0x15b9ddc,(uintptr_t)subtitle_available,(void**)&original_subtitle_available},
        {"_ZN27TvIconWellClosedCaptionItem16SetSubtitleStateEb",0x15bd46c,(uintptr_t)set_subtitle,(void**)&original_set_subtitle},
        {"_ZN27TvIconWellClosedCaptionItem20OnSelectToggleOptionEv",0x15bd068,(uintptr_t)subtitle_toggle_option,(void**)&original_subtitle_toggle_option},
        {"_ZN27TvIconWellClosedCaptionItem23SetUserSelectedSubtitleEP24TvModelListOfStringsItem",0x15b3d78,(uintptr_t)selected_subtitle,(void**)&original_selected_subtitle},
        {"_ZNK27TvIconWellClosedCaptionItem30GetTextForSubtitleAvailabilityEv",0x15ba25c,(uintptr_t)subtitle_text,(void**)&original_subtitle_text}
    };
    for(unsigned i=0;i<sizeof hooks/sizeof *hooks;i++)
        if((uintptr_t)dlsym(RTLD_DEFAULT,hooks[i].name)!=hooks[i].address)return;
    unsigned count=0;
    for(unsigned i=0;i<sizeof hooks/sizeof *hooks;i++){
        *hooks[i].original=(void*)hooks[i].address;count+=redirect_got(hooks[i].address,hooks[i].replacement);
    }
    fprintf(stderr,"OPENTE3_JELLYFIN_SUBTITLE_MENU slots=%u\n",count);
    install_subtitle_feedback();
}
