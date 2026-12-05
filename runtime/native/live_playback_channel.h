/* Bind the original PlayLive(NULL) request to the already selected genuine
 * NPK channel. The real PlayLiveChannel action uses this same owned ref at+20.
 * DeepCopy preserves every other request field and the caller's async object. */
#include <fcntl.h>
#ifndef NATIVE_LIVE_CHANNEL_DIRECTORY
#define NATIVE_LIVE_CHANNEL_DIRECTORY "/run/opente3-channel-defs"
#endif

struct NativeLiveChannelOps {
    int (*authorized)(void);
    int (*mapped)(unsigned,unsigned,char[33]);
    unsigned long (*kind)(const void*);
    unsigned (*unmarshal)(void*,const void*,unsigned long,void**);
    unsigned (*copy)(void*,const void*,void**);
    void (*release)(void*);
};
static struct NativeLiveChannelOps native_live_channel_ops;

static void *native_live_channel_pointer(const void *object,size_t offset)
{
    void *value=NULL;memcpy(&value,(const uint8_t*)object+offset,sizeof value);return value;
}

static int native_live_channel_mapped(unsigned major,unsigned minor,const char identity[33])
{
    char current[33]={0};
    return native_live_channel_ops.authorized && native_live_channel_ops.authorized() &&
        native_live_channel_ops.mapped && native_live_channel_ops.mapped(major,minor,current) &&
        vod_generation_valid(identity) && !strcmp(current,identity);
}

static int native_live_channel_unchanged(unsigned major,unsigned minor,const struct stat *snapshot)
{
    char path[160];struct stat current;
    snprintf(path,sizeof path,"%s/%u.%u.idl",NATIVE_LIVE_CHANNEL_DIRECTORY,major,minor);
    /* The original guest libc exports the already-used open/fstat ABI, but
     * not modern lstat. NOFOLLOW preserves the symlink guard without it. */
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);if(fd<0)return 0;
    int unchanged=!fstat(fd,&current) && S_ISREG(current.st_mode) &&
        current.st_dev==snapshot->st_dev && current.st_ino==snapshot->st_ino &&
        current.st_size==snapshot->st_size && current.st_mtim.tv_sec==snapshot->st_mtim.tv_sec &&
        current.st_mtim.tv_nsec==snapshot->st_mtim.tv_nsec;
    close(fd);return unchanged;
}

static void *native_live_channel_load(void *pool,unsigned major,unsigned minor,struct stat *snapshot)
{
    const struct NativeLiveChannelOps *ops=&native_live_channel_ops;
    if(!ops->kind || !ops->unmarshal || !ops->release)return NULL;
    char path[160];snprintf(path,sizeof path,"%s/%u.%u.idl",NATIVE_LIVE_CHANNEL_DIRECTORY,major,minor);
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);if(fd<0)return NULL;
    struct stat before,after;unsigned char raw[4097];
    if(fstat(fd,&before) || !S_ISREG(before.st_mode) || before.st_size<12 || before.st_size>4096){close(fd);return NULL;}
    ssize_t size=read(fd,raw,sizeof raw);
    int same=!fstat(fd,&after) && before.st_dev==after.st_dev && before.st_ino==after.st_ino &&
        before.st_size==after.st_size && before.st_mtim.tv_sec==after.st_mtim.tv_sec &&
        before.st_mtim.tv_nsec==after.st_mtim.tv_nsec;
    close(fd);
    if(!same || size!=before.st_size)return NULL;
    void *channel=NULL;
    if(ops->unmarshal(pool,raw,(unsigned long)size,&channel) || !channel || ops->kind(channel)!=164000){
        if(channel)ops->release(channel);
        return NULL;
    }
    uint32_t number;memcpy(&number,(uint8_t*)channel+60,4);
    unsigned actual_major=number&65535,actual_minor=number>>31?(number>>16)&32767:0;
    if(!*((uint8_t*)channel+56) || actual_major!=major || actual_minor!=minor ||
       !native_live_channel_unchanged(major,minor,&before)){ops->release(channel);return NULL;}
    *snapshot=before;
    return channel;
}

static void *native_null_live_request(void *client,void *request,unsigned major,unsigned minor,const char identity[33])
{
    const struct NativeLiveChannelOps *ops=&native_live_channel_ops;
    if(!client || !request || !ops->copy || !ops->release || !ops->kind ||
       ops->kind(request)!=0x17011 || native_live_channel_pointer(request,20) ||
       !native_live_channel_mapped(major,minor,identity))return NULL;
    void *pool=native_live_channel_pointer(client,4);
    struct stat snapshot;
    void *channel=native_live_channel_load(pool,major,minor,&snapshot);if(!channel)return NULL;
    void *copy=NULL;
    unsigned status=ops->copy(pool,request,&copy);
    if(status || !copy || copy==request || ops->kind(copy)!=0x17011 ||
       native_live_channel_pointer(copy,20) || !native_live_channel_mapped(major,minor,identity) ||
       !native_live_channel_unchanged(major,minor,&snapshot)){
        if(copy && copy!=request)ops->release(copy);
        ops->release(channel);return NULL;
    }
    /* Transfer the native decoder's one owned channel ref into its cloned
     * request. Its normal IDL destructor owns/relinquishes that ref. */
    memcpy((uint8_t*)copy+20,&channel,sizeof channel);
    static unsigned traced;
    if(__atomic_fetch_add(&traced,1,__ATOMIC_RELAXED)<8)
        fprintf(stderr,"OPENTE3_NATIVE_PLAY_LIVE_CHANNEL bound=1\n");
    return copy;
}

static int native_live_channel_authorized(void)
{
    const char *mode=getenv("OPENTE3_LINUX_USER");
    return mode && !strcmp(mode,"1") && native_live_tuners_enabled() &&
        !access("/run/opente3-jellyfin-live-tv-authorized",F_OK);
}

#ifndef LIVE_PLAYBACK_CHANNEL_FIXTURE
__attribute__((constructor)) static void install_live_playback_channel(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN20TvVideoPlayerSession14HandlePlayLiveEP14TvIdlStructTmk")!=0x1fc92c0)return;
    const char *bus="/lib/libtvbustmk.so";
    native_live_channel_ops.authorized=native_live_channel_authorized;
    native_live_channel_ops.mapped=channel_identity;
    native_live_channel_ops.kind=firmware_symbol(bus,"_ZNK14TvIdlStructTmk11IdlStructIdEv");
    native_live_channel_ops.unmarshal=firmware_symbol(bus,"_ZN12TvMarshalTmk14UnmarshalEventEP10TmkMempoolPKvmR3refI14TvIdlStructTmkE");
    native_live_channel_ops.copy=firmware_symbol(bus,"_ZN12TvMarshalTmk8DeepCopyEP10TmkMempoolPK14TvIdlStructTmkR3refIS2_E");
    native_live_channel_ops.release=firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    fprintf(stderr,"OPENTE3_NATIVE_PLAY_LIVE_CHANNEL_HOOK ready=%d\n",!!(native_live_channel_ops.kind &&
        native_live_channel_ops.unmarshal && native_live_channel_ops.copy && native_live_channel_ops.release));
}
#endif
