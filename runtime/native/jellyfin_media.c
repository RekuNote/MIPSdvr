/* Backend source selection at the original video client's transport boundary.
 * The firmware still owns the player session, controls and media provider.
 * Configured Jellyfin Live TV channels use the native live cache when tuner
 * transport is enabled, and the firmware's IP player otherwise.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>

_Static_assert(sizeof(void*)==4,"Premiere MIPS o32 IDL layout");

static int live_transport_active(void);
static int vod_generation_publish(const char *identity);
static void vod_generation_clear(void);
static int jellyfin_vod_active(void){return access("/run/opente3-vod-active",R_OK)==0;}
#include "vod_autoplay.h"
static unsigned char (*original_vod_forced_showing)(void);
static unsigned char jellyfin_vod_forced_showing(void)
{
    if(jellyfin_vod_active())return 1;
    return original_vod_forced_showing?original_vod_forced_showing():0;
}
static __thread void *live_read_context;
static __thread struct timespec live_read_started;

static void *firmware_symbol(const char *library,const char *name)
{
    void *handle=dlopen(library,RTLD_LAZY);if(!handle)return NULL;
    void *symbol=dlsym(handle,name);dlclose(handle);return symbol;
}

/* Observe the original demuxer's result without logging packet contents or
 * transport URLs. In particular, distinguish genuine AVERROR_EOF from the
 * hardware reader rejecting a submitted buffer. */
int av_read_frame(void *context,void *packet)
{
    typedef int (*Read)(void*,void*);
    static Read original;
    if(!original)original=(Read)firmware_symbol("/lib/libavformat.so.55","av_read_frame");
    if(!original)abort();
    if(live_transport_active()) {
        live_read_context=context;clock_gettime(CLOCK_MONOTONIC,&live_read_started);
    }
    int result=original(context,packet);
    live_read_context=NULL;
    autoplay_packet(context,result);
    static __thread int repeated;
    if(!result)repeated=0;
    else {
        if(!repeated)fprintf(stderr,"OPENTE3_NATIVE_AV_READ_RESULT pid=%ld code=%d\n",(long)getpid(),result);
        /* After the end of a film the original reader asks again at once
         * until playback stops, which kept a whole processor core busy. */
        if(repeated<2)repeated++;
        else {struct timespec pause={0,20000000};nanosleep(&pause,NULL);}
    }
    return result;
}

/* IDA 0x19b18: this callback only compares the elapsed read time with a
 * hardcoded ten-second deadline; it contains no separate cancellation flag.
 * HLS segment delivery can exceed that deadline. Keep a thirty-second bound
 * for the authorized linear transport only. Other sources call the original. */
int live_read_interrupt(void *wrapper)
    __asm__("_ZN15TvFfMpegWrapper23HandleInterruptCallbackEv");
int live_read_interrupt(void *wrapper)
{
    if(live_read_context && *(void**)wrapper==live_read_context) {
        struct timespec now;clock_gettime(CLOCK_MONOTONIC,&now);
        double elapsed=now.tv_sec-live_read_started.tv_sec+
                       (now.tv_nsec-live_read_started.tv_nsec)/1e9;
        if(elapsed>=30)fprintf(stderr,"OPENTE3_LIVE_READ_TIMEOUT seconds=30\n");
        return elapsed>=30;
    }
    typedef int (*Interrupt)(void*);
    static Interrupt original;
    if(!original)original=(Interrupt)firmware_symbol(
        "/lib/plugins/mediacontrol/dynTvFfMpegPluginMediaControlProvider.so",
        "_ZN15TvFfMpegWrapper23HandleInterruptCallbackEv");
    if(!original)abort();
    return original(wrapper);
}

/* Keep the original provider behavior while recording which mode it rejects.
 * The original enum/calling convention were traced in IDA 9.1 (0xd794). */
void trace_ip_trick_mode(void *self,long cookie,unsigned mode,long value)
    __asm__("_ZN34TvFfMpegPluginMediaControlProvider12SetTrickModeEl23TvNpkTrickplayTrickModel");
void trace_ip_trick_mode(void *self,long cookie,unsigned mode,long value)
{
    typedef void (*Set)(void*,long,unsigned,long);
    static Set original;
    if(!original)original=(Set)firmware_symbol("/lib/plugins/mediacontrol/dynTvFfMpegPluginMediaControlProvider.so",
        "_ZN34TvFfMpegPluginMediaControlProvider12SetTrickModeEl23TvNpkTrickplayTrickModel");
    if(!original)abort();
    fprintf(stderr,"OPENTE3_IP_TRICK_MODE cookie=%ld mode=%u value=%ld\n",cookie,mode,value);
    if(jellyfin_vod_active() && mode>=6 && mode<=13){
        FILE *file=fopen("/run/opente3-vod-trick","w");
        if(file){fprintf(file,"%u %ld\n",mode,value);fclose(file);}
    }else unlink("/run/opente3-vod-trick");
    original(self,cookie,mode,value);
}

#include "vod_decoder_clock.h"
long long jellyfin_vod_decoder_pts(void *self)
    __asm__("_ZNK19TvTrickplayEmulator13GetDecoderPtsEv");
long long jellyfin_vod_decoder_pts(void *self)
{
    typedef long long (*Get)(void*);
    static Get original;
    static int layout_checked,layout_valid;
    if(!original)original=(Get)firmware_symbol(
        "/lib/plugins/mediacontrol/dynTvFfMpegPluginMediaControlProvider.so",
        "_ZNK19TvTrickplayEmulator13GetDecoderPtsEv");
    if(!original || (void*)original==(void*)jellyfin_vod_decoder_pts)abort();
    if(!layout_checked){
        Dl_info info={0};
        static const uint32_t prologue[]={0x3c1c0005,0x279cd3c8,0x0399e021,0x27bdffc0};
        layout_valid=dladdr((void*)original,&info) &&
            (uintptr_t)original-(uintptr_t)info.dli_fbase==0x1a368 &&
            !memcmp((void*)original,prologue,sizeof prologue);
        layout_checked=1;
    }
    int active=layout_valid && jellyfin_vod_active();
    int64_t before=0,after=0;
    if(self && active)memcpy(&before,(char*)self+16,8);
    long long position=vod_decoder_clock(self,active,original);
    if(self && active && before==-1){
        memcpy(&after,(char*)self+16,8);
        if(after==vod_mux_lead_pts90k)
            fprintf(stderr,"OPENTE3_VOD_CLOCK_ABSOLUTE position_ms=%lld lead_pts90k=%d\n",
                    position/90,vod_mux_lead_pts90k);
    }
    return position;
}

/* IDA 9.1 provider 0xbfe4 maps NPK FF1/REW1 to emulator modes 4/7,
 * discarding the requested speed. Demuxer 0x16a5c then passes rate zero,
 * which GetPts 0x1a7f0 interprets as 30x rather than the policy's 3x.
 * Supply the emulator's existing percent-rate argument at this boundary. */
int jellyfin_vod_trick_mode(void *self,unsigned mode,long rate)
    __asm__("_ZN19TvTrickplayEmulator7SetModeENS_9TrickModeEl");
int jellyfin_vod_trick_mode(void *self,unsigned mode,long rate)
{
    typedef int (*Set)(void*,unsigned,long);
    static Set original;
    if(!original)original=(Set)firmware_symbol(
        "/lib/plugins/mediacontrol/dynTvFfMpegPluginMediaControlProvider.so",
        "_ZN19TvTrickplayEmulator7SetModeENS_9TrickModeEl");
    if(!original || (void*)original==(void*)jellyfin_vod_trick_mode)abort();
    if(jellyfin_vod_active() && !rate && (mode==4 || mode==7)){
        rate=mode==4?300:-300;
        fprintf(stderr,"OPENTE3_VOD_TRICK_RATE mode=%u rate=%ld\n",mode,rate);
    }
    return original(self,mode,rate);
}

/* The 2021 wrapper multiplies bitrate*position in signed 32 bits. At the
 * local byte mapping that wraps after nine minutes and seeks back to zero.
 * Retain the original mutex, FFmpeg context and seek operation with 64-bit
 * arithmetic. MIPS o32 aligns the long long argument at a2/a3. */
int jellyfin_ip_seek(void *self,long long milliseconds,unsigned char bytes,long bitrate)
    __asm__("_ZN15TvFfMpegWrapper4SeekExbl");
int jellyfin_ip_seek(void *self,long long milliseconds,unsigned char bytes,long bitrate)
{
    const char *plugin="/lib/plugins/mediacontrol/dynTvFfMpegPluginMediaControlProvider.so";
    typedef int (*Original)(void*,long long,unsigned char,long);
    if(!jellyfin_vod_active()){
        Original original=(Original)firmware_symbol(plugin,"_ZN15TvFfMpegWrapper4SeekExbl");
        return original?original(self,milliseconds,bytes,bitrate):0xffff;
    }
    typedef void (*Mutex)(void*);
    typedef int (*Seek)(void*,int,long long,int);
    Mutex acquire=(Mutex)firmware_symbol("/lib/libtmk.so","_ZN8TmkMutex7AcquireEv");
    Mutex release=(Mutex)firmware_symbol("/lib/libtmk.so","_ZN8TmkMutex7ReleaseEv");
    Seek seek=(Seek)firmware_symbol("/lib/libavformat.so.55","av_seek_frame");
    if(!acquire || !release || !seek)return 0xffff;
    long long position=milliseconds<0?0:milliseconds;
    autoplay_user_input();
    position*=bytes?bitrate:1000;
    acquire((uint8_t*)self+160);
    int result=seek(*(void**)self,-1,position,bytes?2:0);
    if(!result)*(uint32_t*)((uint8_t*)self+100)=0;
    release((uint8_t*)self+160);
    fprintf(stderr,"OPENTE3_VOD_SEEK position_ms=%lld result=%d\n",milliseconds,result);
    return result?0xffff:0;
}
/* IDA 9.1, dynTvFfMpegPluginMediaControlProvider.so: CreateDefaultCapabilities
 * (0xbcb0) lists PLAY/PAUSE and AddTrickModeCaps (0xbc6c) adds only
 * FAST_FORWARD_3 (8), although its provider task handler already maps NPK
 * 6/7/8 -> TvTrickplayEmulator FF1-3 and 11/12/13 -> REW1-3. The original
 * TvTrickPlayPolicy::HandlePlayDirectionKey (tivoapp 0x155be58) asks for 6
 * first and bonks without it. Advertise the implemented modes, only for a
 * seekable stream (capabilities +17, set for seekmode=byte-range+bitrate). */
void opente3_add_trick_caps(void *provider)
    __asm__("_ZN34TvFfMpegPluginMediaControlProvider16AddTrickModeCapsEv");
void opente3_add_trick_caps(void *provider)
{
    typedef void (*Original)(void*);
    typedef int (*Add)(void*,const void*);
    typedef int (*IndexOf)(const void*,const void*);
    static Original original;
    const char *plugin="/lib/plugins/mediacontrol/dynTvFfMpegPluginMediaControlProvider.so";
    if(!original)original=(Original)firmware_symbol(plugin,"_ZN34TvFfMpegPluginMediaControlProvider16AddTrickModeCapsEv");
    if(!original || (void*)original==(void*)opente3_add_trick_caps)abort();
    original(provider);
    uint8_t *caps=provider?*(uint8_t**)((uint8_t*)provider+100):NULL;
    if(!caps || !caps[16] || !caps[17])return;
    Add add=(Add)firmware_symbol("/lib/libtmk.so","_ZN18TmkGenericIntArray3AddEPKv");
    IndexOf index=(IndexOf)firmware_symbol("/lib/libtmk.so","_ZNK18TmkGenericIntArray7IndexOfEPKv");
    if(!add || !index)return;
    static const int modes[]={6,7,11,12,13};
    unsigned added=0;
    for(unsigned i=0;i<sizeof modes/sizeof modes[0];i++)
        if(index(caps+20,&modes[i])==-1){add(caps+20,&modes[i]);added++;}
    fprintf(stderr,"OPENTE3_IP_TRICK_CAPS added=%u\n",added);
}

int trace_hpk_media_setup(void *object,unsigned output,unsigned char first,unsigned char second)
    __asm__("_ZN20TvMediaUtilHpkOutput5SetupEjbb");
int trace_hpk_media_setup(void *object,unsigned output,unsigned char first,unsigned char second)
{
    typedef int (*Setup)(void*,unsigned,unsigned char,unsigned char);
    Setup original=(Setup)firmware_symbol("/lib/libmediautil.so","_ZN20TvMediaUtilHpkOutput5SetupEjbb");
    fprintf(stderr,"OPENTE3_HPK_MEDIA_SETUP output=%u flags=%u,%u\n",output,first,second);
    return original?original(object,output,first,second):0x230014;
}
static int channel_identity(unsigned major,unsigned minor,char identity[33])
{
    FILE *file=fopen("/etc/opente3-jellyfin-channel-map.tsv","r");
    if(!file)return 0;
    char line[160];int found=0;
    for(unsigned count=0;count<10000 && fgets(line,sizeof line,file);++count) {
        char *at,*end;
        unsigned long first=strtoul(line,&at,10);if(at==line)continue;
        unsigned long second=strtoul(at,&end,10);if(end==at)continue;
        while(*end==' ' || *end=='\t')++end;
        if(first!=major || second!=minor)continue;
        unsigned i=0;
        while(i<32 && ((end[i]>='0' && end[i]<='9') || (end[i]>='a' && end[i]<='f')))++i;
        if(i==32 && (end[32]=='\n' || end[32]=='\r' || !end[32])) {
            memcpy(identity,end,32);identity[32]=0;found=1;break;
        }
    }
    fclose(file);return found;
}

