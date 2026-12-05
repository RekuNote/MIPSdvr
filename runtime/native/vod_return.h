/* Premiere20.7.4d: WINDOW (key53) restores video through EXIT (key54), whose
 * native teleport action sends global:exit. The stock
 * SetLiveTvArgumentExit always selects WatchLive, even while our retained
 * URI is visible in a menu. Reuse the genuine WatchVod entry arguments in
 * this one action; the original VideoController FSM selects its own screen.
 * Explicit Live TV uses SetLiveTvArgumentTeleport and is left unchanged. */
struct VodReturnOps {
    unsigned long (*kind)(const void*);
    int (*identity)(char[34]);
    void (*retain)(void*);
    void (*release)(void*);
    void (*set)(void*,void*);
};
static struct VodReturnOps vod_return_ops;
static void (*original_vod_return_exit)(void*);
static void *vod_return_arguments;
static char vod_return_identity[34];

static void *vod_return_pointer(const void *self,unsigned offset)
{
    void *value=NULL;if(self)memcpy(&value,(const uint8_t*)self+offset,sizeof value);
    return value;
}

static void vod_return_clear(void)
{
    void *old=vod_return_arguments;vod_return_arguments=NULL;
    vod_return_identity[0]=0;
    if(old && vod_return_ops.release)vod_return_ops.release(old);
}

static void vod_return_capture(void *screen)
{
    const struct VodReturnOps *ops=&vod_return_ops;
    char identity[34]={0};void *arguments=vod_return_pointer(screen,316);
    if(!ops->kind || !ops->identity || !ops->retain || !ops->release ||
       !arguments || ops->kind(arguments)!=172167 || !ops->identity(identity)) {
        vod_return_clear();return;
    }
    /* The marker is an item ID, not a unique playback generation. A fresh
     * ready event replaces the arguments even when the item ID is the same. */
    ops->retain(arguments);
    vod_return_clear();vod_return_arguments=arguments;
    memcpy(vod_return_identity,identity,sizeof vod_return_identity);
    static unsigned traced;
    if(traced++<8)fprintf(stderr,"OPENTE3_VOD_WINDOW_ARGUMENTS captured=1\n");
}

static void vod_return_exit(void *data)
{
    const struct VodReturnOps *ops=&vod_return_ops;
    char identity[34]={0};void *model=vod_return_pointer(data,132);
    if(model && vod_return_arguments && ops->kind && ops->identity && ops->set &&
       ops->identity(identity) && !strcmp(identity,vod_return_identity) &&
       ops->kind(vod_return_arguments)==172167) {
        /* Original call at0x16ded78..84: a0=model, a1=IDL. Set is static,
         * not a C++ instance method taking a third expression argument. */
        ops->set(model,vod_return_arguments);
        static unsigned traced;
        if(traced++<8)fprintf(stderr,"OPENTE3_VOD_WINDOW_RETURN native_arguments=1\n");
        return;
    }
    if(!ops->identity || !ops->identity(identity) ||
       strcmp(identity,vod_return_identity))vod_return_clear();
    original_vod_return_exit(data);
}

static void vod_return_retain(void *value)
{
    if(value)__sync_add_and_fetch((uint32_t*)value+2,1);
}

__attribute__((constructor)) static void install_vod_return(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    const char exit_name[]="_ZN19TvAtlasTeleportData21SetLiveTvArgumentExitEv";
    const char set_name[]="_ZN19TvModelCoreTemplateI14TvIdlStructTmkE3SetEP17TvModelExpressionPS0_";
    if((uintptr_t)dlsym(RTLD_DEFAULT,exit_name)!=0x16decf8 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,set_name)!=0xe4c130)return;
    vod_return_ops.kind=firmware_symbol("/lib/libtvbustmk.so","_ZNK14TvIdlStructTmk11IdlStructIdEv");
    vod_return_ops.release=firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    if(!vod_return_ops.kind || !vod_return_ops.release)return;
    vod_return_ops.identity=vod_miniplayer_generation;
    vod_return_ops.retain=vod_return_retain;
    vod_return_ops.set=(void(*)(void*,void*))0xe4c130;
    original_vod_return_exit=(void(*)(void*))0x16decf8;
    unsigned slots=redirect_got(0x16decf8,(uintptr_t)vod_return_exit);
    slots+=redirect_section(0x16decf8,(uintptr_t)vod_return_exit,".data.rel.ro");
    fprintf(stderr,"OPENTE3_VOD_WINDOW_HOOK exit=%u\n",slots);
}
