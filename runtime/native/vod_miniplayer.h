/* Keep an authenticated Jellyfin URI on the original persistent IP player.
 * Stock ReleaseControl resets URI subtype0; its provisioned IP-VOD subtype1
 * instead detaches the departing listener and allows PlayCurrent to reattach.
 * Use that same ownership handoff only for our exact active VOD generation.
 * No decoder stop/reset, trick-play or presentation method is replaced. */
struct VodMiniplayerOps {
    const char *(*utf8)(const void*);
    int (*active)(void*);
    void (*get_guts)(void**);
    void (*get_controller)(void**,void*);
    void (*release)(void*);
    void (*remove_listener)(void*,void*);
    void (*set_persistent)(void*,unsigned char);
};
static struct VodMiniplayerOps vod_miniplayer_ops;
static int (*original_vod_release_control)(void*,void*);
static int (*original_vod_play_current)(void*,void**);
static void (*original_vod_update_persistent)(void*);

static int vod_miniplayer_generation(char identity[34])
{
    identity[0]=0;
    FILE *file=fopen("/run/opente3-vod-active","r");if(!file)return 0;
    int ok=fscanf(file,"%33s",identity);fclose(file);
    return ok==1 && strlen(identity)==32 && strspn(identity,"0123456789abcdef")==32;
}

static int vod_miniplayer_has_generation(void)
{
    char identity[34]={0};return vod_miniplayer_generation(identity);
}

static int vod_miniplayer_controller(void *controller)
{
    const struct VodMiniplayerOps *ops=&vod_miniplayer_ops;
    if(!controller || !ops->active || !ops->utf8 || !ops->active(controller))return 0;
    const uint8_t *operation=*(void**)((uint8_t*)controller+160);
    int kind=0,subtype=-1;
    if(!operation)return 0;
    memcpy(&kind,operation+12,4);memcpy(&subtype,operation+24,4);
    if(kind!=6 || subtype!=0)return 0; /* Native URI operation only. */
    char identity[34]={0};if(!vod_miniplayer_generation(identity))return 0;
    const char *uri=ops->utf8(operation+28);
    const char prefix[]="ipasset://ffmpeg?url=http%3A%2F%2F10.0.2.2%3A11408%2Fvod%2F";
    const size_t n=sizeof prefix-1;
    return uri && !strncmp(uri,prefix,n) && !strncmp(uri+n,identity,32) &&
           !strncmp(uri+n+32,".ts&",4);
}

static int vod_miniplayer_current(void)
{
    const struct VodMiniplayerOps *ops=&vod_miniplayer_ops;
    if(!ops->get_guts || !ops->get_controller || !ops->release)return 0;
    void *guts=NULL,*controller=NULL;ops->get_guts(&guts);
    if(guts)ops->get_controller(&controller,guts);
    int matches=vod_miniplayer_controller(controller);
    if(controller)ops->release(controller);
    if(guts)ops->release(guts);
    return matches;
}

static int vod_release_control(void *controller,void *owner)
{
    if(controller && owner && owner==*(void**)((uint8_t*)controller+664) &&
       vod_miniplayer_ops.remove_listener && vod_miniplayer_controller(controller)) {
        /* Exact stock persistent branch at 0x1f840dc: remove the listener and
         * its ownership, retaining the shared controller's real decoder.
         * StopPlayback/Reset and replacement streams still use stock code. */
        *(void**)((uint8_t*)controller+664)=NULL;
        vod_miniplayer_ops.remove_listener(controller,owner);
        static unsigned traced;
        if(traced++<8)fprintf(stderr,"OPENTE3_VOD_MINIPLAYER release=preserved\n");
        return 0;
    }
    return original_vod_release_control(controller,owner);
}

static int vod_play_current(void *controller,void **grant)
{
    if(grant && *grant && vod_miniplayer_controller(controller)) {
        /* Stock IP-VOD grant at 0x1f86edc. The native player session still
         * acquires control and publishes its usual output-ready events.
         * Do not reopen the URI, seek, unpause, or replace any subtitle state. */
        uint8_t *event=*grant;int resource;
        memcpy(&resource,(uint8_t*)controller+216,4);
        long long id=resource;int type=6,zero=0;
        memcpy(event+16,&id,8);event[24]=1;memcpy(event+28,&type,4);
        event[32]=1;memcpy(event+36,&zero,4);
        static unsigned traced;
        if(traced++<8)fprintf(stderr,"OPENTE3_VOD_MINIPLAYER current=reattached\n");
        return 0;
    }
    return original_vod_play_current(controller,grant);
}

