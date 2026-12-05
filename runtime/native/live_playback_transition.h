/* Original20.7.4d PlayLive/StreamChange boundaries. A request to reattach the
 * current video does not replace it. A mapped native PlayLive instead runs
 * the stock linear operation, and retires the old VOD marker only when that
 * operation publishes its own StreamChange(1), not when its client sends it. */
#include <fcntl.h>
#include <sys/file.h>

#ifndef VOD_GENERATION_PATH
#define VOD_GENERATION_PATH "/run/opente3-vod-active"
#endif
#ifndef VOD_GENERATION_LOCK
#define VOD_GENERATION_LOCK "/run/opente3-vod-generation.lock"
#endif

struct VodGenerationSnapshot {
    int fd;
    dev_t device;
    ino_t inode;
    char identity[33];
};

static int vod_generation_lock(void)
{
    int fd=open(VOD_GENERATION_LOCK,O_CREAT|O_RDWR|O_CLOEXEC|O_NOFOLLOW,0600);
    if(fd<0)return -1;
    if(flock(fd,LOCK_EX)){close(fd);return -1;}
    return fd;
}

static int vod_generation_valid(const char *identity)
{
    return identity && strlen(identity)==32 && strspn(identity,"0123456789abcdef")==32;
}

static int vod_generation_read(struct VodGenerationSnapshot *snapshot)
{
    memset(snapshot,0,sizeof *snapshot);snapshot->fd=-1;
    int fd=open(VOD_GENERATION_PATH,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if(fd<0)return 0;
    struct stat st;char text[35]={0};
    ssize_t n=read(fd,text,sizeof text-1);
    if(fstat(fd,&st) || !S_ISREG(st.st_mode) || n<32 || n>33 ||
       (n==33 && text[32]!='\n')){close(fd);return 0;}
    text[32]=0;
    if(!vod_generation_valid(text)){close(fd);return 0;}
    snapshot->fd=fd;snapshot->device=st.st_dev;snapshot->inode=st.st_ino;
    memcpy(snapshot->identity,text,33);return 1;
}

static void vod_generation_capture(struct VodGenerationSnapshot *snapshot)
{
    memset(snapshot,0,sizeof *snapshot);snapshot->fd=-1;
    int lock=vod_generation_lock();if(lock<0)return;
    vod_generation_read(snapshot);close(lock);
}

static void vod_generation_release(struct VodGenerationSnapshot *snapshot)
{
    if(snapshot->fd>=0)close(snapshot->fd);
    snapshot->fd=-1;
}

static int vod_generation_publish(const char *identity)
{
    if(!vod_generation_valid(identity))return 0;
    int lock=vod_generation_lock();if(lock<0)return 0;
    char path[160];static unsigned serial;
    unsigned ticket=__atomic_add_fetch(&serial,1,__ATOMIC_RELAXED);
    snprintf(path,sizeof path,"%s.%ld.%u.tmp",VOD_GENERATION_PATH,(long)getpid(),ticket);
    int fd=open(path,O_CREAT|O_EXCL|O_WRONLY|O_CLOEXEC|O_NOFOLLOW,0600),ok=0;
    if(fd>=0){
        char text[34];snprintf(text,sizeof text,"%s\n",identity);
        ok=write(fd,text,33)==33;
        if(close(fd))ok=0;
        if(ok)ok=rename(path,VOD_GENERATION_PATH)==0;
        if(!ok)unlink(path);
    }
    close(lock);return ok;
}

static void vod_generation_clear(void)
{
    int lock=vod_generation_lock();if(lock<0)return;
    unlink(VOD_GENERATION_PATH);close(lock);
}

static int vod_generation_retire(const struct VodGenerationSnapshot *captured)
{
    if(captured->fd<0)return 0;
    int lock=vod_generation_lock();if(lock<0)return 0;
    struct VodGenerationSnapshot current;
    int matched=vod_generation_read(&current) &&
        current.device==captured->device && current.inode==captured->inode &&
        !strcmp(current.identity,captured->identity);
    int retired=matched && !unlink(VOD_GENERATION_PATH);
    vod_generation_release(&current);close(lock);return retired;
}

static int vod_generation_still_current(const struct VodGenerationSnapshot *captured)
{
    if(captured->fd<0)return 0;
    int lock=vod_generation_lock();if(lock<0)return 0;
    struct VodGenerationSnapshot current;
    int matched=vod_generation_read(&current) && current.device==captured->device &&
        current.inode==captured->inode && !strcmp(current.identity,captured->identity);
    vod_generation_release(&current);close(lock);return matched;
}

struct LivePlaybackTransition {
    struct VodGenerationSnapshot generation;
    struct LivePlaybackTransition *previous;
    int qualified;
};
static __thread struct LivePlaybackTransition *live_playback_transition;
static void (*original_native_play_live)(void*,void*);
static int (*original_native_stream_change)(void*,int);
static unsigned long (*live_playback_kind)(const void*);

struct LiveOutputTransitionOps {
    int (*authorized)(void);
    int (*mapped)(unsigned,unsigned,char[33]);
    unsigned long (*kind)(const void*);
    void (*get_proxy_output)(void**,void*,void*);
    void (*get_main_output)(void**,void*,int);
    void (*release)(void*);
};
static struct LiveOutputTransitionOps live_output_transition_ops;
static int (*original_native_output_play_live)(void*,void*,void*,int,unsigned char);
static int (*original_native_vod_surrender)(void*);
static void (*original_native_vod_reset)(void*);
static int (*native_vod_controller_match)(void*);

static int native_vod_surrender_at(void *controller,uintptr_t caller)
{
    struct LivePlaybackTransition *scope=live_playback_transition;
    /* Guts::PlayLive1f69b40 calls its surrender helper at1f69b9c. That helper
     * tailcalls SurrenderOutput, retaining returnaddress1f69ba4. The original
     * SurrenderOutput1f83fd8 resets subtype1 IP-VOD but refuses subtype0 URI.
     * Admit our exact authenticated URI to that SAME stock Reset branch. */
    if(caller==0x1f69ba4 && controller && scope && scope->qualified &&
       live_output_transition_ops.authorized && live_output_transition_ops.authorized() &&
       original_native_vod_reset && native_vod_controller_match &&
       native_vod_controller_match(controller) && vod_generation_still_current(&scope->generation)){
        original_native_vod_reset(controller);
        static unsigned traced;
        if(__atomic_fetch_add(&traced,1,__ATOMIC_RELAXED)<8)
            fprintf(stderr,"OPENTE3_NATIVE_VOD_SURRENDER reset=1\n");
        return 0; /* Exact original successful surrender result at1f84050. */
    }
    return original_native_vod_surrender(controller);
}

static int native_vod_surrender(void *controller)
{
    return native_vod_surrender_at(controller,(uintptr_t)__builtin_return_address(0));
}

static void *live_output_pointer(const void *object,size_t offset)
{
    void *value=NULL;memcpy(&value,(const uint8_t*)object+offset,sizeof value);return value;
}

static int native_output_play_live(void *output,void *proxy,void *input,int flags,unsigned char force)
{
    const struct LiveOutputTransitionOps *ops=&live_output_transition_ops;
    struct VodGenerationSnapshot generation;memset(&generation,0,sizeof generation);generation.fd=-1;
    unsigned major=0,minor=0;char identity[33]={0};void *guts=NULL;
    uint32_t reason=0;
    if(proxy)memcpy(&reason,(uint8_t*)proxy+28,4);
    if(output && proxy && input && reason==2 && ops->authorized && ops->authorized() &&
       ops->mapped && ops->kind && ops->get_proxy_output && ops->get_main_output && ops->release){
        /* Original OutputState::PlayLive1ff1544 reads InputState+56 as its
         * owned TuningData, and TuningData+12 as the original NPK channel. */
        void *tuning=live_output_pointer(input,56);
        void *channel=tuning?live_output_pointer(tuning,12):NULL;
        guts=live_output_pointer(proxy,12);
        if(channel && guts && ops->kind(channel)==164000 && *((uint8_t*)channel+56)){
            uint32_t number;memcpy(&number,(uint8_t*)channel+60,4);
            major=number&65535;minor=number>>31?(number>>16)&32767:0;
            if(ops->mapped(major,minor,identity) && vod_generation_valid(identity))
                vod_generation_capture(&generation);
        }
    }
    int result=original_native_output_play_live(output,proxy,input,flags,force);
    if(generation.fd>=0 && ops->authorized() && ops->mapped){
        char current[33]={0};void *associated=NULL,*main_output=NULL;
        if(ops->mapped(major,minor,current) && !strcmp(identity,current)){
            /* Both native getters return owned refs. enum0 in original
             * GetOutputState1f62e58 selects its real MAIN output. */
            ops->get_proxy_output(&associated,guts,proxy);
            ops->get_main_output(&main_output,guts,0);
            uint32_t type=0;if(associated==output && main_output==output)
                memcpy(&type,(uint8_t*)output+64,4);
            if(type==1 && vod_generation_retire(&generation)){
                static unsigned traced;
                if(__atomic_fetch_add(&traced,1,__ATOMIC_RELAXED)<8)
                    fprintf(stderr,"OPENTE3_NATIVE_LINEAR_OUTPUT retired=1\n");
            }
            if(associated)ops->release(associated);
            if(main_output)ops->release(main_output);
        }
    }
    vod_generation_release(&generation);return result;
}

static void native_play_live(void *session,void *request)
{
    struct LivePlaybackTransition scope;
    scope.previous=live_playback_transition;
    scope.qualified=native_live_player_request(request,live_playback_kind);
    memset(&scope.generation,0,sizeof scope.generation);scope.generation.fd=-1;
    if(scope.qualified)vod_generation_capture(&scope.generation);
    live_playback_transition=&scope;
    int previous=live_player_native;live_player_native=scope.qualified;
    static unsigned traced;
    if(__atomic_fetch_add(&traced,1,__ATOMIC_RELAXED)<8)
        fprintf(stderr,"OPENTE3_NATIVE_PLAY_LIVE entered=1 mapped=%d vod=%d\n",
            scope.qualified,scope.generation.fd>=0);
    original_native_play_live(session,request);
    live_player_native=previous;live_playback_transition=scope.previous;
    vod_generation_release(&scope.generation);
}

static int native_stream_change_at(void *controller,int type,uintptr_t caller)
{
    struct LivePlaybackTransition *scope=live_playback_transition;
    int result=original_native_stream_change(controller,type);
    /* Exact original PlayLiveRequest1f940c4 calls StreamChange(1) at1f94120.
     * This is the native logical transition, before asynchronous RF lock;
     * it is not evidence that a frame has already been decoded. */
    if(caller==0x1f94128 && type==1 && scope && scope->qualified &&
       vod_generation_retire(&scope->generation)){
        static unsigned traced;
        if(__atomic_fetch_add(&traced,1,__ATOMIC_RELAXED)<8)
            fprintf(stderr,"OPENTE3_NATIVE_LINEAR_TRANSITION retired=1\n");
    }
    return result;
}

static int native_stream_change(void *controller,int type)
{
    return native_stream_change_at(controller,type,(uintptr_t)__builtin_return_address(0));
}

#ifndef LIVE_PLAYBACK_TRANSITION_FIXTURE
static int live_output_transition_authorized(void)
{
    const char *mode=getenv("OPENTE3_LINUX_USER");
    return mode && !strcmp(mode,"1") && native_live_tuners_enabled() &&
        !access("/run/opente3-jellyfin-live-tv-authorized",F_OK);
}

__attribute__((constructor)) static void install_live_playback_transition(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    const char *play="_ZN20TvVideoPlayerSession14HandlePlayLiveEP14TvIdlStructTmk";
    const char *change="_ZN28TvVmClientPlaybackController12StreamChangeE17TvVideoPlayerType";
    original_native_play_live=dlsym(RTLD_DEFAULT,play);
    original_native_stream_change=dlsym(RTLD_DEFAULT,change);
    live_playback_kind=firmware_symbol("/lib/libtvbustmk.so","_ZNK14TvIdlStructTmk11IdlStructIdEv");
    if((uintptr_t)original_native_play_live!=0x1fc92c0 ||
       (uintptr_t)original_native_stream_change!=0x1f93148 || !live_playback_kind)return;
    unsigned live=redirect_got(0x1fc92c0,(uintptr_t)native_play_live);
    unsigned change_slots=redirect_got(0x1f93148,(uintptr_t)native_stream_change);
    original_native_output_play_live=dlsym(RTLD_DEFAULT,
        "_ZN11OutputState8PlayLiveEP12TvVideoProxyP10InputStateN14TvVideoManager13BookmarkFlagsEb");
    live_output_transition_ops.authorized=live_output_transition_authorized;
    live_output_transition_ops.mapped=channel_identity;live_output_transition_ops.kind=live_playback_kind;
    live_output_transition_ops.get_proxy_output=dlsym(RTLD_DEFAULT,"_ZN11TvVideoGuts21GetOutputStateOfProxyEP12TvVideoProxy");
    live_output_transition_ops.get_main_output=dlsym(RTLD_DEFAULT,"_ZN11TvVideoGuts14GetOutputStateE16TvVideoMgrOutput");
    live_output_transition_ops.release=firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    unsigned output_slots=0;
    if((uintptr_t)original_native_output_play_live==0x1ff1544 &&
       (uintptr_t)live_output_transition_ops.get_proxy_output==0x1f65e5c &&
       (uintptr_t)live_output_transition_ops.get_main_output==0x1f62e58 && live_output_transition_ops.release)
        output_slots=redirect_got(0x1ff1544,(uintptr_t)native_output_play_live);
    original_native_vod_surrender=dlsym(RTLD_DEFAULT,"_ZN28TvVmClientPlaybackController15SurrenderOutputEv");
    original_native_vod_reset=dlsym(RTLD_DEFAULT,"_ZN28TvVmClientPlaybackController5ResetEv");
    native_vod_controller_match=vod_miniplayer_controller;
    unsigned surrender_slots=0;
    if((uintptr_t)original_native_vod_surrender==0x1f83fd8 &&
       (uintptr_t)original_native_vod_reset==0x1f83fac)
        surrender_slots=redirect_got(0x1f83fd8,(uintptr_t)native_vod_surrender);
    fprintf(stderr,"OPENTE3_NATIVE_PLAY_LIVE_HOOK live=%u change=%u output=%u surrender=%u\n",
        live,change_slots,output_slots,surrender_slots);
}
#endif
