/* The URI provider owns transport; keep the original VOD channel/network
 * descriptor for Haxe's native resume identity. Native pointers never cross
 * processes: this session's private RUN carries the original marshaled IDL. */
#include <fcntl.h>
#ifndef OPENTE3_VOD_CHANNEL_PATH
#define OPENTE3_VOD_CHANNEL_PATH "/run/opente3-vod-channel.idl"
#endif
#ifndef OPENTE3_VOD_CHANNEL_MAP
#define OPENTE3_VOD_CHANNEL_MAP "/etc/opente3-jellyfin-vod-map.tsv"
#endif
struct VodChannelOps {
    unsigned long (*kind)(const void*);
    const char *(*utf8)(const void*);
    unsigned (*marshal)(const void*,void**,unsigned*);
    void *(*callouts)(void);
    void (*free_marshaled)(void*,void*);
    unsigned (*unmarshal)(void*,const void*,unsigned long,void**);
    void (*release)(void*);
    void *(*original)(void**,void*);
    int (*physical_type)(void*);
    int (*identity)(char[34]);
    int (*authorized)(void);
};
static struct VodChannelOps vod_channel_ops;

static void *vod_channel_pointer(const void *self,unsigned offset)
{
    void *value=NULL;if(self)memcpy(&value,(const uint8_t*)self+offset,sizeof value);
    return value;
}

static int vod_channel_matches(const void *channel,const char *identity)
{
    const struct VodChannelOps *ops=&vod_channel_ops;
    if(!channel || !ops->kind || !ops->utf8 || !identity || strlen(identity)!=32 ||
       strspn(identity,"0123456789abcdef")!=32 || ops->kind(channel)!=0x280a0)return 0;
    void *network=vod_channel_pointer(channel,96);
    if(!network || ops->kind(network)!=172225)return 0;
    const char *asset=ops->utf8((const uint8_t*)network+16);
    if(!asset || (strncmp(asset,"tivo:of.",8) && strncmp(asset,"tivo:as.",8)))return 0;
    char *end=NULL;unsigned long number=strtoul(asset+8,&end,10);
    if(!end || end==asset+8 || *end || number<0x20000000UL || number>=0x40000000UL)return 0;
    FILE *file=fopen(OPENTE3_VOD_CHANNEL_MAP,"r");if(!file)return 0;
    char line[128];int found=0;
    for(unsigned count=0;count<100000 && fgets(line,sizeof line,file);count++) {
        unsigned long id;unsigned duration;char candidate[33]={0};
        if(sscanf(line,"%lu %32[0-9a-f] %u",&id,candidate,&duration)==3 &&
           id==number && strlen(candidate)==32 && !strcmp(candidate,identity)) {found=1;break;}
    }
    fclose(file);return found;
}

static int vod_channel_store(const void *channel,const char *identity)
{
    const struct VodChannelOps *ops=&vod_channel_ops;
    /* Every actual new request invalidates a previous item's descriptor,
     * including a failed metadata capture or replay of the same item. */
    unlink(OPENTE3_VOD_CHANNEL_PATH);
    if(!ops->authorized || !ops->authorized() || !ops->marshal || !ops->callouts ||
       !ops->free_marshaled || !vod_channel_matches(channel,identity))return 0;
    void *callouts=ops->callouts();if(!callouts)return 0;
    void *bytes=NULL;unsigned length=0;
    unsigned status=ops->marshal(channel,&bytes,&length);int ok=0;
    if(!status && bytes && length>=12 && length<=65535) {
        uint8_t header[40];memcpy(header,"OVC1",4);memcpy(header+4,identity,32);
        header[36]=(uint8_t)(length>>24);header[37]=(uint8_t)(length>>16);
        header[38]=(uint8_t)(length>>8);header[39]=(uint8_t)length;
        char temporary[160];static unsigned sequence;
        snprintf(temporary,sizeof temporary,"%s.%ld.%u.tmp",OPENTE3_VOD_CHANNEL_PATH,
            (long)getpid(),__sync_add_and_fetch(&sequence,1));
        int fd=open(temporary,O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC,0600);
        if(fd>=0) {
            FILE *file=fdopen(fd,"wb");
            if(file) {
                int wrote=fwrite(header,1,sizeof header,file)==sizeof header &&
                          fwrite(bytes,1,length,file)==length;
                int closed=fclose(file)==0;
                if(wrote && closed && !rename(temporary,OPENTE3_VOD_CHANNEL_PATH))ok=1;
            } else close(fd);
            if(!ok)unlink(temporary);
        }
    }
    /* Original MarshalAndSend/DeepCopy free with the marshal callouts,
     * including nonnull output accompanying a failed native marshal. */
    if(bytes)ops->free_marshaled(callouts,bytes);
    static unsigned traced;
    if(traced++<12)fprintf(stderr,"OPENTE3_VOD_CHANNEL_CAPTURE saved=%d\n",ok);
    return ok;
}

