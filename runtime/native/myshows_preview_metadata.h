/* Original preview model binding; no recording/folder identity or navigation
 * changes. Included after the existing thumbnail presentation adapters. */
#include "myshows_summary.h"
static int (*nmd_start)(void *,void **);
static void (*nmd_completed)(void **,void *);
static void (*nmd_group_populate)(void **,void *);
static struct PreviewText *(*nmd_caption_set)(struct PreviewText *,void *,struct PreviewText *);
static __thread const char *nmd_genre_caption;
static int nmd_read_folder_facts(void *,unsigned *,int *,char [2048]);
static void nmd_folder_text(void *,void *);
static struct PreviewText *nmd_set_genre_caption(struct PreviewText *out,void *self,struct PreviewText *value)
{
    if(nmd_genre_caption){
        struct PreviewText supplied={0};make_text(&supplied,nmd_genre_caption);
        return nmd_caption_set(out,self,&supplied);
    }
    return nmd_caption_set(out,self,value);
}
static void *(*nmd_create)(void **,void *,void **);
static void *(*nmd_logo_url)(struct PreviewText *,void *,int,struct PreviewText *);
static void *nmd_local_logo(struct PreviewText *out,void *self,int index,struct PreviewText *host)
{
    char path[96],url[112];
    if(index>0 && index<=99999){
        snprintf(path,sizeof path,"/.opente3/logos/%d.png",index);
        if(access(path,R_OK)==0){
            snprintf(url,sizeof url,"http://10.0.2.2:11405/channel-logo/%d.png",index);
            make_text(out,url);
            static unsigned shown;
            if(shown++<8)fprintf(stderr,"OPENTE3_NATIVE_PREVIEW_LOCAL_LOGO index=%d\n",index);
            return out;
        }
    }
    return nmd_logo_url(out,self,index,host);
}
static uintptr_t nmd_method(void *p,unsigned offset)
{return p?*(uintptr_t *)(*(uintptr_t *)p+offset):0;}
static void *nmd_field(void *item,unsigned key)
{
    void *data=item?((void **)item)[5]:NULL,*value=NULL;
    if(data)((void (*)(void **,void *,unsigned))nmd_method(data,156))(&value,data,key);
    return value;
}
static void *nmd_recording_from_msi(void *msi)
{
    void *related=preview_real(nmd_field(msi,1424));
    void *recording=preview_cast(related,"_ZTIN3com4tivo4core4trio13Recording_objE");
    if(!recording){
        void *rfi=preview_cast(related,"_ZTIN3com4tivo4core4trio23RecordingFolderItem_objE");
        recording=preview_cast(preview_real(nmd_field(rfi,1742)),
            "_ZTIN3com4tivo4core4trio13Recording_objE");
    }
    return recording;
}
static void nmd_bind(void *model)
{
    if(!model)return;
    void *recording=((void **)model)[14];
    if(recording){
        /* An asynchronous original query may already have populated the
         * recording. Preserve it, but remove the title-only WishList image
         * override once; repeated completions must not invalidate caches. */
        if(!((void **)model)[40])return;
        void *folder=nmd_field(((void **)model)[39],1422);
        if(!folder || !((int (*)(void **))0x6a48d4)(&folder))return;
    }else{
        recording=nmd_recording_from_msi(((void **)model)[39]);
        if(recording)((void **)model)[22]=NULL;
    }
    if(recording){
        /* Original mRecording and cached preview-image fields, verified from
         * get_description/get_previewImageInfo. Original __Mark retains both.
         * The recording is also rooted by the supplied MyShowsItem relation. */
        ((void **)model)[14]=recording;
        ((void **)model)[23]=NULL;
        /* WishList startMyShows constructs a title-only collection in slot40.
         * Its image takes precedence over the real recording's provider art. */
        ((void **)model)[40]=NULL;
        static unsigned count;
        if(count++<12)fprintf(stderr,"OPENTE3_NATIVE_PREVIEW_RECORDING_BOUND\n");
    }
}
static void *nmd_create_preview(void **out,void *self,void **arguments)
{
    void *args=arguments?preview_cast(preview_real(*arguments),
        "_ZTIN3com4tivo6applib11previewpane27MdoPreviewPaneArguments_objE"):NULL;
    void *raw=NULL;
    if(args)((void (*)(void **,void *))0x2e5b1d4)(&raw,args);
    void *msi=preview_cast(preview_real(raw),"_ZTIN3com4tivo4core4trio15MyShowsItem_objE");
    void *folder=nmd_field(msi,1422);
    void *recording=nmd_recording_from_msi(msi);
    if(recording && folder && ((int (*)(void **))0x6a48d4)(&folder)){
        /* Select the original folder card only. The recording list,
         * WishList attribute, folder IDs and its navigation stay untouched. */
        static unsigned count;
        if(count++<8)fprintf(stderr,"OPENTE3_NATIVE_PREVIEW_FOLDER_STYLE\n");
        /* Preserve the original MyShowsItem argument and its ready signal.
         * Substituting a child Recording leaves this folder factory waiting
         * for a model callback and produces an empty preview. Bind its real
         * recording after the native start instead. */
        return ((void *(*)(void **,void *,void **))0x2c84200)(out,self,arguments);
    }
    return nmd_create(out,self,arguments);
}
static int nmd_start_with_metadata(void *model,void **arguments)
{
    int result=nmd_start(model,arguments);
    if(result)nmd_bind(model);
    return result;
}
static void *nmd_model(void *self)
{
    void *raw=NULL;
    ((void (*)(void **,void *))0x2d7580c)(&raw,self);
    return preview_cast(preview_real(raw),
        "_ZTIN3com4tivo6applib11previewpane32PreviewPaneRecordingModelNew_objE");
}
static void nmd_populate_group_with_metadata(void **out,void *self)
{
    /* WishList readiness can fire synchronously inside startMyShows. Bind
     * before the original populator selects its image, rather than after
     * notifyCompleted has already painted a generic collection image. */
    void *model=nmd_model(self);nmd_bind(model);
    unsigned count=0;int hd=-1;char genres[2048];
    const char *previous=nmd_genre_caption;
    nmd_genre_caption=nmd_read_folder_facts(model,&count,&hd,genres) && genres[0]?genres:NULL;
    nmd_group_populate(out,self);
    nmd_genre_caption=previous;
    /* Reused native preview models populate directly when returning from
     * episodes; they do not always emit a new completion callback. */
    nmd_folder_text(self,model);
}
static int nmd_read_folder_facts(void *model,unsigned *count,int *hd,char genres[2048])
{
    void *msi=model?((void **)model)[39]:NULL,*folder=nmd_field(msi,1422);
    if(!folder || !((int (*)(void **))0x6a48d4)(&folder))return 0;
    void *identity=nmd_field(msi,484);struct PreviewText name={0};
    if(!identity)return 0;
    ((void (*)(struct PreviewText *,void **))0x3385c54)(&name,&identity);
    if(name.length<=8 || name.length>32 || !name.data || memcmp(name.data,"tivo:cl.",8))return 0;
    for(int i=8;i<name.length;i++)if(name.data[i]<'0' || name.data[i]>'9')return 0;
    char path[128];snprintf(path,sizeof path,"/.opente3/myshows-previews/%.*s.txt",name.length-8,name.data+8);
    FILE *file=fopen(path,"r");if(!file)return 0;
    char head[64];
    int valid=fgets(head,sizeof head,file) && sscanf(head,"%u %d",count,hd)==2 && *count<=512 && *hd>=-1 && *hd<=(int)*count;
    if(!fgets(genres,2048,file))genres[0]=0;
    fclose(file);
    if(!valid)return 0;
    genres[strcspn(genres,"\r\n")]=0;
    return 1;
}
static void nmd_folder_text(void *self,void *model)
{
    unsigned count=0;int hd=-1;char genres[2048]={0};
    int facts=nmd_read_folder_facts(model,&count,&hd,genres);
    struct NmdCounts counts={0,0,-1};int split=0;
    void *msi=model?((void **)model)[39]:NULL,*identity=nmd_field(msi,484);
    struct PreviewText name={0};
    if(identity)((void (*)(struct PreviewText *,void **))0x3385c54)(&name,&identity);
    unsigned number=0;
    if(name.length>0 && nmd_summary_identity(name.data,(size_t)name.length,&number)){
        void *flag=nmd_field(msi,1422);
        int folder=flag && ((int (*)(void **))0x6a48d4)(&flag);
        char path[128];snprintf(path,sizeof path,"/.opente3/myshows-previews/%u.counts",number);
        FILE *file=fopen(path,"r");split=nmd_select_counts(file,&counts,time(NULL),number,folder);
        if(file)fclose(file);
    }
    if(!facts && !split)return;
    void *raw=NULL;
    ((void (*)(void **,void *))0x2d74864)(&raw,self);
    void *view=preview_cast(preview_real(raw),"_ZTIN3com4tivo6applib11previewpane23PreviewPaneViewBase_objE");
    if(!view)return;
    static const uintptr_t setters[]={0x2e457d4,0x2e456f8};
    const char *kind="_ZTIN3com4tivo4iris9framework17TextComponent_objE";
    char total[128];
    if(split)nmd_format_counts(total,sizeof total,&counts);
    else if(hd<0)snprintf(total,sizeof total,"%u episode%s",count,count==1?"":"s");
    else snprintf(total,sizeof total,"%u episode%s (%d HD)",count,count==1?"":"s",hd);
    /* Genres use the original inside-image caption1Text setter, scoped to
     * the SeriesGroup populator. Only the count belongs in the body below. */
    for(unsigned i=0;i<2;i++){
        void *component=preview_cast(preview_real(((void **)view)[45+i]),kind);
        if(component){
            struct PreviewText text={0},unused={0};make_text(&text,nmd_summary_body(i,total));
            ((void (*)(struct PreviewText *,void *,struct PreviewText *))setters[i])(&unused,view,&text);
        }
    }
    static unsigned vod_seen;
    if(number>=0x20000000u && number<0x40000000u && split && vod_seen++<32)
        fprintf(stderr,"OPENTE3_NATIVE_VOD_SUMMARY item=%u available=%d\n",number,counts.available);
    static unsigned seen;
    if(seen++<8)fprintf(stderr,"OPENTE3_NATIVE_FOLDER_FACTS count=%u hd=%d genres=%u\n",count,hd,(unsigned)strlen(genres));
}
static void nmd_complete_with_metadata(void **out,void *self)
{
    void *model=nmd_model(self);
    static unsigned completed;
    if(completed++<12)fprintf(stderr,"OPENTE3_NATIVE_PREVIEW_COMPLETED model=%d\n",model!=NULL);
    nmd_bind(model);
    nmd_completed(out,self);
    nmd_folder_text(self,model);
}
__attribute__((constructor)) static void install_native_preview_metadata(void)
{
    if(!getenv("OPENTE3_LINUX_USER") || !make_text)return;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib11previewpane32PreviewPaneRecordingModelNew_obj12startMyShowsEN2hx9ObjectPtrINS2_27MdoPreviewPaneArguments_objEEE")!=0x2d6f894 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib11previewpane32PreviewPaneRecordingModelNew_obj15get_descriptionEv")!=0x2d6f1b0)return;
    uintptr_t slots[]={0x45412e0,0x4a13e54,0x4a1756c,0x4a97b04,0x4aebe68,0x4afb168};
    for(unsigned i=0;i<6;i++)if(*(uintptr_t *)slots[i]!=0x2d6f894)return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    for(unsigned i=0;i<6;i++)
        if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    nmd_start=(void *)0x2d6f894;
    for(unsigned i=0;i<6;i++)*(uintptr_t *)slots[i]=(uintptr_t)nmd_start_with_metadata;
    /* Chain the existing original-style completion adapter. */
    if(!mprotect((void *)(0x4a0aa40&~(page-1)),page,PROT_READ|PROT_WRITE)){
        nmd_completed=(void *)*(uintptr_t *)0x4a0aa40;
        *(uintptr_t *)0x4a0aa40=(uintptr_t)nmd_complete_with_metadata;
    }
    if(*(uintptr_t *)0x4a0aa54==0x2c8cec4 &&
       !mprotect((void *)(0x4a0aa54&~(page-1)),page,PROT_READ|PROT_WRITE)){
        nmd_group_populate=(void *)0x2c8cec4;
        *(uintptr_t *)0x4a0aa54=(uintptr_t)nmd_populate_group_with_metadata;
    }
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib11previewpane25PreviewPaneHeaderData_obj5__newEv")==0x2db4cc4 &&
       *(uintptr_t *)0x4a1c58c==0x2db433c &&
       !mprotect((void *)(0x4a1c58c&~(page-1)),page,PROT_READ|PROT_WRITE)){
        nmd_caption_set=(void *)0x2db433c;
        *(uintptr_t *)0x4a1c58c=(uintptr_t)nmd_set_genre_caption;
    }
    /* TypeAnalyzer.doCreatePreviewPane: the WishList card otherwise uses a
     * separate themed-folder model with a fixed star and no synopsis. */
    uintptr_t factory_slots[]={0x451ab20,0x4a0a848};
    if(*(uintptr_t *)factory_slots[0]==0x2c86ef0 && *(uintptr_t *)factory_slots[1]==0x2c86ef0){
        nmd_create=(void *)0x2c86ef0;
        for(unsigned i=0;i<2;i++)
            if(!mprotect((void *)(factory_slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))
                *(uintptr_t *)factory_slots[i]=(uintptr_t)nmd_create_preview;
    }
    /* The original Haxe source-logo widget otherwise asks TiVo's localhost
     * HTTP store. Preserve the widget and use the working host artwork
     * transport for an existing local image. */
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib11previewpane23PreviewPaneViewBase_obj24get_channelLogoUrlFormatEv")==0x2e3f7e4 &&
       *(uintptr_t *)0x4a0ea58==0x2ce8080 &&
       !mprotect((void *)(0x4a0ea58&~(page-1)),page,PROT_READ|PROT_WRITE)){
        nmd_logo_url=(void *)0x2ce8080;
        *(uintptr_t *)0x4a0ea58=(uintptr_t)nmd_local_logo;
    }
    fprintf(stderr,"OPENTE3_NATIVE_PREVIEW_METADATA_READY slots=6\n");
}