/* IDA 9.1: original FindIptvSubstituteAndTune 0x1fc47c8 already
 * starts this exact native playback-controller path. Substitute only the
 * configured channel transport, instead of its obsolete test-channel URLs.
 * The original controller/session still supplies state, OSD and completion.
 */
static void (*original_tune)(void*,void*);
static void *live_controller;
static void *live_channel;
static int live_metadata_ready;
static void sync_live_metadata(void);
static __thread char live_tune_identity[33];
static __thread const void *live_tune_call_sign;
static __thread unsigned live_tune_major,live_tune_minor;
static __thread int live_tune_native;
static __thread int live_player_native;

static int native_live_tuners_enabled(void)
{
    const char *tuners=getenv("OPENTE3_NATIVE_TUNERS");
    /* Native recording support alone must not enable unfinished live-cache
       playback. Recheck the session marker so removing it restores the IP
       route on the next tune/play request without changing DVR settings. */
    return tuners && !strcmp(tuners,"1") &&
           !access("/run/opente3-native-live-experiment",F_OK);
}

static int live_transport_active(void)
{
    if(!live_controller)return 0;
    const uint8_t *operation=*(void**)((uint8_t*)live_controller+160);
    if(!operation || *(const uint32_t*)(operation+12)!=6 ||
       *(const uint32_t*)(operation+24)!=0)return 0;
    typedef const char *(*Utf8)(const void*);
    static Utf8 utf8;
    if(!utf8)utf8=(Utf8)firmware_symbol("/lib/libtmk.so","_ZNK9TmkString4Utf8Ev");
    if(!utf8)return 0;
    const char *uri=utf8(operation+28);
    const char prefix[]="ipasset://ffmpeg?url=http%3A%2F%2F10.0.2.2%3A11408%2Flive%2F";
    return uri && !strncmp(uri,prefix,sizeof prefix-1);
}

/* IDA 9.1: GetChannel 0x1f8b444 and SendOnNowToClients 0x1f923d4
 * already preserve the selected linear IP channel at controller+660, behind
 * feature 398. Enable that existing backend branch only for our live URI;
 * other callers and other streams retain the original feature result. */
unsigned char live_transport_feature(unsigned feature)
    __asm__("_ZN11TmkFeatures8FEnabledE9TvFeature");
unsigned char live_transport_feature(unsigned feature)
{
    uintptr_t caller=(uintptr_t)__builtin_return_address(0);
    /* A mapped native tune must reach the original live-cache path even if
       the stock IPTV substitution feature is enabled. Scope this to the
       exact tune dispatch; other feature users retain their original value. */
    if(feature==398 && caller==0x1fc5160 && live_tune_native)return 0;
    if(feature==398 && caller==0x1fc9330 && live_player_native)return 0;
    /* The native tune handler normally gates its original IPTV path with
       feature 398. Enable that path only while a configured Jellyfin tune is
       being dispatched through the original HandleEvent implementation. */
    if(feature==398 && live_metadata_ready && caller==0x1fc5160 &&
       live_tune_identity[0] && live_tune_call_sign) {
        fprintf(stderr,"OPENTE3_LIVE_TUNE_FEATURE channel=%u.%u\n",live_tune_major,live_tune_minor);
        return 1;
    }
    if(feature==398 && live_metadata_ready &&
       (caller==0x1f8b4a4 || caller==0x1f92be8 || caller==0x1f9c680) && live_transport_active()) {
        sync_live_metadata();
        /* StreamChange clears this optional channel for generic URI media.
         * A configured linear stream retains its authorized native channel
         * independently of that physical IP-decoder transition. */
        if(live_channel && !*(void**)((uint8_t*)live_controller+660)) {
            __atomic_add_fetch((uint32_t*)((uint8_t*)live_channel+8),1,__ATOMIC_SEQ_CST);
            *(void**)((uint8_t*)live_controller+660)=live_channel;
            fprintf(stderr,"OPENTE3_LIVE_CHANNEL_TRANSITION_RESTORED\n");
        }
        static unsigned traced;
        if(traced++<8)fprintf(stderr,"OPENTE3_LIVE_METADATA_BRANCH caller=%#lx\n",(unsigned long)caller);
        return 1;
    }
    typedef unsigned char (*Enabled)(unsigned);
    static Enabled enabled;
    if(!enabled)enabled=(Enabled)firmware_symbol("/lib/libtmk.so","_ZN11TmkFeatures8FEnabledE9TvFeature");
    if(!enabled)abort();
    return enabled(feature);
}

/* Keep the original FindIptvSubstituteAndTune machinery, but make its first
 * known station match resolve for the one channel currently being tuned. The
 * match position is unused by the firmware after FindString succeeds. */
int tune_find_jellyfin_station(const void *self,const void *needle,void *position)
    __asm__("_ZNK9TmkString10FindStringERKS_R12TmkStringPos");
int tune_find_jellyfin_station(const void *self,const void *needle,void *position)
{
    typedef int (*Find)(const void*,const void*,void*);
    typedef const char *(*Utf8)(const void*);
    static Find original;
    static Utf8 utf8;
    if(!original)original=(Find)firmware_symbol("/lib/libtmk.so","_ZNK9TmkString10FindStringERKS_R12TmkStringPos");
    if(!utf8)utf8=(Utf8)firmware_symbol("/lib/libtmk.so","_ZNK9TmkString4Utf8Ev");
    if(live_tune_identity[0] && live_tune_call_sign && utf8) {
        const char *haystack=utf8(self),*expected=utf8(live_tune_call_sign),*key=utf8(needle);
        if(haystack && expected && key && !strcmp(haystack,expected) && !strcmp(key,"CNN"))return 1;
    }
    return original?original(self,needle,position):0;
}

/* The original firmware builds an HLS URI and assigns it into the request
 * immediately before calling PlayIpStreamingMedia. Replace only that request
 * string while translated_tune has established a per-thread channel context. */
void *tune_assign_jellyfin_uri(void *self,const void *source)
    __asm__("_ZN9TmkStringaSERKS_");
void *tune_assign_jellyfin_uri(void *self,const void *source)
{
    typedef void *(*Assign)(void*,const void*);
    typedef void (*AssignText)(void*,const char*);
    typedef const char *(*Utf8)(const void*);
    static Assign original;
    static AssignText assign_text;
    static Utf8 utf8;
    if(!original)original=(Assign)firmware_symbol("/lib/libtmk.so","_ZN9TmkStringaSERKS_");
    if(!assign_text)assign_text=(AssignText)firmware_symbol("/lib/libtmk.so","_ZN9TmkStringaSEPKc");
    if(!utf8)utf8=(Utf8)firmware_symbol("/lib/libtmk.so","_ZNK9TmkString4Utf8Ev");
    if(live_tune_identity[0] && source && assign_text && utf8) {
        const char *value=utf8(source);
        static const char prefix[]="ipasset://hls?url=";
        if(value && !strncmp(value,prefix,sizeof(prefix)-1)) {
            char uri[256];
            snprintf(uri,sizeof(uri),"ipasset://ffmpeg?url=http%%3A%%2F%%2F10.0.2.2%%3A11408%%2Flive%%2F%s.ts&format=ts&protocol=http&duration=0",live_tune_identity);
            assign_text(self,uri);
            fprintf(stderr,"OPENTE3_JELLYFIN_NATIVE_URL_SUBSTITUTED channel=%u.%u\n",live_tune_major,live_tune_minor);
            return self;
        }
    }
    return original?original(self,source):self;
}
/* MyWorld owns Guide's tune, while SiHost owns the fullscreen client.
 * Share only the selected, authorized channel identity across that boundary. */
static void remember_live_channel(unsigned major,unsigned minor,const char *identity)
{
    char temporary[96];
    snprintf(temporary,sizeof temporary,"/run/opente3-live-channel.%ld",(long)getpid());
    FILE *file=fopen(temporary,"w");if(!file)return;
    int ok=fprintf(file,"%u %u %s\n",major,minor,identity)>0;
    if(fclose(file))ok=0;
    if(ok)rename(temporary,"/run/opente3-live-channel");else unlink(temporary);
}
/* linux_channel_health.py publishes health-checked unavailable streams here
 * (the same list that dims Guide rows). A failed stream closes the original
 * player session ("closed unexpectedly"), leaving no player client for the
 * Guide/mini guide channel-request model to tune; never auto-select one. */
static int channel_unavailable(unsigned major,unsigned minor)
{
    const char *paths[]={"/etc/opente3-unavailable-channels.tsv","/etc/opente3-hidden-channels.tsv"};
    for(unsigned source=0;source<2;source++) {
    FILE *file=fopen(paths[source],"r");if(!file)continue;
    char line[64];int found=0;
    for(unsigned count=0;count<10000 && fgets(line,sizeof line,file);++count) {
        unsigned a,b;
        if(sscanf(line,"%u %u",&a,&b)==2 && a==major && b==minor){found=1;break;}
    }
    fclose(file);if(found)return 1;
    }return 0;
}

static void *read_native_channel(void *pool,unsigned major,unsigned minor);
static int first_live_channel(unsigned *major,unsigned *minor,char identity[33]);

static int next_live_channel(unsigned *major,unsigned *minor,char identity[33])
{
    FILE *file=fopen("/etc/opente3-jellyfin-channel-map.tsv","r");if(!file)return 0;
    char line[160];unsigned next=65536,sub=32768,lowest=65536,lowest_sub=32768;
    while(fgets(line,sizeof line,file)) {
        unsigned a,b;if(sscanf(line,"%u %u",&a,&b)!=2 || !a || a>65535 || b>32767 || channel_unavailable(a,b))continue;
        if(a<lowest || (a==lowest && b<lowest_sub)){lowest=a;lowest_sub=b;}
        if((a>*major || (a==*major && b>*minor)) && (a<next || (a==next && b<sub))){next=a;sub=b;}
    }
    fclose(file);
    if(next==65536){next=lowest;sub=lowest_sub;}
    if(next==65536)return 0;
    *major=next;*minor=sub;return channel_identity(next,sub,identity);
}

static int recent_live_channel(unsigned *major,unsigned *minor,char identity[33])
{
    FILE *file=fopen("/run/opente3-live-channel","r");if(!file)return 0;
    char saved[33];int count=fscanf(file,"%u %u %32[0-9a-f]",major,minor,saved);fclose(file);
    return count==3 && strlen(saved)==32 && channel_identity(*major,*minor,identity) && !strcmp(saved,identity) &&
           !channel_unavailable(*major,*minor);
}

static int first_live_channel(unsigned *major,unsigned *minor,char identity[33])
{
    FILE *preferred=fopen("/etc/opente3-preferred-live-channel.tsv","r");
    if(preferred) {
        unsigned a,b;int ok=fscanf(preferred,"%u %u",&a,&b);fclose(preferred);
        if(ok==2 && !channel_unavailable(a,b) && channel_identity(a,b,identity)){
            *major=a;*minor=b;return 1;
        }
    }
    FILE *file=fopen("/etc/opente3-jellyfin-channel-map.tsv","r");if(!file)return 0;
    char line[160];unsigned first=65536,second=32768;
    while(fgets(line,sizeof line,file)) {
        unsigned a,b;if(sscanf(line,"%u %u",&a,&b)!=2 || !a || a>65535 || b>32767)continue;
        if(channel_unavailable(a,b))continue;
        if(a<first || (a==first && b<second)){first=a;second=b;}
    }
    fclose(file);
    if(first==65536 || !channel_identity(first,second,identity))return 0;
    *major=first;*minor=second;return 1;
}

int live_player_type(void *client)
    __asm__("_ZN27TvVideoOutputListenerClient13GetPlayerTypeEv");