static void *vod_channel_load(void *pool,const char *identity)
{
    const struct VodChannelOps *ops=&vod_channel_ops;
    if(!pool || !ops->unmarshal || !ops->release)return NULL;
    int fd=open(OPENTE3_VOD_CHANNEL_PATH,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if(fd<0)return NULL;
    struct stat info;
    if(fstat(fd,&info) || !S_ISREG(info.st_mode) || (info.st_mode&0777)!=0600 ||
       info.st_size<52 || info.st_size>65575) {close(fd);return NULL;}
    FILE *file=fdopen(fd,"rb");if(!file){close(fd);return NULL;}
    uint8_t header[40];void *channel=NULL;
    if(fread(header,1,sizeof header,file)!=sizeof header || memcmp(header,"OVC1",4) ||
       memcmp(header+4,identity,32)) {fclose(file);return NULL;}
    unsigned length=((unsigned)header[36]<<24)|((unsigned)header[37]<<16)|((unsigned)header[38]<<8)|header[39];
    if(length<12 || length>65535 || info.st_size!=(off_t)(length+40)) {fclose(file);return NULL;}
    void *bytes=malloc(length);if(!bytes){fclose(file);return NULL;}
    int got=fread(bytes,1,length,file)==length;fclose(file);
    unsigned status=got?ops->unmarshal(pool,bytes,length,&channel):1;
    free(bytes); /* This buffer is our own file-read allocation. */
    char current[34]={0};
    if(status || !channel || !ops->identity || !ops->identity(current) || strcmp(current,identity) ||
       !vod_channel_matches(channel,identity)) {
        if(channel)ops->release(channel);return NULL;
    }
    return channel; /* Exactly the one ref returned by native Unmarshal. */
}

static void *vod_channel_get(void **output,void *listener,uintptr_t caller)
{
    const struct VodChannelOps *ops=&vod_channel_ops;
    char identity[34]={0};
    /* Only the genuine Haxe GetPlayInfo call at1943278 (return1943280).
     * Guide/banner/current-channel queries for other listeners stay original. */
    if(caller==0x1943280 && output && listener && ops->authorized && ops->authorized() &&
       ops->identity && ops->identity(identity) && ops->physical_type && ops->physical_type(listener)==7) {
        void *channel=vod_channel_load(vod_channel_pointer(listener,4),identity);
        if(channel) {
            *output=channel;
            static unsigned traced;
            if(traced++<12)fprintf(stderr,"OPENTE3_VOD_HAXE_CHANNEL restored=1\n");
            return output;
        }
    }
    return ops->original(output,listener);
}

void *vod_get_current_channel(void **output,void *listener)
    __asm__("_ZN27TvVideoOutputListenerClient17GetCurrentChannelEv");
void *vod_get_current_channel(void **output,void *listener)
{
    if(!vod_channel_ops.original)
        vod_channel_ops.original=firmware_symbol("/lib/libmediabusclients.so",
            "_ZN27TvVideoOutputListenerClient17GetCurrentChannelEv");
    if(!vod_channel_ops.original)abort();
    return vod_channel_get(output,listener,(uintptr_t)__builtin_return_address(0));
}

static int vod_channel_authorized(void)
{
    const char *mode=getenv("OPENTE3_LINUX_USER");
    return mode && !strcmp(mode,"1") && !access("/run/opente3-jellyfin-live-tv-authorized",F_OK);
}

static unsigned vod_channel_virtual(uintptr_t *table,uintptr_t original,uintptr_t replacement)
{
    /* libmediabusclients primary vtable: ABI prefix2words then slot+172.
     * Its exported symbol is756d0, methodc980, totaltable248bytes. */
    if(!table)return 0;
    uintptr_t *slot=table+45;
    if(*slot==replacement)return 1;
    if(*slot!=original)return 0;
    long page=sysconf(_SC_PAGESIZE);if(page<=0)return 0;
    if(mprotect((void*)((uintptr_t)slot&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE))return 0;
    *slot=replacement;return 1;
}

__attribute__((constructor)) static void install_vod_channel(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN11TvHaxeVideo11GetPlayInfoEP19TvHaxeVideoPlayInfo")!=0x1942c7c)return;
    const char *bus="/lib/libtvbustmk.so";
    vod_channel_ops.kind=firmware_symbol(bus,"_ZNK14TvIdlStructTmk11IdlStructIdEv");
    vod_channel_ops.marshal=firmware_symbol(bus,"_ZN12TvMarshalTmk12MarshalEventEPK14TvIdlStructTmkPPvPj");
    vod_channel_ops.callouts=firmware_symbol(bus,"_ZN12TvMarshalTmk11GetCalloutsEv");
    vod_channel_ops.unmarshal=firmware_symbol(bus,"_ZN12TvMarshalTmk14UnmarshalEventEP10TmkMempoolPKvmR3refI14TvIdlStructTmkE");
    vod_channel_ops.free_marshaled=firmware_symbol("/lib/libtvbus.so","TvMarshalCallouts_Free");
    vod_channel_ops.utf8=firmware_symbol("/lib/libtmk.so","_ZNK9TmkString4Utf8Ev");
    vod_channel_ops.release=firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    vod_channel_ops.original=firmware_symbol("/lib/libmediabusclients.so","_ZN27TvVideoOutputListenerClient17GetCurrentChannelEv");
    vod_channel_ops.physical_type=firmware_symbol("/lib/libmediabusclients.so","_ZN27TvVideoOutputListenerClient13GetPlayerTypeEv");
    vod_channel_ops.identity=vod_miniplayer_generation;vod_channel_ops.authorized=vod_channel_authorized;
    uintptr_t *table=firmware_symbol("/lib/libmediabusclients.so","_ZTV27TvVideoOutputListenerClient");
    unsigned virtual_slot=0;
    if(table && (uintptr_t)table-(uintptr_t)vod_channel_ops.original==0x756d0-0xc980)
        virtual_slot=vod_channel_virtual(table,(uintptr_t)vod_channel_ops.original,(uintptr_t)vod_get_current_channel);
    fprintf(stderr,"OPENTE3_VOD_CHANNEL_HOOK ready=%d virtual=%u\n",!!(vod_channel_ops.kind && vod_channel_ops.marshal &&
        vod_channel_ops.callouts && vod_channel_ops.unmarshal && vod_channel_ops.free_marshaled &&
        vod_channel_ops.utf8 && vod_channel_ops.release && vod_channel_ops.original && vod_channel_ops.physical_type),virtual_slot);
}
