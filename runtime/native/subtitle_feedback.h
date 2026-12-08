/* Keep the original Info/CC widgets and event feedback for Jellyfin VOD.
 * The stock WatchVod SELECT preamble rejects an unavailable TiVo VOD action
 * before the banner receives the same key. A real selected CC control is a
 * banner action instead: use the original playback-screen dispatcher. */
struct SubtitleFeedbackOps {
    int (*key_code)(const void*);
    void (*selected_item)(void**,void*);
    void (*release)(void*);
    void (*consume)(void*,int);
    void (*vod_dispatch)(void*,void*);
    void (*playback_dispatch)(void*,void*);
    int (*caption_select)(void*);
    int (*tracks)(void);
    int (*area_in_focus)(void*);
    const void *banner_vtable,*caption_vtable;
};
static struct SubtitleFeedbackOps subtitle_feedback_ops;
static __thread void *subtitle_feedback_key;
static __thread int subtitle_feedback_attempt;

static void subtitle_feedback_result(int succeeded)
{
    if(!subtitle_feedback_key)return;
    subtitle_feedback_attempt=succeeded?1:-1;
    int status;memcpy(&status,(uint8_t*)subtitle_feedback_key+16,4);
    if(status || !subtitle_feedback_ops.consume)return;
    /* TvIconWell::OnSelect already plays the original Select sound. Status3
     * is the firmware's handled/already-sounded path (also used by its own
     * playback dispatcher); status2 keeps genuine failures audible. Consume
     * propagates to the originating event; writing its status would not. */
    subtitle_feedback_ops.consume(subtitle_feedback_key,succeeded?3:2);
}

static int subtitle_feedback_caption_select(void *self)
{
    int available=subtitle_feedback_key && subtitle_feedback_ops.tracks &&
        subtitle_feedback_ops.tracks()>0;
    int handled=subtitle_feedback_ops.caption_select(self);
    /* The banner sees SELECT before the focused control does. With the track
     * panel focused, this same key still has to reach its "Turn Closed
     * Captioning ON/OFF" button or track row, which consume it themselves.
     * Consuming it here left that button dead. */
    void *area;memcpy(&area,(uint8_t*)self+48,sizeof area);
    if(area && subtitle_feedback_ops.area_in_focus &&
       subtitle_feedback_ops.area_in_focus(area))return handled;
    /* An actual write callback records its own success/failure above. */
    if(available && !subtitle_feedback_attempt && handled)
        subtitle_feedback_result(1);
    return handled;
}

static int subtitle_feedback_focused(void *screen,void *key)
{
    const struct SubtitleFeedbackOps *ops=&subtitle_feedback_ops;
    if(!screen || !key || !ops->key_code || !ops->selected_item || !ops->release ||
       !ops->consume || !ops->tracks || !ops->banner_vtable || !ops->caption_vtable)
        return 0;
    int type,status;memcpy(&type,(uint8_t*)key+8,4);memcpy(&status,(uint8_t*)key+16,4);
    if(type || status || ops->key_code(key)!=4 || ops->tracks()<=0)return 0;
    /* CreateBannerWidget stores the native banner at screen+532. The
     * separate screen+588 widget is TvOsdMessageControl, not the Info banner. */
    void *banner;memcpy(&banner,(uint8_t*)screen+532,sizeof banner);
    if(!banner || *(void**)banner!=ops->banner_vtable || !((uint8_t*)banner)[528])return 0;
    int mode;memcpy(&mode,(uint8_t*)banner+600,4);
    if(mode!=2 && mode!=3)return 0;
    void *well;memcpy(&well,(uint8_t*)banner+972,sizeof well);
    if(!well)return 0;
    void *item=NULL;ops->selected_item(&item,well);
    int caption=item && *(void**)item==ops->caption_vtable;
    if(item)ops->release(item);
    return caption;
}

static void subtitle_feedback_dispatch(void *screen,void *key)
{
    const struct SubtitleFeedbackOps *ops=&subtitle_feedback_ops;
    if(!ops->playback_dispatch || !subtitle_feedback_focused(screen,key)) {
        ops->vod_dispatch(screen,key);return;
    }
    void *previous_key=subtitle_feedback_key;
    int previous_attempt=subtitle_feedback_attempt;
    subtitle_feedback_key=key;subtitle_feedback_attempt=0;
    ops->playback_dispatch(screen,key);
    subtitle_feedback_key=previous_key;subtitle_feedback_attempt=previous_attempt;
}

static void install_subtitle_feedback(void)
{
    struct {const char *name;uintptr_t address;void **method;} methods[]={
        {"_ZNK10SiKeyEvent10GetKeyCodeEv",0x249aeb0,(void**)&subtitle_feedback_ops.key_code},
        {"_ZN10TvIconWell15GetSelectedItemEv",0x15b0e74,(void**)&subtitle_feedback_ops.selected_item},
        {"_ZN10TvWatchVod16DispatchKeyEventEP10SiKeyEvent",0xe691f8,(void**)&subtitle_feedback_ops.vod_dispatch},
        {"_ZN21TvVideoPlaybackScreen16DispatchKeyEventEP10SiKeyEvent",0x1530668,(void**)&subtitle_feedback_ops.playback_dispatch},
        {"_ZN27TvIconWellClosedCaptionItem8OnSelectEv",0x15bd378,(void**)&subtitle_feedback_ops.caption_select},
        {"_ZN20TvBannerSubtitleArea9IsInFocusEv",0x15ed310,(void**)&subtitle_feedback_ops.area_in_focus}
    };
    for(unsigned i=0;i<sizeof methods/sizeof *methods;i++) {
        if((uintptr_t)dlsym(RTLD_DEFAULT,methods[i].name)!=methods[i].address)return;
        *methods[i].method=(void*)methods[i].address;
    }
    uintptr_t *banner=dlsym(RTLD_DEFAULT,"_ZTV17TvBannerControlHd");
    uintptr_t *caption=dlsym(RTLD_DEFAULT,"_ZTV27TvIconWellClosedCaptionItem");
    if((uintptr_t)banner!=0x2da7068 || (uintptr_t)caption!=0x2da9140 ||
       caption[2+68/4]!=0x15bd378)return;
    subtitle_feedback_ops.consume=firmware_symbol("/lib/libtmk.so","_ZN8TmkEvent7ConsumeENS_6StatusE");
    subtitle_feedback_ops.release=firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    if(!subtitle_feedback_ops.consume || !subtitle_feedback_ops.release)return;
    subtitle_feedback_ops.tracks=subtitle_count;
    subtitle_feedback_ops.banner_vtable=banner+2;subtitle_feedback_ops.caption_vtable=caption+2;
    unsigned select=redirect_got(0x15bd378,(uintptr_t)subtitle_feedback_caption_select);
    select+=redirect_section(0x15bd378,(uintptr_t)subtitle_feedback_caption_select,".data.rel.ro");
    /* Install the alternate dispatcher only after its CC callback is armed. */
    if(!select)return;
    unsigned dispatch=redirect_got(0xe691f8,(uintptr_t)subtitle_feedback_dispatch);
    dispatch+=redirect_section(0xe691f8,(uintptr_t)subtitle_feedback_dispatch,".data.rel.ro");
    fprintf(stderr,"OPENTE3_JELLYFIN_SUBTITLE_FEEDBACK dispatch=%u select=%u\n",dispatch,select);
}