int live_player_type(void *client)
{
    typedef int (*Get)(void*);
    static Get original;
    if(!original)original=(Get)firmware_symbol("/lib/libmediabusclients.so",
        "_ZN27TvVideoOutputListenerClient13GetPlayerTypeEv");
    if(!original)abort();
    int type=original(client);
    /* The native WatchVod screen creates its banner and replay controls only
       for logical VOD (6). The physical URI decoder remains type 7. */
    if(type==7 && getenv("OPENTE3_LINUX_USER") && jellyfin_vod_active()){
        static unsigned vod_traced;
        if(vod_traced++<8)fprintf(stderr,"OPENTE3_VOD_LISTENER logical_type=6\n");
        return 6;
    }
    /* Logical Live TV can use the IP hardware transport. Keep the physical
       controller's URI/VOD decoder type unchanged; only its listener-facing
       classification is linear when native OnNow names an authorized channel.
       Otherwise the original banner enters its VOD branch and the mini guide
       loses the current channel when Select is pressed. */
    if(type==7 && getenv("OPENTE3_LINUX_USER") &&
       !access("/run/opente3-jellyfin-live-tv-authorized",F_OK)) {
        const uint8_t *now=*(void**)((uint8_t*)client+76);
        const uint8_t *channel=now?*(void**)(now+16):NULL;
        if(channel && channel[56]) {
            uint32_t number;memcpy(&number,channel+60,4);
            unsigned major=number&65535,minor=number>>31?(number>>16)&32767:0;
            char identity[33];
            if(channel_identity(major,minor,identity)) {
                static unsigned traced;
                if(traced++<8)fprintf(stderr,"OPENTE3_LINEAR_LISTENER channel=%u.%u transport_type=%d\n",major,minor,type);
                return 1;
            }
        }
    }
    return type;
}
static void translated_tune(void *session,void *request)
{
    typedef unsigned long (*Kind)(const void*);
    typedef void (*Release)(void*);
    typedef void (*Get)(void**);
    typedef void (*Controller)(void**,void*);
    Kind kind=(Kind)firmware_symbol("/lib/libtvbustmk.so","_ZNK14TvIdlStructTmk11IdlStructIdEv");
    fprintf(stderr,"OPENTE3_TUNE_ENTER kind=%#lx metadata=%d\n",request && kind?kind(request):0UL,live_metadata_ready);
    if(!request || !kind || kind(request)!=170238 || !live_metadata_ready ||
       access("/run/opente3-jellyfin-live-tv-authorized",F_OK))goto fallback;
    const uint8_t *channel=*(void**)((uint8_t*)request+40);
    if(!channel || kind(channel)!=0x280a0 || !channel[56])goto fallback;
    uint32_t number;memcpy(&number,channel+60,4);
    unsigned major=number&65535,minor=number>>31?(number>>16)&32767:0;
    char identity[33];if(!channel_identity(major,minor,identity))goto fallback;
    /* A Tune request may prepare a background tuner for Guide/recording
       while the output still plays VOD. Only PlayLive/foreground player
       selection below retires the active VOD generation. */
    /* Preserve the original resource for background retunes through TvBus.
       No remote key injection or menu navigation is needed. */
    unsigned long long resource;memcpy(&resource,(uint8_t*)request+16,sizeof resource);
    FILE *resource_file=fopen("/run/opente3-live-resource","w");
    if(resource_file){fprintf(resource_file,"%llu\n",resource);fclose(resource_file);}
    if(channel_unavailable(major,minor)) {
        unsigned old_major=major,old_minor=minor;
        if(!next_live_channel(&major,&minor,identity)) {
            fprintf(stderr,"OPENTE3_LIVE_BLOCKED no_visible_channel\n");return;
        }
        void *replacement=read_native_channel(*(void**)((uint8_t*)channel+4),major,minor);
        Release down=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
        if(!replacement || !down){fprintf(stderr,"OPENTE3_LIVE_BLOCKED missing_channel_definition\n");return;}
        *(void**)((uint8_t*)request+40)=replacement;down((void*)channel);channel=replacement;
        fprintf(stderr,"OPENTE3_LIVE_SELECTION_REDIRECT from=%u.%u to=%u.%u\n",old_major,old_minor,major,minor);
    }
    remember_live_channel(major,minor,identity);
    if(native_live_tuners_enabled()) {
        int previous=live_tune_native;
        live_tune_native=1;
        fprintf(stderr,"OPENTE3_NATIVE_LIVE_TUNE channel=%u.%u\n",major,minor);
        original_tune(session,request);
        live_tune_native=previous;
        return;
    }
    Release release=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    Get get=(Get)dlsym(RTLD_DEFAULT,"_ZN11TvVideoGuts3GetEv");
    Controller controller=(Controller)dlsym(RTLD_DEFAULT,"_ZN11TvVideoGuts21GetPlaybackControllerEv");
    if(!release || !get || !controller)goto fallback;
    if(live_channel!=channel) {
        __atomic_add_fetch((uint32_t*)(channel+8),1,__ATOMIC_SEQ_CST);
        if(live_channel)release(live_channel);
        live_channel=(void*)channel;
    }
    void *guts=NULL,*player=NULL;
    get(&guts);if(guts)controller(&player,guts);
    if(!guts || !player){if(player)release(player);if(guts)release(guts);goto fallback;}
    if(live_controller!=player){
        __atomic_add_fetch((uint32_t*)((uint8_t*)player+8),1,__ATOMIC_SEQ_CST);
        if(live_controller)release(live_controller);
        live_controller=player;
    }
    release(player);release(guts);
    fprintf(stderr,"OPENTE3_JELLYFIN_NATIVE_TUNE_DELEGATE channel=%u.%u\n",major,minor);
    memcpy(live_tune_identity,identity,sizeof live_tune_identity);
    live_tune_major=major;live_tune_minor=minor;live_tune_call_sign=channel+76;
    /* Run the original HandleEvent and its native FindIptvSubstituteAndTune
       path. Hooks above supply the one Jellyfin route during this call. */
    original_tune(session,request);
    live_tune_call_sign=NULL;live_tune_identity[0]=0;live_tune_major=live_tune_minor=0;
    return;
fallback:
    original_tune(session,request);
}

__attribute__((constructor)) static void install_native_tuner_transport(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    /* Alter one data dispatch slot in memory, never executable bytes or the
       source image. Unrecognized versions retain the original dispatch. */
    uintptr_t *table=dlsym(RTLD_DEFAULT,"_ZTV25TvVideoPerformTuneSession");
    void *method=dlsym(RTLD_DEFAULT,"_ZN25TvVideoPerformTuneSession11HandleEventEP14TvIdlStructTmk");
    if(!table || (uintptr_t)method!=0x1fc50bc)return;
    live_metadata_ready=(uintptr_t)dlsym(RTLD_DEFAULT,"_ZN28TvVmClientPlaybackController10GetChannelEv")==0x1f8b444;
    for(unsigned i=2;i<10;i++)if(table[i]==(uintptr_t)method){
        long page_size=sysconf(_SC_PAGESIZE);uintptr_t page=(uintptr_t)(table+i)&~((uintptr_t)page_size-1);
        if(mprotect((void*)page,page_size,PROT_READ|PROT_WRITE))return;
        original_tune=method;table[i]=(uintptr_t)translated_tune;
        fprintf(stderr,"OPENTE3_NATIVE_TUNE_TRANSPORT_READY\n");return;
    }
}

/* HandlePlayUri 0x1fc625c creates the fullscreen client's own controller.
 * Preserve the selected linear channel on that controller as well: retaining
 * it only on Guide's preview controller leaves native OnNow and mini-guide
 * queries without a channel after the preview client closes. */
static void (*original_player_event)(void*,void*);
static void *read_native_channel(void *pool,unsigned major,unsigned minor)
{
    char path[96];snprintf(path,sizeof path,"/run/opente3-channel-defs/%u.%u.idl",major,minor);
    FILE *file=fopen(path,"rb");if(!file)return NULL;
    unsigned char bytes[4097];size_t count=fread(bytes,1,sizeof bytes,file);fclose(file);
    if(!count || count>4096)return NULL;
    typedef unsigned (*Unmarshal)(void*,const void*,unsigned long,void**);
    typedef unsigned long (*Kind)(const void*);
    typedef void (*Release)(void*);
    Unmarshal unmarshal=(Unmarshal)firmware_symbol("/lib/libtvbustmk.so",
        "_ZN12TvMarshalTmk14UnmarshalEventEP10TmkMempoolPKvmR3refI14TvIdlStructTmkE");
    Kind kind=(Kind)firmware_symbol("/lib/libtvbustmk.so","_ZNK14TvIdlStructTmk11IdlStructIdEv");
    Release release=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    if(!unmarshal || !kind || !release)return NULL;
    void *channel=NULL;unsigned status=unmarshal(pool,bytes,count,&channel);
    if(status || !channel || kind(channel)!=164000) {
        fprintf(stderr,"OPENTE3_NATIVE_CHANNEL_DECODE status=%#x channel=%u.%u\n",status,major,minor);
        if(channel)release(channel);return NULL;
    }
    fprintf(stderr,"OPENTE3_NATIVE_CHANNEL_LOADED channel=%u.%u\n",major,minor);
    return channel;
}

#include "live_guide_fallback.h"
static unsigned redirect_got(uintptr_t target,uintptr_t replacement);
typedef void *(*BillboardIdlRead)(void**,const void*,unsigned);
static BillboardIdlRead original_guide_billboard_read;
static const uint32_t *last_channel_billboard_id;
static void *guide_billboard_read(void **output,const void *item,unsigned required)
{
    void *result=original_guide_billboard_read(output,item,required);
    const uintptr_t caller=(uintptr_t)__builtin_return_address(0);
    /* Full Guide Enter first consumes an explicit persistent channel argument.
       This optional billboard call is reached only when that argument is absent.
       RF publishes the billboard; our IP transport shares the same original
       channel through the authorized native export instead. */
    if(caller!=0x10d613cu || required!=0 || !output || !item || !last_channel_billboard_id ||
       *(const uint32_t*)item!=*last_channel_billboard_id ||
       access("/run/opente3-jellyfin-live-tv-authorized",F_OK))return result;
    typedef unsigned long (*Kind)(const void*);
    typedef void (*Release)(void*);
    typedef void *(*MainPool)(void);
    Kind kind=(Kind)firmware_symbol("/lib/libtvbustmk.so","_ZNK14TvIdlStructTmk11IdlStructIdEv");
    Release down=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    MainPool main_pool=(MainPool)firmware_symbol("/lib/libtmk.so","_ZN7TmkInit14GetMainMempoolEv");
    void *pool=(*output && kind && kind(*output)==0x280a0)?*(void**)((uint8_t*)*output+4):main_pool?main_pool():NULL;
    const struct LiveGuideChannelOps ops={recent_live_channel,read_native_channel,kind,down};
    if(live_guide_fallback(output,pool,caller,*(const uint32_t*)item,*last_channel_billboard_id,1,&ops)) {
        static unsigned traced;
        if(traced++<4)fprintf(stderr,"OPENTE3_GUIDE_CURRENT_CHANNEL native_export=1\n");
    }
    return result;
}
__attribute__((constructor)) static void install_full_guide_current_channel(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN15TvGuideHdWidget5EnterEv")!=0x10d5d5cu)return;
    original_guide_billboard_read=(BillboardIdlRead)dlsym(RTLD_DEFAULT,
        "_ZN17TvBillboardReader12GetIdlStructE17TvBillboardItemIdNS_20ItemRequiredOptionalE");
    last_channel_billboard_id=dlsym(RTLD_DEFAULT,"bbidMediaLastChannelOnOutput");
    if(original_guide_billboard_read && last_channel_billboard_id)
        redirect_got((uintptr_t)original_guide_billboard_read,(uintptr_t)guide_billboard_read);
}

static void sync_live_metadata(void)
{
    if(!live_controller)return;
    unsigned major,minor;char identity[33];
    if(!recent_live_channel(&major,&minor,identity))return;
    const uint8_t *current=*(void**)((uint8_t*)live_controller+660);
    if(current && current[56]){
        uint32_t number;memcpy(&number,current+60,4);
        if((number&65535)==major && (number>>31?(number>>16)&32767:0)==minor)return;
    }
    void *channel=read_native_channel(*(void**)((uint8_t*)live_controller+4),major,minor);
    typedef void (*Release)(void*);
    Release down=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    if(!channel || !down)return;
    __atomic_add_fetch((uint32_t*)((uint8_t*)channel+8),1,__ATOMIC_SEQ_CST);
    void *old=*(void**)((uint8_t*)live_controller+660);*(void**)((uint8_t*)live_controller+660)=channel;if(old)down(old);
    __atomic_add_fetch((uint32_t*)((uint8_t*)channel+8),1,__ATOMIC_SEQ_CST);
    old=live_channel;live_channel=channel;if(old)down(old);down(channel);
    fprintf(stderr,"OPENTE3_LIVE_METADATA_SYNC channel=%u.%u\n",major,minor);
}