static void vod_update_persistent(void *data)
{
    if(vod_miniplayer_ops.set_persistent && vod_miniplayer_current()) {
        /* The original navigation action only admits linear listener type1.
         * Set its own model, so its existing one-shot consumption in
         * StopVideo/PlayVideo and explicit stop navigation remain intact. */
        vod_miniplayer_ops.set_persistent(data,1);return;
    }
    original_vod_update_persistent(data);
}

static int vod_miniplayer_banner_select(void *self,int (*select)(void*),void (*display)(void*))
{
    int before,after,type;
    memcpy(&before,(uint8_t*)self+600,4);
    const int handled=select(self);
    memcpy(&after,(uint8_t*)self+600,4);
    memcpy(&type,(uint8_t*)self+820,4);
    /* ShowGuideMode(0x156b810) sets mode7. An Info/CC icon select is mode2,
     * and must not redisplay/reset the whole banner after its native action. */
    if(handled && type!=2 && before!=7 && after==7 && display) {
        display(self);
        static unsigned traced;
        if(traced++<6)fprintf(stderr,"OPENTE3_MINIGUIDE_PLAYBACK_DISPLAY type=%d\n",type);
    }
    return handled;
}

__attribute__((constructor)) static void install_vod_miniplayer(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    struct {const char *name;uintptr_t address;void **method;} required[]={
        {"_ZN28TvVmClientPlaybackController14ReleaseControlEP20TmkListenerInterfaceI27TvVmPlaybackControllerEventE",0x1f84058,(void**)&original_vod_release_control},
        {"_ZN28TvVmClientPlaybackController17HandlePlayCurrentE3refI31TvVideoPlayerResourceGrantedTmkE",0x1f86e80,(void**)&original_vod_play_current},
        {"_ZN28TvVideoPersistentStorageData28UpdatePersistentVideoSessionEv",0xf1220c,(void**)&original_vod_update_persistent},
        {"_ZN22TvVmPlaybackController9FIsActiveEv",0x1fab1c4,(void**)&vod_miniplayer_ops.active},
        {"_ZN11TvVideoGuts3GetEv",0x1f7dd5c,(void**)&vod_miniplayer_ops.get_guts},
        {"_ZN11TvVideoGuts21GetPlaybackControllerEv",0x1f62400,(void**)&vod_miniplayer_ops.get_controller},
        {"_ZN22TvVmPlaybackController22RemovePlaybackListenerEP20TmkListenerInterfaceI27TvVmPlaybackControllerEventE",0x1fab194,(void**)&vod_miniplayer_ops.remove_listener},
        {"_ZN28TvVideoPersistentStorageData25SetPersistentVideoSessionEb",0xf121f0,(void**)&vod_miniplayer_ops.set_persistent}
    };
    for(unsigned i=0;i<sizeof required/sizeof *required;i++)
        if((uintptr_t)dlsym(RTLD_DEFAULT,required[i].name)!=required[i].address)return;
    vod_miniplayer_ops.utf8=firmware_symbol("/lib/libtmk.so","_ZNK9TmkString4Utf8Ev");
    vod_miniplayer_ops.release=firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    if(!vod_miniplayer_ops.utf8 || !vod_miniplayer_ops.release)return;
    for(unsigned i=0;i<sizeof required/sizeof *required;i++)*required[i].method=(void*)required[i].address;
    unsigned release=redirect_got(0x1f84058,(uintptr_t)vod_release_control);
    unsigned current=redirect_got(0x1f86e80,(uintptr_t)vod_play_current);
    unsigned update=redirect_got(0xf1220c,(uintptr_t)vod_update_persistent);
    update+=redirect_section(0xf1220c,(uintptr_t)vod_update_persistent,".data.rel.ro");
    fprintf(stderr,"OPENTE3_VOD_MINIPLAYER_HOOK release=%u current=%u navigation=%u\n",release,current,update);
}