#include "live_native_control.h"
static int native_live_player_request(void *request,unsigned long (*kind)(const void*))
{
    if(!request || !kind || !live_metadata_ready || !native_live_tuners_enabled() ||
       access("/run/opente3-jellyfin-live-tv-authorized",F_OK) || kind(request)!=0x17011)return 0;
    const uint8_t *channel=*(void**)((uint8_t*)request+20);
    unsigned major,minor;char identity[33];
    if(!channel)return recent_live_channel(&major,&minor,identity) ||
                       first_live_channel(&major,&minor,identity);
    if(kind(channel)!=0x280a0 || !channel[56])return 0;
    uint32_t number;memcpy(&number,channel+60,sizeof number);
    major=number&65535;minor=number>>31?(number>>16)&32767:0;
    return channel_identity(major,minor,identity);
}
static void dispatch_live_player_event(void *session,void *request,unsigned long (*kind)(const void*))
{
    int previous=live_player_native;
    live_player_native=native_live_player_request(request,kind);
    original_player_event(session,request);
    live_player_native=previous;
}
static void player_event(void *session,void *request)
{
    typedef unsigned long (*Kind)(const void*);
    typedef const char *(*Utf8)(const void*);
    static Kind kind;
    static Utf8 utf8;
    if(!kind)kind=(Kind)firmware_symbol("/lib/libtvbustmk.so","_ZNK14TvIdlStructTmk11IdlStructIdEv");
    if(!utf8)utf8=(Utf8)firmware_symbol("/lib/libtmk.so","_ZNK9TmkString4Utf8Ev");
    const char prefix[]="ipasset://ffmpeg?url=http%3A%2F%2F10.0.2.2%3A11408%2Flive%2F";
    if(request && kind && utf8 && kind(request)==172805 &&
       !access("/run/opente3-jellyfin-live-tv-authorized",F_OK)) {
        const char *uri=utf8((uint8_t*)request+16);
        unsigned major,minor;char identity[33];
        if(uri && !strncmp(uri,prefix,sizeof prefix-1) &&
           recent_live_channel(&major,&minor,identity) &&
           !strncmp(uri+sizeof prefix-1,identity,32)) {
            typedef void (*Get)(void**,void*);
            typedef void (*Ensure)(void*);
            typedef void (*Release)(void*);
            const uintptr_t *methods=*(uintptr_t**)session;
            Get get=(Get)methods[60/4];
            Ensure ensure=(Ensure)methods[56/4];
            Release release=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
            if(get && ensure && release) {
                void *player=NULL;get(&player,session);
                if(player) {
                    void *channel=read_native_channel(*(void**)((uint8_t*)session+4),major,minor);
                    if(!channel && live_channel) {
                        const uint8_t *saved=live_channel;uint32_t number;memcpy(&number,saved+60,4);
                        if(saved[56] && (number&65535)==major &&
                           (number>>31?(number>>16)&32767:0)==minor) {
                            channel=live_channel;
                            __atomic_add_fetch((uint32_t*)(saved+8),1,__ATOMIC_SEQ_CST);
                        }
                    }
                    void *owner=*(void**)((uint8_t*)player+664);
                    if(owner && owner!=(uint8_t*)session+32) {
                        typedef int (*ReleaseControl)(void*,void*);
                        ReleaseControl drop=(ReleaseControl)dlsym(RTLD_DEFAULT,
                            "_ZN28TvVmClientPlaybackController14ReleaseControlEP20TmkListenerInterfaceI27TvVmPlaybackControllerEventE");
                        if(drop)fprintf(stderr,"OPENTE3_LIVE_CONTROL_HANDOFF status=%#x\n",drop(player,owner));
                    }
                    ensure(session);
                    if(channel) {
                        __atomic_add_fetch((uint32_t*)((uint8_t*)channel+8),1,__ATOMIC_SEQ_CST);
                        void *old=*(void**)((uint8_t*)player+660);
                        *(void**)((uint8_t*)player+660)=channel;if(old)release(old);
                        if(channel!=live_channel) {
                            __atomic_add_fetch((uint32_t*)((uint8_t*)channel+8),1,__ATOMIC_SEQ_CST);
                            old=live_channel;live_channel=channel;if(old)release(old);
                        }
                        fprintf(stderr,"OPENTE3_LIVE_PLAYER_CHANNEL channel=%u.%u\n",major,minor);
                        release(channel);
                    }
                    if(player!=live_controller) {
                        __atomic_add_fetch((uint32_t*)((uint8_t*)player+8),1,__ATOMIC_SEQ_CST);
                        void *old=live_controller;live_controller=player;if(old)release(old);
                    }
                    release(player);
                }
            }
        }
    }
    if(native_live_tuners_enabled() && !access("/run/opente3-jellyfin-live-tv-authorized",F_OK)) {
        static struct LiveNativeControlOps controls;
        if(!controls.kind) {
            controls.kind=kind;
            controls.get_output=dlsym(RTLD_DEFAULT,"_ZN11TvVideoGuts21GetOutputStateOfProxyEP12TvVideoProxy");
            controls.release=firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
            controls.perform=dlsym(RTLD_DEFAULT,"_ZN21TvVideoTrickplayProxy16PerformTrickplayEP14TvIdlStructTmk");
        }
        if((uintptr_t)controls.get_output==0x1f65e5c && (uintptr_t)controls.perform==0x20081f8 &&
           live_native_control(session,request,1,1,&controls))return;
    }
    dispatch_live_player_event(session,request,kind);
}

__attribute__((constructor)) static void install_live_player_metadata(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    uintptr_t *table=dlsym(RTLD_DEFAULT,"_ZTV20TvVideoPlayerSession");
    void *method=dlsym(RTLD_DEFAULT,"_ZN20TvVideoPlayerSession11HandleEventEP14TvIdlStructTmk");
    if(!table || (uintptr_t)method!=0x1fcb074)return;
    for(unsigned i=2;i<24;i++)if(table[i]==(uintptr_t)method) {
        uintptr_t page=(uintptr_t)(table+i)&~((uintptr_t)sysconf(_SC_PAGESIZE)-1);
        if(mprotect((void*)page,sysconf(_SC_PAGESIZE),PROT_READ|PROT_WRITE))return;
        original_player_event=method;table[i]=(uintptr_t)player_event;return;
    }
}

/* IDA 9.1, dynTvFfMpegPluginMediaControlProvider.so: Initialize parses
 * url/bitrate/seekmode/start/duration/protocol/format. Trick play and seeking
 * are enabled for "byte-range" only with a positive bitrate (bytes per ms;
 * TvFfMpegWrapper::Seek 0x19d6c seeks to bitrate*position_ms), and the demuxer
 * end point is "duration" in milliseconds (SeekInternal clamps to end-5000).
 * The media gateway serves /vod with the same VOD_BYTES_PER_MS byte mapping. */
#define OPENTE3_VOD_BYTES_PER_MS 4000u
static void jellyfin_vod_uri(char *uri,size_t size,const char identity[33],unsigned seconds)
{
    unsigned long long milliseconds=(unsigned long long)seconds*1000ULL;
    if(milliseconds>0x7fffffffULL)milliseconds=0x7fffffffULL;
    if(milliseconds)
        snprintf(uri,size,"ipasset://ffmpeg?url=http%%3A%%2F%%2F10.0.2.2%%3A11408%%2Fvod%%2F%s.ts&format=ts&protocol=http&seekmode=byte-range&bitrate=%u&duration=%lu",
                 identity,OPENTE3_VOD_BYTES_PER_MS,(unsigned long)milliseconds);
    else
        snprintf(uri,size,"ipasset://ffmpeg?url=http%%3A%%2F%%2F10.0.2.2%%3A11408%%2Fvod%%2F%s.ts&format=ts&protocol=http&duration=0",identity);
}

/* The firmware's VOD UI sends a native channel carrying its asset ID. The
 * Premiere's RF VOD node cannot open Jellyfin; select the original IP provider
 * at this transport boundary, retaining its original fullscreen session/OSD. */
static int vod_channel_store(const void *channel,const char *identity);
static unsigned long jellyfin_vod_request(void *client,void *request,
        unsigned long (*play)(void*,void*),unsigned long (*kind)(const void*),int *handled)
{
    typedef const char *(*Utf8)(const void*);
    typedef void (*Create)(void**,void*,unsigned long);
    typedef void (*Assign)(void*,const char*);
    typedef void (*Release)(void*);
    *handled=0;
    const uint8_t *channel=*(void**)((uint8_t*)request+16);
    if(!channel || kind(channel)!=0x280a0)return 0;
    const uint8_t *vod=*(void**)(channel+96);
    if(!vod || kind(vod)!=172225)return 0;
    Utf8 utf8=(Utf8)firmware_symbol("/lib/libtmk.so","_ZNK9TmkString4Utf8Ev");
    const char *asset=utf8?utf8(vod+16):NULL;
    /* The firmware sends the native broadband offer ID here (tivo:of.*),
       which is intentionally the same opaque ID registered for its asset. */
    if(!asset || (strncmp(asset,"tivo:as.",8) && strncmp(asset,"tivo:of.",8))) {
        size_t length=asset?strlen(asset):0,shown=length<64?length:64;
        fprintf(stderr,"OPENTE3_VOD_TRANSPORT_UNMAPPED asset_len=%zu asset_hex=",length);
        for(size_t i=0;i<shown;i++)fprintf(stderr,"%02x",(unsigned char)asset[i]);
        fputc('\n',stderr);return 0;
    }
    char *end;unsigned long number=strtoul(asset+8,&end,10);
    if(*end || number<0x20000000UL || number>=0x40000000UL)return 0;
    FILE *file=fopen("/etc/opente3-jellyfin-vod-map.tsv","r");if(!file)return 0;
    char line[160],identity[33]={0};unsigned duration=0;uint32_t resume_ms=0;
    while(fgets(line,sizeof line,file)) {
        /* Never parse a truncated prefix or the remainder as a fresh row. */
        if(!strchr(line,'\n') && strlen(line)==sizeof line-1) {
            while(fgets(line,sizeof line,file) && !strchr(line,'\n')){}
            continue;
        }
        unsigned long id;char candidate[33];unsigned length;
        if(sscanf(line,"%lu %32[0-9a-f] %u",&id,candidate,&length)==3 && id==number && strlen(candidate)==32) {
            memcpy(identity,candidate,33);duration=length;
            /* The optional fourth column is the exact permitted catalogue
             * account/item bookmark in ms. Legacy rows still play from zero.
             * Accept only a complete decimal token within the native LONG. */
            char saved[12],extra;
            if(sscanf(line,"%lu %32[0-9a-f] %u %11[0-9] %c",&id,candidate,&length,saved,&extra)==4) {
                unsigned long value=strtoul(saved,NULL,10);
                if(value && value<=0x7fffffffUL && (unsigned long long)value<(unsigned long long)duration*1000ULL)
                    resume_ms=(uint32_t)value;
            }
            break;
        }
    }
    fclose(file);if(!identity[0])return 0;
    /* Original all.tvbin 172225 plus libtvbustmk SizeAndAlignmentOfMember
     * 0x181d4: STRING/LONG/ENUM size+alignment 4; optional BOOL size 2,
     * alignment 1. After assetId + optional body/equipment/assetType,
     * startAtSavedPlayPosition has presence/value at +0x2c/+0x2d.
     * Honor only the original Resume choice; From beginning stays at zero. */
    /* Stock Watch now also requests the saved position when available.
     * An item without a current account-scoped position starts at zero. */
    int resume=vod[0x2c]==1 && vod[0x2d]==1 && resume_ms!=0;
    Create create=(Create)firmware_symbol("/lib/libtvbustmk.so","_ZN14TvIdlStructTmk6CreateEP10TmkMempoolm");
    Assign assign=(Assign)firmware_symbol("/lib/libtmk.so","_ZN9TmkStringaSEPKc");
    Release release=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    if(!create || !assign || !release)return 0;
    void *replacement=NULL;create(&replacement,*(void**)((uint8_t*)client+4),0x2a305);
    if(!replacement)return 0;
    char uri[300];jellyfin_vod_uri(uri,sizeof uri,identity,duration);
    if(resume) {
        /* The IP-controller path retains positionMs but does not pass it to
         * this provider. Its original Initialize/Demuxer::Open consumes the
         * outer start option in milliseconds before opening its reader. */
        size_t used=strlen(uri);
        int count=snprintf(uri+used,sizeof uri-used,"&start=%u",resume_ms);
        if(count<0 || (size_t)count>=sizeof uri-used) {
            release(replacement);*handled=1;return 0xffffUL;
        }
    }
    assign((uint8_t*)replacement+16,uri);
    if(resume) {
        /* OutputState::PlayIpStream 0x1ff01e8 reads positionMs presence
         * +0x1c/value +0x20 and passes milliseconds to the original provider.
         * No synthetic play key, automatic resume, or HTTP route is needed. */
        memcpy((uint8_t*)replacement+0x20,&resume_ms,sizeof resume_ms);
        *((uint8_t*)replacement+0x1c)=1;
    }
    vod_channel_store(channel,identity);
    vod_generation_publish(identity);
    fprintf(stderr,"OPENTE3_JELLYFIN_VOD_IP_PLAYER asset=%lu duration=%u start_ms=%u\n",number,duration,resume?resume_ms:0);
    *handled=1;unsigned long status=play(client,replacement);release(replacement);return status;
}

/* The provider publishes one row per Jellyfin DVR item:
 * "<trio number> <legacy object id> <media uuid> <seconds>". Trio numbers are
 * 0x40000000-0x4fffffff, below strtol's 2^31 bound in TrioIdToRecordingId. */
static int jellyfin_recording_lookup(unsigned long long wanted,unsigned long *low,
        char identity[33],unsigned *duration)
{
    FILE *file=fopen("/etc/opente3-jellyfin-recording-map.tsv","r");
    if(!file)return 0;
    char line[160];int found=0;
    const unsigned long high_word=(unsigned long)(wanted>>32),low_word=(unsigned long)(wanted&0xffffffffULL);
    for(unsigned count=0;count<10000 && fgets(line,sizeof line,file);++count) {
        unsigned long candidate_low;unsigned long long candidate_full;
        char candidate[33];unsigned candidate_duration;
        if(sscanf(line,"%lu %llu %32[0-9a-f] %u",&candidate_low,&candidate_full,candidate,&candidate_duration)!=4 ||
           strlen(candidate)!=32 || candidate_low<0x40000000UL || candidate_low>=0x50000000UL)continue;
        /* idRecording comes from StringToObjectId("<n>/-1"); accept the trio
           number in either 32-bit half, or the provider's legacy full ID. */
        if(wanted==candidate_low || wanted==candidate_full ||
           high_word==candidate_low || low_word==candidate_low) {
            if(low)*low=candidate_low;
            if(duration)*duration=candidate_duration;
            if(identity)memcpy(identity,candidate,33);
            found=1;break;
        }
    }
    fclose(file);return found;
}

static int jellyfin_trio_number(const char *value,unsigned long *number)
{
    if(!value)return 0;
    /* Like the original (FindString "tivo:rc."), accept namespaced forms such
       as "Recording.tivo.trio.tivo:rc.<n>" passed by the playback segue. */
    const char *trio=strstr(value,"tivo:rc.");
    if(trio)value=trio+8;
    if(*value<'0' || *value>'9')return 0;
    /* Manual parse: the firmware libc predates __isoc23_strtoull. */
    unsigned long long parsed=0;
    for(unsigned digits=0;*value;++value) {
        if(*value<'0' || *value>'9' || ++digits>19)return 0;
        parsed=parsed*10+(unsigned)(*value-'0');
    }
    /* Older provider responses used (18 << 32) | number. */
    if((parsed>>32)==18)parsed&=0xffffffffULL;
    if(parsed<0x40000000ULL || parsed>=0x50000000ULL)return 0;
    if(!jellyfin_recording_lookup(parsed,NULL,NULL,NULL))return 0;
    *number=(unsigned long)parsed;return 1;
}

/* IDA 9.1, tivoapp: DbRecordingUtil::TrioIdToRecordingId(TmkString const&,
 * DbObjectId&) 0x24d3cf0 resolves "tivo:rc.<n>" through the local SQL
 * recording table. Jellyfin DVR items are not local MFS recordings; answer
 * with the DbObjectId form "<n>/-1" (DbObjectId::ToString 0x277e2f4) and
 * leave every other identity to the original function. */
typedef struct { uint32_t id,sub; } OpenTe3ObjectId;
static int (*original_trio_to_recording)(const void*,OpenTe3ObjectId*);
static int jellyfin_trio_to_recording(const void *text,OpenTe3ObjectId *result)
{
    typedef const char *(*Utf8)(const void*);
    static Utf8 utf8;
    if(!utf8)utf8=(Utf8)firmware_symbol("/lib/libtmk.so","_ZNK9TmkString4Utf8Ev");
    unsigned long number;
    if(text && result && utf8 && jellyfin_trio_number(utf8(text),&number)) {
        result->id=(uint32_t)number;result->sub=0xffffffffU;
        static unsigned traced;
        if(traced++<32)fprintf(stderr,"OPENTE3_JELLYFIN_TRIO_RECORDING id=%lu\n",number);
        return 0;
    }
    return original_trio_to_recording(text,result);
}

/* IDA 9.1, tivoapp: TvSqlMarshallers::MarshalRecording(TmkMempool*,
 * ConnectionId,DbObjectId const&,ref<TvDbRecordingTmk>&,bool,bool,eSqlDetail)
 * 0x2505668 opens the local SQL row. For a mapped Jellyfin DVR ID, unmarshal
 * the provider's TvDbRecording (type 170418) through the firmware's own
 * TvMarshalTmk instead; the original playback segue, screen and session then
 * proceed unchanged. */
static int (*original_marshal_recording)(void*,int,const OpenTe3ObjectId*,void**,unsigned,unsigned,int);
static int jellyfin_marshal_recording(void *pool,int connection,const OpenTe3ObjectId *id,
        void **slot,unsigned first,unsigned second,int detail)
{
    if(pool && id && slot && id->sub==0xffffffffU && id->id>=0x40000000U && id->id<0x50000000U &&
       jellyfin_recording_lookup(id->id,NULL,NULL,NULL)) {
        typedef unsigned (*Unmarshal)(void*,const void*,unsigned long,void**);
        typedef unsigned long (*Kind)(const void*);
        typedef void (*Release)(void*);
        Unmarshal unmarshal=(Unmarshal)firmware_symbol("/lib/libtvbustmk.so",
            "_ZN12TvMarshalTmk14UnmarshalEventEP10TmkMempoolPKvmR3refI14TvIdlStructTmkE");
        Kind kind=(Kind)firmware_symbol("/lib/libtvbustmk.so","_ZNK14TvIdlStructTmk11IdlStructIdEv");
        Release release=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
        char path[96];snprintf(path,sizeof path,"/etc/opente3-jellyfin-recordings/%lu.idl",(unsigned long)id->id);
        FILE *file=unmarshal && kind && release?fopen(path,"rb"):NULL;
        if(file) {
            unsigned char *bytes=malloc(65537);
            size_t count=bytes?fread(bytes,1,65537,file):0;
            fclose(file);
            void *recording=NULL;unsigned status=1;
            if(count && count<=65536)status=unmarshal(pool,bytes,count,&recording);
            free(bytes);
            if(!status && recording && kind(recording)==170418) {
                void *old=*slot;*slot=recording;if(old)release(old);
                static unsigned traced;
                if(traced++<32)fprintf(stderr,"OPENTE3_JELLYFIN_RECORDING_MARSHALLED id=%lu\n",(unsigned long)id->id);
                return 0;
            }
            if(recording)release(recording);
            fprintf(stderr,"OPENTE3_JELLYFIN_RECORDING_DECODE status=%#x id=%lu\n",status,(unsigned long)id->id);
        }
    }
    return original_marshal_recording(pool,connection,id,slot,first,second,detail);
}

/* Redirect exact data words in the executable's .got (multi-GOT), never code
 * bytes or the source image. Calls reach these functions via "la $t9" GOT
 * loads (IDA xrefs), so only the slots holding the original address change. */
static unsigned redirect_section(uintptr_t target,uintptr_t replacement,const char *wanted)
{
    FILE *file=fopen("/proc/self/exe","rb");
    if(!file)file=fopen("/tvbin/tivoapp","rb");
    if(!file)return 0;
    unsigned char header[52];unsigned changed=0;
    if(fread(header,1,sizeof header,file)!=sizeof header || memcmp(header,"\177ELF\1\2",6)){fclose(file);return 0;}
    uint32_t shoff;uint16_t shentsize,shnum,shstrndx;
    memcpy(&shoff,header+32,4);memcpy(&shentsize,header+46,2);memcpy(&shnum,header+48,2);memcpy(&shstrndx,header+50,2);
    if(shentsize!=40 || !shnum || shnum>4096 || shstrndx>=shnum){fclose(file);return 0;}
    unsigned char strings_header[40];
    if(fseek(file,(long)(shoff+40U*shstrndx),SEEK_SET) || fread(strings_header,1,40,file)!=40){fclose(file);return 0;}
    uint32_t names_offset;memcpy(&names_offset,strings_header+16,4);
    long page_size=sysconf(_SC_PAGESIZE);
    for(unsigned i=0;i<shnum;i++) {
        unsigned char section[40];char name[16]={0};
        if(fseek(file,(long)(shoff+40U*i),SEEK_SET) || fread(section,1,40,file)!=40)break;
        uint32_t name_index,address,size;
        memcpy(&name_index,section,4);memcpy(&address,section+12,4);memcpy(&size,section+20,4);
        if(fseek(file,(long)(names_offset+name_index),SEEK_SET) || !fread(name,1,sizeof name-1,file))continue;
        if(strcmp(name,wanted) || !address || size>0x400000)continue;
        for(uint32_t offset=0;offset+4<=size;offset+=4) {
            uintptr_t *slot=(uintptr_t*)(uintptr_t)(address+offset);
            if(*slot!=target)continue;
            uintptr_t page=(uintptr_t)slot&~((uintptr_t)page_size-1);
            if(mprotect((void*)page,page_size,PROT_READ|PROT_WRITE))continue;
            *slot=replacement;changed++;
        }
    }
    fclose(file);return changed;
}
static unsigned redirect_got(uintptr_t target,uintptr_t replacement)
{
    return redirect_section(target,replacement,".got");
}

#include "vod_miniplayer.h"
#include "vod_return.h"
#include "vod_channel.h"
#include "live_playback_transition.h"
#include "live_playback_channel.h"
#include "hpk_input_readiness.h"

/* Original Channel List changes are asynchronous in SQL. Mirror only the
 * RECEIVED bit for the local body at the native request boundary. IDA 9.1:
 * HandleSetBits 0x2641ac0 reads id+16, mask+24, value+28, body flag+32/id+40.
 * Nothing in the original request or database is changed by this hook. */
static int (*original_set_bits)(void*,void*);
static int mirror_channel_visibility(void *self,void *event)
{
    if(event) {
        unsigned char *p=event;uint32_t mask,value;unsigned long long id,body=0;
        memcpy(&id,p+16,8);memcpy(&mask,p+24,4);memcpy(&value,p+28,4);
        if(p[32])memcpy(&body,p+40,8);
        if(id && !body && (mask&2)) {
            const char *directory="/run/opente3-channel-visibility";
            mkdir(directory,0755);
            char path[128],temporary[160];static unsigned sequence;
            snprintf(path,sizeof path,"%s/%llu",directory,id);
            snprintf(temporary,sizeof temporary,"%s.%ld.%u.tmp",path,(long)getpid(),__sync_add_and_fetch(&sequence,1));
            FILE *file=fopen(temporary,"w");
            if(file){fprintf(file,"%u\n",!!(value&2));if(!fclose(file))rename(temporary,path);else unlink(temporary);}
        }
    }
    return original_set_bits(self,event);
}

__attribute__((constructor)) static void install_channel_visibility_mirror(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    const uintptr_t address=0x2641ac0;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN30NetAppSqlSessionChannelSetBits13HandleSetBitsEP26TvNpkChannelChangedBitsTmk")!=address)return;
    original_set_bits=(int(*)(void*,void*))address;
    unsigned slots=redirect_got(address,(uintptr_t)mirror_channel_visibility);
    fprintf(stderr,"OPENTE3_CHANNEL_VISIBILITY_MIRROR slots=%u\n",slots);
}

__attribute__((constructor)) static void install_jellyfin_recordings(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    const uintptr_t trio=0x24d3cf0,marshal=0x2505668;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN15DbRecordingUtil19TrioIdToRecordingIdERK9TmkStringR10DbObjectId")!=trio ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN16TvSqlMarshallers16MarshalRecordingEP10TmkMempoolN5TvSql12ConnectionIdERK10DbObjectIdR3refI16TvDbRecordingTmkEbb10eSqlDetail")!=marshal)
        return;
    original_trio_to_recording=(int (*)(const void*,OpenTe3ObjectId*))trio;
    original_marshal_recording=(int (*)(void*,int,const OpenTe3ObjectId*,void**,unsigned,unsigned,int))marshal;
    unsigned first=redirect_got(trio,(uintptr_t)jellyfin_trio_to_recording);
    unsigned second=redirect_got(marshal,(uintptr_t)jellyfin_marshal_recording);
    fprintf(stderr,"OPENTE3_JELLYFIN_RECORDING_SLOTS trio=%u marshal=%u\n",first,second);
}

static int (*original_vod_ready)(void*,unsigned char);
#include "vod_rating.h"
/* Preserve each original key handler, including the recorded-player route
 * used by typed Mind playback. Only a current VOD generation records input. */
#define AUTOPLAY_KEY(name,address) static int name(void *self,void *key) { \
    autoplay_user_input();return ((int(*)(void*,void*))(uintptr_t)(address))(self,key); }
static int autoplay_vod_key(void *self,void *key) {
    autoplay_user_input();vod_rating_before_key(self,key);
    return ((int(*)(void*,void*))(uintptr_t)0xe6935c)(self,key);
}
static int autoplay_vod_key_thunk(void *self,void *key) {
    autoplay_user_input();vod_rating_before_key((uint8_t*)self-32,key);
    return ((int(*)(void*,void*))(uintptr_t)0xe6933c)(self,key);
}
AUTOPLAY_KEY(autoplay_recording_key,0x1549154)
AUTOPLAY_KEY(autoplay_recording_key_thunk,0x1549134)
AUTOPLAY_KEY(autoplay_recording_hd_key,0x110bf5c)
AUTOPLAY_KEY(autoplay_recording_hd_key_thunk,0x110bf3c)
AUTOPLAY_KEY(autoplay_playback_key,0x1538898)
AUTOPLAY_KEY(autoplay_playback_key_thunk,0x1538878)
#undef AUTOPLAY_KEY
static void prepare_jellyfin_vod_showing(void *screen)
{
    if(*(void**)((uint8_t*)screen+808))return;
    /* A resolved provider asset carries a bounded, original IDL showing. */
    typedef unsigned (*Unmarshal)(void*,const void*,unsigned long,void**);
    typedef unsigned long (*Kind)(const void*);
    typedef void (*Release)(void*);
    Unmarshal unmarshal=(Unmarshal)firmware_symbol("/lib/libtvbustmk.so","_ZN12TvMarshalTmk14UnmarshalEventEP10TmkMempoolPKvmR3refI14TvIdlStructTmkE");
    Kind kind=(Kind)firmware_symbol("/lib/libtvbustmk.so","_ZNK14TvIdlStructTmk11IdlStructIdEv");
    Release release=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    char identity[33]={0};FILE *active=fopen("/run/opente3-vod-active","r");
    if(active){fscanf(active,"%32[0-9a-f]",identity);fclose(active);}
    if(strlen(identity)==32 && unmarshal && kind && release){
        char path[128];snprintf(path,sizeof path,"/etc/opente3-jellyfin-vod/%s.idl",identity);
        FILE *file=fopen(path,"rb");
        if(file){
            unsigned char *bytes=malloc(65537);size_t count=bytes?fread(bytes,1,65537,file):0;fclose(file);
            void *value=NULL;unsigned status=1;
            if(count && count<=65536)status=unmarshal(*(void**)((uint8_t*)screen+4),bytes,count,&value);
            free(bytes);
            if(!status && value && kind(value)==0x299b4){
                *(void**)((uint8_t*)screen+808)=value;
                vod_rating_bind(screen,value,identity);
                fprintf(stderr,"OPENTE3_VOD_SHOWING_FROM_PROVIDER\n");return;
            }
            if(value)release(value);
        }
    }
    const uint8_t *arguments=*(void**)((uint8_t*)screen+316);
    if(!arguments || !arguments[24])return;
    typedef void (*Create)(void**,void*,unsigned long);
    typedef void (*Assign)(void*,const void*);
    Create create=(Create)firmware_symbol("/lib/libtvbustmk.so","_ZN14TvIdlStructTmk6CreateEP10TmkMempoolm");
    Assign assign=(Assign)firmware_symbol("/lib/libtmk.so","_ZN9TmkStringaSERKS_");
    if(!create || !assign)return;
    void *showing=NULL,*program=NULL,*pool=*(void**)((uint8_t*)screen+4);
    create(&showing,pool,0x299b4);create(&program,pool,0x299b1);
    if(!showing || !program){if(release){if(showing)release(showing);if(program)release(program);}return;}
    /* Same original WatchVod argument-to-showing conversion used by its
       engineering metadata path, now also for a resolved Jellyfin IP asset. */
    assign((uint8_t*)program+284,arguments+28);
    if(arguments[40]){*((uint8_t*)program+92)=1;assign((uint8_t*)program+96,arguments+44);}
    if(arguments[48])memcpy((uint8_t*)showing+40,arguments+56,8);
    *(void**)((uint8_t*)showing+72)=program;
    *(void**)((uint8_t*)screen+808)=showing;
    vod_rating_bind(screen,showing,identity);
    if(arguments[64])assign((uint8_t*)screen+812,arguments+68);
    fprintf(stderr,"OPENTE3_VOD_SHOWING_FROM_NATIVE_ARGUMENTS\n");
}
static int jellyfin_vod_ready(void *screen,unsigned char ready)
{
    if(ready && jellyfin_vod_active()) {
        vod_return_capture(screen);
        prepare_jellyfin_vod_showing(screen);
    }
    int result=original_vod_ready(screen,ready);
    if(ready && jellyfin_vod_active()){
        typedef void (*Get)(void**,void*);
        typedef int (*Create)(void*);
        Get get=(Get)dlsym(RTLD_DEFAULT,"_ZN21TvVideoPlaybackScreen23GetOutputListenerClientEv");
        void *listener=NULL,*info=NULL;
        if(get)get(&listener,screen);
        if(listener){
            uintptr_t *vt=*(uintptr_t**)listener;
            int type=((int(*)(void*))vt[14])(listener);
            ((Get)vt[12])(&info,listener);
            long long duration=0;if(info)memcpy(&duration,(uint8_t*)info+32,8);
            fprintf(stderr,"OPENTE3_VOD_WIDGET_READY type=%d duration=%lld\n",type,duration);
            typedef void (*Release)(void*);
            Release release=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
            if(info && release)release(info);
            if(release)release(listener);
        }
        Create create=(Create)dlsym(RTLD_DEFAULT,"_ZN10TvWatchVod24CreateWidgetsIfDataReadyEv");
        if(create)create(screen);
    }
    return result;
}

__attribute__((constructor)) static void install_jellyfin_vod_metadata(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    const uintptr_t expected=0x23c5314;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN7TvUiCap27FEngrForceShowingInWatchVodEv")!=expected)return;
    original_vod_forced_showing=(unsigned char(*)(void))expected;
    unsigned slots=redirect_got(expected,(uintptr_t)jellyfin_vod_forced_showing);
    static const struct {const char *name;uintptr_t address,replacement;} keys[]={
        {"_ZN10TvWatchVod15ProcessKeyEventEP10SiKeyEvent",0xe6935c,(uintptr_t)autoplay_vod_key},
        {"_ZThn32_N10TvWatchVod15ProcessKeyEventEP10SiKeyEvent",0xe6933c,(uintptr_t)autoplay_vod_key_thunk},
        {"_ZN20TvWatchRecordingBase15ProcessKeyEventEP10SiKeyEvent",0x1549154,(uintptr_t)autoplay_recording_key},
        {"_ZThn32_N20TvWatchRecordingBase15ProcessKeyEventEP10SiKeyEvent",0x1549134,(uintptr_t)autoplay_recording_key_thunk},
        {"_ZN24TvWatchRecordingHdScreen15ProcessKeyEventEP10SiKeyEvent",0x110bf5c,(uintptr_t)autoplay_recording_hd_key},
        {"_ZThn32_N24TvWatchRecordingHdScreen15ProcessKeyEventEP10SiKeyEvent",0x110bf3c,(uintptr_t)autoplay_recording_hd_key_thunk},
        {"_ZN21TvVideoPlaybackScreen15ProcessKeyEventEP10SiKeyEvent",0x1538898,(uintptr_t)autoplay_playback_key},
        {"_ZThn32_N21TvVideoPlaybackScreen15ProcessKeyEventEP10SiKeyEvent",0x1538878,(uintptr_t)autoplay_playback_key_thunk}};
    for(unsigned i=0;i<sizeof keys/sizeof *keys;i++) {
        if((uintptr_t)dlsym(RTLD_DEFAULT,keys[i].name)!=keys[i].address)continue;
        slots+=redirect_got(keys[i].address,keys[i].replacement);
        slots+=redirect_section(keys[i].address,keys[i].replacement,".data.rel.ro");
    }
    const uintptr_t ready=0xe6a938;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN10TvWatchVod24ProcessOutputReadyChangeEb")==ready){
        original_vod_ready=(int(*)(void*,unsigned char))ready;
        slots+=redirect_got(ready,(uintptr_t)jellyfin_vod_ready);
        uintptr_t *table=dlsym(RTLD_DEFAULT,"_ZTV10TvWatchVod");
        long page=sysconf(_SC_PAGESIZE);
        for(unsigned i=2;table && i<180;i++)if(table[i]==ready &&
            !mprotect((void*)((uintptr_t)(table+i)&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE)){
            table[i]=(uintptr_t)jellyfin_vod_ready;slots++;
        }
    }
    fprintf(stderr,"OPENTE3_VOD_METADATA_CAP slots=%u\n",slots);
}

/* Original tivoapp CreatePlayRecordingRequest 0x1531900 writes the last
 * TvDbBookmark.time nanoseconds to request+0x20/+0x24 at 0x15319ec/f0 and
 * sets tOffset's presence byte +0x18 at 0x15319f4. From beginning bypasses
 * those stores. Honor that original choice; never infer Resume from a file. */
static uint32_t jellyfin_recording_start_ms(const void *request,unsigned duration)
{
    if(!request || ((const uint8_t*)request)[0x18]!=1)return 0;
    int64_t nanoseconds=0;memcpy(&nanoseconds,(const uint8_t*)request+0x20,sizeof nanoseconds);
    if(nanoseconds<=0)return 0;
    uint64_t milliseconds=(uint64_t)nanoseconds/1000000ULL;
    return milliseconds && milliseconds<=0x7fffffffULL && milliseconds<(uint64_t)duration*1000ULL
        ?(uint32_t)milliseconds:0;
}

static unsigned long jellyfin_recording_request(void *client,void *request,
        unsigned long (*play)(void*,void*),int *handled)
{
    typedef void (*Create)(void**,void*,unsigned long);
    typedef void (*Assign)(void*,const char*);
    typedef void (*Release)(void*);
    *handled=0;
    uint64_t recording_id=0;
    memcpy(&recording_id,(uint8_t*)request+16,sizeof recording_id);
    fprintf(stderr,"OPENTE3_MYSHOWS_PLAY_REQUEST id=%llu\n",(unsigned long long)recording_id);
    unsigned long low=0;unsigned duration=0;
    char identity[33]={0};
    if(!jellyfin_recording_lookup(recording_id,&low,identity,&duration)) {
        fprintf(stderr,"OPENTE3_MYSHOWS_PLAY_UNMAPPED id=%llu\n",(unsigned long long)recording_id);
        return 0;
    }
    vod_generation_clear();
    Create create=(Create)firmware_symbol("/lib/libtvbustmk.so","_ZN14TvIdlStructTmk6CreateEP10TmkMempoolm");
    Assign assign=(Assign)firmware_symbol("/lib/libtmk.so","_ZN9TmkStringaSEPKc");
    Release release=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    if(!create || !assign || !release)return 0;
    void *replacement=NULL;create(&replacement,*(void**)((uint8_t*)client+4),0x2a305);
    if(!replacement)return 0;
    char uri[300];jellyfin_vod_uri(uri,sizeof uri,identity,duration);
    uint32_t start_ms=jellyfin_recording_start_ms(request,duration);
    if(start_ms){
        size_t used=strlen(uri);
        int count=snprintf(uri+used,sizeof uri-used,"&start=%u",start_ms);
        if(count<0 || (size_t)count>=sizeof uri-used){release(replacement);*handled=1;return 0xffffUL;}
        /* Same original PlayIpStream optional positionMs as the VOD route. */
        memcpy((uint8_t*)replacement+0x20,&start_ms,sizeof start_ms);
        *((uint8_t*)replacement+0x1c)=1;
    }
    char showing_path[128];
    snprintf(showing_path,sizeof showing_path,"/etc/opente3-jellyfin-vod/%s.idl",identity);
    if(autoplay_next_vod(identity) || !access(showing_path,R_OK)) {
        vod_generation_publish(identity);
    }
    fprintf(stderr,"OPENTE3_JELLYFIN_MYSHOWS_IP_PLAYER id=%lu duration=%u start_ms=%u\n",low,duration,start_ms);
    assign((uint8_t*)replacement+16,uri);
    *handled=1;unsigned long status=play(client,replacement);release(replacement);return status;
}

unsigned long opente3_play_video(void *client,void *request)
    __asm__("_ZN19TvVideoPlayerClient9PlayVideoEP14TvIdlStructTmk");
unsigned long opente3_play_video(void *client,void *request)
{
    typedef unsigned long (*Play)(void*,void*);
    typedef unsigned long (*Kind)(const void*);
    typedef void (*Create)(void**,void*,unsigned long);
    typedef void (*Assign)(void*,const char*);
    typedef void (*Release)(void*);
    Play play=(Play)dlsym(RTLD_NEXT,"_ZN19TvVideoPlayerClient9PlayVideoEP14TvIdlStructTmk");
    if(!play)abort();
    const char *offline=getenv("OPENTE3_LINUX_USER");
    if(!offline)offline=getenv("OPENTE3_OFFLINE_MALTA");
    if(!request || !offline || strcmp(offline,"1") ||
       access("/run/opente3-jellyfin-live-tv-authorized",F_OK))return play(client,request);
    Kind kind=(Kind)firmware_symbol("/lib/libtvbustmk.so","_ZNK14TvIdlStructTmk11IdlStructIdEv");
    if(!kind)return play(client,request);
    unsigned long type=kind(request);
    static unsigned traced;
    if(traced++<16)fprintf(stderr,"OPENTE3_MEDIA_PLAY_REQUEST kind=%#lx\n",type);
    if(type==0x29f83) {
        int handled=0;unsigned long status=jellyfin_vod_request(client,request,play,kind,&handled);
        if(handled)return status;
    }
    if(type==0x17019) {
        int handled=0;unsigned long status=jellyfin_recording_request(client,request,play,&handled);
        if(handled)return status;
    }
    const int current=type==172479;
    if(type!=0x17011 && !current)return play(client,request);
    if(current) {
        typedef unsigned char (*InScreen)(void);
        InScreen guide=(InScreen)dlsym(RTLD_DEFAULT,"_ZN12TvVideoUtils14FInGuideScreenEv");
        InScreen live=(InScreen)dlsym(RTLD_DEFAULT,"_ZN12TvVideoUtils15FInLiveTvScreenEv");
        const int in_guide=guide && guide(),in_live=live && live();
        fprintf(stderr,"OPENTE3_CURRENT_CONTEXT guide=%d live=%d\n",in_guide,in_live);
        /* PlayCurrent requests no replacement channel in any screen. The
           original URI may remain the shared output while WatchLive opens.
           A real PlayLive commits its own original linear StreamChange. */
        if(vod_miniplayer_has_generation())return play(client,request);
        if(!in_guide && !in_live)return play(client,request);
    }
    /* IDA HandlePlayLive 0x1fc92c0: nullable channel ref at +20.
       LoadValuesFromChannelDefinition 0x2646468: optional packed
       TvChannelNumber at +56/+60, major in the low 16 bits. */
    const uint8_t *channel=current?NULL:*(void**)((uint8_t*)request+20);
    unsigned major=0,minor=0;
    char identity[33];
    if(channel){
        if(kind(channel)!=0x280a0 || !channel[56])return play(client,request);
        uint32_t number;memcpy(&number,channel+60,4);
        major=number&65535;minor=number>>31 ? (number>>16)&32767 : 0;
        if(!channel_identity(major,minor,identity))return play(client,request);
    }else{
        /* The original WatchLive UI intentionally asks for its current
         * channel without embedding it. The virtual board has no RF tuner,
         * so let its IP player reuse the Guide's selected channel. Recheck
         * the authorized channel map in case the inventory has changed. */
        if(!recent_live_channel(&major,&minor,identity) &&
           !first_live_channel(&major,&minor,identity)){
            fprintf(stderr,"OPENTE3_PLAY_LIVE_NO_SELECTED_CHANNEL pid=%ld\n",(long)getpid());
            return play(client,request);
        }
        fprintf(stderr,"OPENTE3_PLAY_LIVE_RECENT_CHANNEL pid=%ld number=%u.%u\n",(long)getpid(),major,minor);
    }
    remember_live_channel(major,minor,identity);
    /* The original PlayLive/PlayCurrent requests attach the firmware's
       rolling tuner recording. A URI player has no live-cache history. */
    if(native_live_tuners_enabled()) {
        fprintf(stderr,"OPENTE3_NATIVE_LIVE_PLAYER channel=%u.%u kind=%#lx\n",major,minor,type);
        if(!current && !channel){
            void *bound=native_null_live_request(client,request,major,minor,identity);
            if(bound){
                unsigned long result=play(client,bound);
                native_live_channel_ops.release(bound);return result;
            }
        }
        return play(client,request);
    }
    Create create=(Create)firmware_symbol("/lib/libtvbustmk.so","_ZN14TvIdlStructTmk6CreateEP10TmkMempoolm");
    Assign assign=(Assign)firmware_symbol("/lib/libtmk.so","_ZN9TmkStringaSEPKc");
    void *tmk=dlopen("/lib/libtmk.so",RTLD_LAZY);
    Release release=tmk?(Release)dlsym(tmk,"_ZN7TmkCore7DownRefEv"):NULL;
    if(!create || !assign || !release)return play(client,request);
    /* Start through the original player session so it owns the IP provider.
     * PlayCurrent can attach to a controller still owned by the departing
     * preview client; closing that client then closes the stream underneath
     * the new fullscreen screen. */
    void *replacement=NULL;create(&replacement,*(void**)((uint8_t*)client+4),0x2a305);
    if(!replacement)return play(client,request);
    {
        char uri[256];
        snprintf(uri,sizeof uri,"ipasset://ffmpeg?url=http%%3A%%2F%%2F10.0.2.2%%3A11408%%2Flive%%2F%s.ts&format=ts&protocol=http&duration=0",identity);
        assign((uint8_t*)replacement+16,uri);
    }
    vod_generation_clear();
    fprintf(stderr,"OPENTE3_JELLYFIN_IP_PLAYER channel=%u.%u\n",major,minor);
    unsigned long result=play(client,replacement);
    release(replacement);
    return result;
}

/* Mini guide (TvMiniGuideHdWidget, tivoapp 20.7.4d).
 *
 * Enter (0x15db844) starts the guide on the billboard item
 * bbidMediaLastChannelOnOutput: it keeps that channel at this+0x164 and calls
 * vtable +0x80 with it. The RF tuner path that publishes the billboard is
 * bypassed by the Jellyfin live transport, so the mini guide opened at the
 * first channel. Start it on the live channel playing now (live_channel stays
 * the last picked channel while On Demand or My Shows play).
 *
 * TvUiCap::GetMiniGuideOverRecordedAndStreaming (0x23c5514) is the service
 * capability that lets Select open the mini guide over recordings and
 * streams; TiVo's service granted it per box.
 *
 * Only a vtable slot and GOT entries change, each checked first.
 */
static void (*original_mini_guide_enter)(void*);
static uint32_t native_channel_number(const uint8_t *channel){uint32_t number;memcpy(&number,channel+60,4);return number;}
static void mini_guide_enter(void *self)
{
    original_mini_guide_enter(self);
    void *channel=live_channel;
    void **slot=(void**)((uint8_t*)self+0x164);
    const uint8_t *shown=*slot;
    static unsigned traced;
    if(traced++<6)fprintf(stderr,"OPENTE3_MINIGUIDE_ENTER live=%d shown=%d\n",channel!=NULL,shown!=NULL);
    typedef void (*Release)(void*);
    Release down=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    if(!down)return;
    int owned=0;
    if(!channel && shown) {
        /* Another process tuned it: load the live (or last picked) channel
           named in /run/opente3-live-channel, in the shown channel's pool. */
        unsigned major,minor;char identity[33];
        if(!recent_live_channel(&major,&minor,identity))return;
        const uint32_t number=native_channel_number(shown);
        if(shown[56] && (number&65535)==major && (number>>31?(number>>16)&32767:0)==minor)return;
        channel=read_native_channel(*(void**)((uint8_t*)shown+4),major,minor);
        if(!channel)return;
        owned=1;
    }
    if(!channel || !((uint8_t*)channel)[56]){if(owned)down(channel);return;}
    if(shown && shown[56] && native_channel_number(shown)==native_channel_number(channel)){if(owned)down(channel);return;}
    if(!owned)__atomic_add_fetch((uint32_t*)((uint8_t*)channel+8),1,__ATOMIC_SEQ_CST);
    *slot=channel;if(shown)down((void*)shown);
    void (**table)(void*,void*)=*(void(***)(void*,void*))self;
    table[0x80/sizeof(void*)](self,channel);
    const uint32_t number=native_channel_number(channel);
    fprintf(stderr,"OPENTE3_MINIGUIDE_START channel=%u.%u replaced=%d\n",
            number&65535,number>>31?(number>>16)&32767:0,shown!=NULL);
}
static unsigned char mini_guide_over_recordings(void){return 1;}
/* TvBannerControlHd::OnSelect (0x1570914): for non-live content (+0x334 != 2)
   it enters guide mode only with the capability above, but the recording and
   VOD screens never display the banner afterwards, leaving an invisible mini
   guide that took the next Select. Display it the way Live TV's banner does
   (TvBannerControlHd::DisplayBanner, 0x156f64c). */
static int (*original_banner_select)(void*);
static int banner_select(void *self)
{
    return vod_miniplayer_banner_select(self,original_banner_select,(void(*)(void*))0x156f64cu);
}
__attribute__((constructor)) static void install_mini_guide(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    unsigned slots=0,entries=0;
    const uintptr_t capability=0x23c5514;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN7TvUiCap36GetMiniGuideOverRecordedAndStreamingEv")==capability)
        slots=redirect_got(capability,(uintptr_t)mini_guide_over_recordings);
    const uintptr_t enter=0x15db844;
    uintptr_t *table=dlsym(RTLD_DEFAULT,"_ZTV19TvMiniGuideHdWidget");
    if(table && (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN19TvMiniGuideHdWidget5EnterEv")==enter) {
        original_mini_guide_enter=(void(*)(void*))enter;
        long page=sysconf(_SC_PAGESIZE);
        for(unsigned i=2;i<200;i++)if(table[i]==enter &&
            !mprotect((void*)((uintptr_t)(table+i)&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE)){
            table[i]=(uintptr_t)mini_guide_enter;entries++;
        }
        /* The banner also calls Enter directly through two GOT slots. */
        entries+=redirect_got(enter,(uintptr_t)mini_guide_enter);
    }
    unsigned select=0;
    const uintptr_t on_select=0x1570914;
    uintptr_t *banner=dlsym(RTLD_DEFAULT,"_ZTV17TvBannerControlHd");
    if(slots && banner && (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN17TvBannerControlHd8OnSelectEv")==on_select &&
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN17TvBannerControlHd13DisplayBannerEv")==0x156f64cu) {
        original_banner_select=(int(*)(void*))on_select;
        long page=sysconf(_SC_PAGESIZE);
        for(unsigned i=2;i<400;i++)if(banner[i]==on_select &&
            !mprotect((void*)((uintptr_t)(banner+i)&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE)){
            banner[i]=(uintptr_t)banner_select;select++;
        }
        select+=redirect_got(on_select,(uintptr_t)banner_select);
    }
    fprintf(stderr,"OPENTE3_MINIGUIDE_HOOK capability_slots=%u enter=%u select=%u\n",slots,entries,select);
}

#include "jellyfin_subtitles.h"

/* Native tuner DVR: recording keys without the TiVo crypto chip.
 * TvCryptoManager::SetupMasterKeysNoRetry (0x24f4bd8) obtains its machine,
 * signing and ticket keys from ScramblerKey::CreateMachineKey /
 * DecryptMachineKey (0x26ba0c8 / 0x26ba0ac), which talk to the board's 7816
 * crypto chip (open_crypto). This box has none, so every key stayed null and
 * the live-cache recording's DRM signature (GenerateMasterHmacSha1, 0x24f4328)
 * crashed TvRecorderActivity. Supply box-local random keys instead, stored in
 * the firmware's own DbMediaState as "OT3K"+key. A blob wrapped by an original
 * chip cannot be unwrapped here; derive a stable key from it instead. */
typedef void (*ByteStringSetLength)(void*,unsigned);
typedef void (*ByteStringSetBytes)(void*,unsigned,unsigned,const unsigned char*);
typedef void (*ByteStringGetBytes)(void*,unsigned,unsigned,unsigned char*);
static ByteStringSetLength byte_string_set_length;
static ByteStringSetBytes byte_string_set_bytes;
static ByteStringGetBytes byte_string_get_bytes;

static void store_key(void *target,const unsigned char *bytes,unsigned length)
{
    byte_string_set_length(target,length);byte_string_set_bytes(target,0,length,bytes);
}

static int opente3_create_machine_key(void *key,void *wrapped)
{
    unsigned char value[16],blob[20]={'O','T','3','K'};
    FILE *random=fopen("/dev/urandom","rb");
    size_t got=random?fread(value,1,sizeof value,random):0;
    if(random)fclose(random);
    if(got!=sizeof value)return 2031617;
    memcpy(blob+4,value,sizeof value);
    store_key(key,value,sizeof value);store_key(wrapped,blob,sizeof blob);
    fprintf(stderr,"OPENTE3_MACHINE_KEY created\n");
    return 0;
}

static int opente3_decrypt_machine_key(void *wrapped,void *key)
{
    unsigned length=*(unsigned*)((unsigned char*)wrapped+16);
    if(!length || length>4096)return 2031618;
    unsigned char *blob=malloc(length);if(!blob)return 2031617;
    byte_string_get_bytes(wrapped,0,length,blob);
    unsigned char value[16];
    if(length==20 && !memcmp(blob,"OT3K",4))memcpy(value,blob+4,16);
    else {
        /* FNV-1a over the original blob, expanded to 16 bytes. */
        for(unsigned lane=0;lane<4;lane++){
            uint32_t hash=2166136261u^lane;
            for(unsigned i=0;i<length;i++){hash^=blob[i];hash*=16777619u;}
            memcpy(value+4*lane,&hash,4);
        }
    }
    free(blob);store_key(key,value,sizeof value);
    return 0;
}

__attribute__((constructor)) static void install_machine_keys(void)
{
    /* Not only for the native tuner DVR: a fresh install's VHD can hold the
     * original box's recordings, and loading the schedule cache computes
     * their DRM signatures (GenerateMasterHmacSha1) with these keys. With
     * null keys myworld crashed and rebooted forever on "Almost there". */
    if(!getenv("OPENTE3_LINUX_USER"))return;
    const uintptr_t create=0x26ba0c8,decrypt=0x26ba0ac;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN12ScramblerKey16CreateMachineKeyER13TmkByteStringS1_")!=create ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN12ScramblerKey17DecryptMachineKeyER13TmkByteStringS1_")!=decrypt)return;
    byte_string_set_length=(ByteStringSetLength)firmware_symbol("/lib/libtmk.so","_ZN13TmkByteString9SetLengthEj");
    byte_string_set_bytes=(ByteStringSetBytes)firmware_symbol("/lib/libtmk.so","_ZN13TmkByteString8SetBytesEjjPKh");
    byte_string_get_bytes=(ByteStringGetBytes)firmware_symbol("/lib/libtmk.so","_ZN13TmkByteString8GetBytesEjjPh");
    if(!byte_string_set_length || !byte_string_set_bytes || !byte_string_get_bytes)return;
    unsigned first=redirect_got(create,(uintptr_t)opente3_create_machine_key);
    unsigned second=redirect_got(decrypt,(uintptr_t)opente3_decrypt_machine_key);
    fprintf(stderr,"OPENTE3_MACHINE_KEY_HOOK create=%u decrypt=%u\n",first,second);
}

/* Native tuner DVR: recordings without the board's AES engine.
 * TvMomCryptoGlue::Init (0x25530b0) uses HPK encryption sessions (hardware
 * AES-ECB) for ScrambleKey mode 2; mode 0 is the original firmware's clear
 * path (ShouldUseCrypto false, no HPK session). This box has no AES engine,
 * so session creation failed and media-manager setup crashed. Record clear. */
static int (*original_crypto_glue_init)(void*,int*,int);
static int opente3_crypto_glue_init(void *glue,int *key,int direction)
{
    if(key && *key){
        static int announced;
        if(!announced){fprintf(stderr,"OPENTE3_CLEAR_RECORDING mode=%d\n",*key);announced=1;}
        *key=0;
    }
    return original_crypto_glue_init(glue,key,direction);
}

__attribute__((constructor)) static void install_clear_recordings(void)
{
    const char *tuners=getenv("OPENTE3_NATIVE_TUNERS");
    if(!getenv("OPENTE3_LINUX_USER") || !tuners || strcmp(tuners,"1"))return;
    const uintptr_t init=0x25530b0;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN15TvMomCryptoGlue4InitEPK11ScrambleKeyN24TvMomCryptoGlueInterface15CipherDirectionE")!=init)return;
    original_crypto_glue_init=(int(*)(void*,int*,int))init;
    unsigned entries=0;
    uintptr_t *table=dlsym(RTLD_DEFAULT,"_ZTV15TvMomCryptoGlue");
    long page=sysconf(_SC_PAGESIZE);
    if(table)for(unsigned i=2;i<64;i++)if(table[i]==init &&
        !mprotect((void*)((uintptr_t)(table+i)&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE)){
        table[i]=(uintptr_t)opente3_crypto_glue_init;entries++;
    }
    entries+=redirect_got(init,(uintptr_t)opente3_crypto_glue_init);
    fprintf(stderr,"OPENTE3_CLEAR_RECORDING_HOOK slots=%u\n",entries);
}

/* Native tuner DVR: TvProgramSourcePolicy::FAllowedToRecord (0x1ea86e4,
 * vtable +16 of every program-source policy) is the TiVo service entitlement
 * gate; without it each recording is cancelled with reason 38 just before it
 * starts (FShouldStartRecording 0x1ea7d7c). This box has no TiVo service. */
static int opente3_allowed_to_record(void *policy){(void)policy;return 1;}

__attribute__((constructor)) static void install_allowed_to_record(void)
{
    const char *tuners=getenv("OPENTE3_NATIVE_TUNERS");
    if(!getenv("OPENTE3_LINUX_USER") || !tuners || strcmp(tuners,"1"))return;
    /* The base policy (OnePass/WishList sources) and both overrides. */
    static const struct {uintptr_t address;const char *name;} policies[]={
        {0x1ea86e4,"_ZN21TvProgramSourcePolicy16FAllowedToRecordEv"},
        {0x1ec21a8,"_ZN22TvSingleExplicitPolicy16FAllowedToRecordEv"},
        {0x1eb865c,"_ZN23TvRepeatingManualPolicy16FAllowedToRecordEv"}};
    unsigned slots=0;
    for(unsigned i=0;i<sizeof policies/sizeof *policies;i++){
        if((uintptr_t)dlsym(RTLD_DEFAULT,policies[i].name)!=policies[i].address)continue;
        slots+=redirect_section(policies[i].address,(uintptr_t)opente3_allowed_to_record,".data.rel.ro");
        slots+=redirect_got(policies[i].address,(uintptr_t)opente3_allowed_to_record);
    }
    fprintf(stderr,"OPENTE3_ALLOWED_TO_RECORD_HOOK slots=%u\n",slots);
}

/* Native tuner DVR: answer the TIVOPVR recording controls locally. The
 * switcher's adapted policy reply only reaches sessions it can bind, so the
 * scheduler intermittently refused control 2504 (TvSchedulerSingleExplicit
 * RequestHandler::DoSpigotCheck 0x1dd6458). Other controls are unchanged. */
static int (*original_real_spigot_bool)(const void*,unsigned long);
static int (*original_client_spigot_bool)(const void*,unsigned long);
static int recording_control(unsigned long id)
{
    /* TvSeasonPass uses 3500, legacy TvFuzzySource uses 3502, and modern
     * Wishlist Init creates TvThemePass (0x1ec8140), which uses 3503.
     * DoSpigotCheck (0x1dd7c7c) otherwise rejects OnePass/WishList with
     * 0x2e0069 before the existing local entitlement policy runs. */
    return id==133||id==134||id==507||id==515||id==516||id==3500||id==3502||id==3503||(id>=2500&&id<2540);
}
static int opente3_real_spigot_bool(const void *self,unsigned long id)
{
    return recording_control(id)?1:original_real_spigot_bool(self,id);
}
static int opente3_client_spigot_bool(const void *self,unsigned long id)
{
    return recording_control(id)?1:original_client_spigot_bool(self,id);
}

__attribute__((constructor)) static void install_recording_controls(void)
{
    const char *tuners=getenv("OPENTE3_NATIVE_TUNERS");
    if(!getenv("OPENTE3_LINUX_USER") || !tuners || strcmp(tuners,"1"))return;
    const uintptr_t real=0x1f3e2d8,client=0x2723a4c;
    unsigned slots=0;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZNK21TvRealSpigotInterface7GetBoolEm")==real){
        original_real_spigot_bool=(int(*)(const void*,unsigned long))real;
        slots+=redirect_section(real,(uintptr_t)opente3_real_spigot_bool,".data.rel.ro");
        slots+=redirect_got(real,(uintptr_t)opente3_real_spigot_bool);
    }
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZNK14TvSpigotClient7GetBoolEm")==client){
        original_client_spigot_bool=(int(*)(const void*,unsigned long))client;
        slots+=redirect_got(client,(uintptr_t)opente3_client_spigot_bool);
    }
    fprintf(stderr,"OPENTE3_RECORDING_CONTROLS_HOOK slots=%u\n",slots);
}

/* Native tuner DVR: the recording inputs belong to no setup signal source (the
 * box has no cable/antenna guided setup). TvVideoPolicy::RecordingTunerList
 * removed every input as "not associated" and recordings were DENIED
 * (0x1d0007). Keep the inputs; the remaining original filters still apply. */
static void opente3_keep_inputs(void){}

__attribute__((constructor)) static void install_recording_inputs(void)
{
    const char *tuners=getenv("OPENTE3_NATIVE_TUNERS");
    if(!getenv("OPENTE3_LINUX_USER") || !tuners || strcmp(tuners,"1"))return;
    /* Static members, absent from the dynamic symbol table (IDA 9.1):
     * DisabledExclusiveLocksOrNotAssociated, NotAssociated, RequiresCableCard.
     * Only GOT slots holding exactly these addresses change. */
    static const uintptr_t filters[]={0x1ff9168,0x1ff8ef8,0x1ff88ac};
    unsigned slots=0,found=3;
    for(unsigned i=0;i<3;i++)slots+=redirect_got(filters[i],(uintptr_t)opente3_keep_inputs);
    fprintf(stderr,"OPENTE3_RECORDING_INPUTS_HOOK found=%u slots=%u\n",found,slots);
}

/* Native tuner DVR: no guided-setup/CableCard association ever enables the
 * recording inputs (TvVideoPolicy logged "enabled: N" for all four). Keep
 * them enabled: DisableTuner (0x1fd3c4c) runs EnableTuner (0x1fd3b94), and
 * TvVideoPolicy::FDisabled (0x1ff7d64) reports enabled. */
static int opente3_input_not_disabled(void *input){(void)input;return 0;}

__attribute__((constructor)) static void install_enabled_inputs(void)
{
    const char *tuners=getenv("OPENTE3_NATIVE_TUNERS");
    if(!getenv("OPENTE3_LINUX_USER") || !tuners || strcmp(tuners,"1"))return;
    unsigned slots=redirect_got(0x1fd3c4c,0x1fd3b94);
    slots+=redirect_got(0x1ff7d64,(uintptr_t)opente3_input_not_disabled);
    fprintf(stderr,"OPENTE3_ENABLED_INPUTS_HOOK slots=%u\n",slots);
}

/* Native tuner DVR: recording clip keys without the crypto chip. Recording
 * clips (TvDiskAllocator::AllocateClipForRecordingWriter -> FsStream::Create)
 * need ScramblerKey clip keys, which the 7816 chip creates and wraps, so
 * allocation failed with 0x2e0096. Clips are recorded clear (crypto glue
 * mode 0); supply box-local keys, wrapped as "OT3C"+key. Static members:
 * (machineKey, a, b, extra) per TvCryptoManager 0x24f48c0/0x24f5738/0x24f5948. */
static int clip_random(void *target)
{
    unsigned char value[16];FILE *random=fopen("/dev/urandom","rb");
    size_t got=random?fread(value,1,sizeof value,random):0;if(random)fclose(random);
    if(got!=sizeof value)return 2031617;
    store_key(target,value,sizeof value);return 0;
}
static int clip_wrap(void *clear,void *wrapped)
{
    unsigned length=*(unsigned*)((unsigned char*)clear+16);
    if(!length||length>64)return 2031618;
    unsigned char blob[68]={'O','T','3','C'};
    byte_string_get_bytes(clear,0,length,blob+4);store_key(wrapped,blob,length+4);return 0;
}
static int opente3_create_clip_key(void *machine,void *clear,void *wrapped,void *extra)
{
    (void)machine;(void)extra;
    int status=clip_random(clear);return status?status:clip_wrap(clear,wrapped);
}
static int opente3_encrypt_clip_key(void *machine,void *wrapped,void *clear,void *extra)
{
    (void)machine;(void)extra;return clip_wrap(clear,wrapped);
}
static int opente3_decrypt_clip_key(void *machine,void *wrapped,void *clear,void *extra)
{
    (void)machine;(void)extra;
    unsigned length=*(unsigned*)((unsigned char*)wrapped+16);
    if(!length||length>4096)return 2031618;
    unsigned char *blob=malloc(length);if(!blob)return 2031617;
    byte_string_get_bytes(wrapped,0,length,blob);
    if(length>4 && length<=68 && !memcmp(blob,"OT3C",4))store_key(clear,blob+4,length-4);
    else {
        unsigned char value[16];
        for(unsigned lane=0;lane<4;lane++){uint32_t hash=2166136261u^lane;
            for(unsigned i=0;i<length;i++){hash^=blob[i];hash*=16777619u;}memcpy(value+4*lane,&hash,4);}
        store_key(clear,value,sizeof value);
    }
    free(blob);return 0;
}
/* Static: CreateOneTimeClipKey(TmkByteString &clear) has no machine key. */
static int opente3_one_time_clip_key(void *clear){return clip_random(clear);}

__attribute__((constructor)) static void install_clip_keys(void)
{
    const char *tuners=getenv("OPENTE3_NATIVE_TUNERS");
    if(!getenv("OPENTE3_LINUX_USER") || !tuners || strcmp(tuners,"1"))return;
    if(!byte_string_set_length){
        byte_string_set_length=(ByteStringSetLength)firmware_symbol("/lib/libtmk.so","_ZN13TmkByteString9SetLengthEj");
        byte_string_set_bytes=(ByteStringSetBytes)firmware_symbol("/lib/libtmk.so","_ZN13TmkByteString8SetBytesEjjPKh");
        byte_string_get_bytes=(ByteStringGetBytes)firmware_symbol("/lib/libtmk.so","_ZN13TmkByteString8GetBytesEjjPh");
    }
    if(!byte_string_set_length||!byte_string_set_bytes||!byte_string_get_bytes)return;
    static const struct {uintptr_t address;const char *name;uintptr_t replacement;} keys[]={
        {0x26ba880,"_ZN12ScramblerKey13CreateClipKeyER13TmkByteStringS1_S1_",(uintptr_t)opente3_create_clip_key},
        {0x26b8e90,"_ZN12ScramblerKey14EncryptClipKeyER13TmkByteStringS1_S1_",(uintptr_t)opente3_encrypt_clip_key},
        {0x26b9520,"_ZN12ScramblerKey14DecryptClipKeyER13TmkByteStringS1_S1_",(uintptr_t)opente3_decrypt_clip_key},
        {0x26b8e10,"_ZN12ScramblerKey20CreateOneTimeClipKeyER13TmkByteString",(uintptr_t)opente3_one_time_clip_key}};
    unsigned slots=0;
    for(unsigned i=0;i<4;i++)
        if((uintptr_t)dlsym(RTLD_DEFAULT,keys[i].name)==keys[i].address)slots+=redirect_got(keys[i].address,keys[i].replacement);
    fprintf(stderr,"OPENTE3_CLIP_KEY_HOOK slots=%u\n",slots);
}
