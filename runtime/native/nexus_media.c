/*
 * Idle media endpoints needed to construct the Premiere's display graph.
 * The virtual board has a software OSD and no physical audio/video decoder.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <unistd.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <sys/time.h>

enum {
    invalid_parameter = 2,
    unsupported = 8,
    stc_handle = 0x100,
    audio_decoder_handle = 0x200,
    audio_input_handle = 0x210,
    mixer_handle = 0x220,
    mixer_connector = 0x221,
    silent_output = 0x230,
    playback_handle = 0x240,
    video_decoder_handle = 0x300,
    video_connector = 0x301,
    video_window_handle = 0x310,
    sync_handle = 0x400,
    reserved_slot_base = 0x500,
    playpump_base = 0x700,
    playpump_count = 8,
    playpump_limit = 16 * 1024 * 1024,
    pid_channel_base = 0x1000,
    pid_channels_per_pump = 16,
};

static uint32_t stc_settings[2][0x34 / 4];
static uint8_t video_settings[0x84];
static uint8_t window_settings[2][0x6c];
static uintptr_t window_inputs[2];
static pthread_mutex_t window_inputs_lock = PTHREAD_MUTEX_INITIALIZER;
static uint8_t audio_settings[2][0x16c];
static uint32_t audio_codec_settings[2][2][6];
static uint8_t sync_settings[0x20];
static uint8_t audio_output[0x24];
static uint8_t spdif_settings[0x10];
static uint8_t hdmi_settings[0x48];
static uint8_t hdmi_hdcp_settings[0x49c];
static uintptr_t mixer_inputs[5];
enum { pcm_channels = 3, pcm_capacity = 40960 };
static uint32_t playback_settings[pcm_channels][2];
static uint32_t playback_output[pcm_channels][3];
static uint32_t playback_start[pcm_channels][8];
static uint8_t playback_running[pcm_channels];
static uint8_t playback_buffer[pcm_channels][pcm_capacity];
static double playback_pending[pcm_channels];
static double playback_clock[pcm_channels];
static uint32_t playback_played[pcm_channels];
static uint32_t playback_sequence[pcm_channels];
static int pcm_socket = -1;

static double pcm_now(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1000000000.0;
}

static unsigned int pcm_bytes_per_second(unsigned int index)
{
    const uint8_t *start = (const uint8_t *)playback_start[index];
    return playback_start[index][1] * (playback_start[index][2] / 8) * (start[16] ? 2 : 1);
}

static void pcm_drain(unsigned int index)
{
    const double now = pcm_now();
    /* Hardware exposes FIFO space in DMA-sized updates, not a few bytes on
       every poll. The HPK comfort-noise thread otherwise spins continuously. */
    if (now - playback_clock[index] < 0.010)
        return;
    double bytes = (now - playback_clock[index]) * pcm_bytes_per_second(index);
    if (bytes > playback_pending[index])
        bytes = playback_pending[index];
    if (bytes > 0) {
        playback_pending[index] -= bytes;
        playback_played[index] += (uint32_t)bytes;
    }
    playback_clock[index] = now;
}

static void pcm_send(unsigned int index, const uint8_t *data, unsigned int size)
{
    if (pcm_socket < 0)
        pcm_socket = socket(AF_INET, SOCK_DGRAM | SOCK_NONBLOCK, 0);
    if (pcm_socket < 0)
        return;
    const struct sockaddr_in target = {
        .sin_family = AF_INET, .sin_port = htons(11403), .sin_addr.s_addr = htonl(0x0a000202),
    };
    while (size) {
        unsigned int part = size > 1152 ? 1152 : size;
        uint32_t packet[6 + 1152 / 4];
        packet[0] = htonl(0x4f544155); /* OTAU */
        packet[1] = htonl(index);
        packet[2] = htonl(playback_sequence[index]++);
        packet[3] = htonl(playback_start[index][1]);
        packet[4] = htonl(playback_start[index][2]);
        const uint8_t *start = (const uint8_t *)playback_start[index];
        packet[5] = htonl((start[16] ? 2 : 1) | (start[17] ? 0x100 : 0));
        memcpy(packet + 6, data, part);
        sendto(pcm_socket, packet, 24 + part, MSG_DONTWAIT,
               (const struct sockaddr *)&target, sizeof(target));
        data += part;
        size -= part;
    }
}
static uint32_t reserved_slots;

struct Playpump {
    void *buffer;
    unsigned int capacity;
    uint8_t settings[0x6c];
    uint16_t pids[pid_channels_per_pump];
    uint16_t pid_used;
    int decoder_fd;
    uint32_t decoder_generation;
    unsigned int running;
    uint64_t submitted;
    pthread_mutex_t transport_lock;
};

static struct Playpump playpumps[playpump_count];
static uint32_t playpump_generation;
static struct Playpump *get_playpump(uintptr_t handle);
#include "playpump_readiness.h"
static struct PlaypumpReadiness playpump_readiness[playpump_count];
static int decoder_queue(struct Playpump *,unsigned *,uint64_t *);

/* NEXUS_PlaypumpSettings.dataCallback {callback, context, param} at +0x10
 * (HPK TvHpkOutputNexusApi::PlaypumpOpenLocked). Native recording playback
 * writes one buffer and then waits for it; hardware fires it whenever space
 * is available. Dispatch from our own thread, never inside the API call. */
static pthread_mutex_t playpump_callback_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t playpump_callback_wake = PTHREAD_COND_INITIALIZER;
static int playpump_callback_started;
static uint32_t playpump_callback_generation;
struct PlaypumpCallbackShadow {
    uint32_t tuple[4];
    struct PlaypumpReadyProxy proxy;
    int (*enqueue)(void *);
    unsigned references;
};
static struct PlaypumpCallbackShadow *playpump_shadows[playpump_count];
/* Only native references and copied queue jobs own these tickets. A retired
   registration survives until its last queued proxy runs and rejects its old
   generation. No original callback context or queue node is modified. */
static void playpump_shadow_release(struct PlaypumpCallbackShadow *shadow)
{if(shadow && !--shadow->references)free(shadow);}
static void playpump_ready_proxy(void *context,int parameter)
{
    (void)parameter;struct PlaypumpCallbackShadow *shadow=context;
    int result=playpump_ready_deliver(&shadow->proxy,&playpump_callback_lock);
    pthread_mutex_lock(&playpump_callback_lock);
    static unsigned delivered;
    if(result==1 && !delivered++)
        fprintf(stderr,"OPENTE3_PLAYPUMP_READY_DELIVERED generation=%u kind=%d\n",shadow->proxy.generation,shadow->proxy.kind);
    if(result<0)pthread_cond_signal(&playpump_callback_wake);
    playpump_shadow_release(shadow);
    pthread_mutex_unlock(&playpump_callback_lock);
}
static int playpump_hpk_words(uintptr_t base,unsigned offset,uint32_t a,uint32_t b)
{
    const uint32_t *p=(const uint32_t*)(base+offset);
    return p[0]==a && p[1]==b && p[2]==0x0399e021;
}
/* Caller holds the native callback mutex. SetSettings/Start are invoked under
   the original HPK output lock, so reading its verified registration is safe. */
static void playpump_register_ready(struct Playpump *pump)
{
    unsigned slot=(unsigned)(pump-playpumps);
    playpump_shadow_release(playpump_shadows[slot]);playpump_shadows[slot]=NULL;
    uint32_t generation=++playpump_callback_generation;
    if(!generation)generation=++playpump_callback_generation;
    playpump_ready_begin(&playpump_readiness[slot],generation,pump->running);
    const uint32_t *settings=(const uint32_t*)pump->settings;
    Dl_info location;
    if(!settings[4] || !settings[5] || !dladdr((void*)(uintptr_t)settings[4],&location) ||
       !location.dli_fbase || !location.dli_fname)return;
    const char *name=strrchr(location.dli_fname,'/');name=name?name+1:location.dli_fname;
    uintptr_t base=(uintptr_t)location.dli_fbase;
    if(strcmp(name,"libhpkhl.so") || settings[4]-base!=0xa3cf4 ||
       !playpump_hpk_words(base,0xa3cf4,0x3c1c000c,0x279cef4c) ||
       !playpump_hpk_words(base,0x53dac,0x3c1c0011,0x279cee94) ||
       !playpump_hpk_words(base,0x674a0,0x3c1c0010,0x279cb7a0) ||
       !playpump_hpk_words(base,0x5d394,0x3c1c0010,0x279c58ac))return;
    const uint32_t *info=(const uint32_t*)(uintptr_t)settings[5];
    int kind=info[0]-base==0x67a18?0:info[0]-base==0x67844?1:-1;
    if(kind<0 || !info[1])return;
    void *details=*(void**)((uint8_t*)(uintptr_t)info[1]+644);
    void *lock=details?*(void**)((uint8_t*)details+4):NULL;
    if(!lock)return;
    struct PlaypumpCallbackShadow *shadow=calloc(1,sizeof *shadow);
    if(!shadow)return;
    memcpy(shadow->tuple,info,sizeof shadow->tuple);
    shadow->proxy=(struct PlaypumpReadyProxy){
        .state=&playpump_readiness[slot],.generation=generation,
        .lock=lock,.context=(void*)(uintptr_t)info[1],.parameter=(int)info[2],.kind=kind,
        .try_lock=(int(*)(void*,uint64_t))(base+0x53dac),
        .call_locked=(void(*)(void*,int,int))(base+0x674a0),
        .unlock=(void(*)(void*,const char*,int))(base+0x5d394)};
    shadow->tuple[0]=(uint32_t)(uintptr_t)playpump_ready_proxy;
    shadow->tuple[1]=(uint32_t)(uintptr_t)shadow;
    shadow->enqueue=(int(*)(void*))(uintptr_t)settings[4];shadow->references=1;
    playpump_shadows[slot]=shadow;
    static unsigned announced;
    if(announced++<4)fprintf(stderr,"OPENTE3_PLAYPUMP_READY_PROXY generation=%u kind=%d\n",generation,kind);
}
static int playpump_callbacks_enabled(void)
{
    static int value = -1;
    if (value < 0) value = !access("/dev/nim0", F_OK); /* native tuner DVR */
    return value;
}
static void *playpump_callback_loop(void *unused)
{
    (void)unused;
    for (;;) {
        pthread_mutex_lock(&playpump_callback_lock);
        int pending=0;
        for(unsigned i=0;i<playpump_count;i++)pending|=playpump_readiness[i].armed;
        if (pending) {
            struct timespec until;
            clock_gettime(CLOCK_REALTIME, &until);
            until.tv_nsec += 20000000;
            if (until.tv_nsec >= 1000000000) { until.tv_sec++; until.tv_nsec -= 1000000000; }
            pthread_cond_timedwait(&playpump_callback_wake, &playpump_callback_lock, &until);
        } else pthread_cond_wait(&playpump_callback_wake,&playpump_callback_lock);
        pthread_mutex_unlock(&playpump_callback_lock);
        for (unsigned i = 0; i < playpump_count; i++) {
            struct Playpump *pump = &playpumps[i];
            pthread_mutex_lock(&playpump_callback_lock);
            uint32_t generation=playpump_readiness[i].generation;
            int poll=pump->buffer && pump->running && playpump_readiness[i].armed;
            if(!poll){pthread_mutex_unlock(&playpump_callback_lock);continue;}
            unsigned queued;uint64_t played;
            /* Keep the static slot alive through the bounded queue RPC.
               All other decoder-control calls release their transport/control
               locks before taking this callback mutex; Close cancels here
               before it destroys the pump's transport mutex or buffer. */
            if(decoder_queue(pump,&queued,&played)){
                pthread_mutex_unlock(&playpump_callback_lock);continue;
            }
            const uint32_t *word = (const uint32_t *)pump->settings;
            void (*callback)(void *, int) = (void (*)(void *, int))(uintptr_t)word[4];
            void *context=(void *)(uintptr_t)word[5];int parameter=(int)word[6];
            struct PlaypumpCallbackShadow *shadow=playpump_shadows[i];
            int notify=pump->buffer && pump->running && callback &&
                       playpump_ready_take(&playpump_readiness[i],generation,queued,pump->capacity);
            if(notify && shadow)shadow->references++;
            pthread_mutex_unlock(&playpump_callback_lock);
            if(notify) {
                if(shadow) {
                    /* Original queue copies all four words before returning.
                       Its boolean return reports whether a job was queued. */
                    int sent=shadow->enqueue(shadow->tuple);
                    if(!sent) {
                        pthread_mutex_lock(&playpump_callback_lock);
                        if(playpump_readiness[i].generation==generation) {
                            playpump_readiness[i].queued=0;
                            playpump_readiness[i].notified=0;playpump_readiness[i].armed=1;
                        }
                        playpump_shadow_release(shadow);
                        pthread_mutex_unlock(&playpump_callback_lock);
                    }
                } else {
                    callback(context,parameter); /* Unknown callback ABI unchanged. */
                    pthread_mutex_lock(&playpump_callback_lock);
                    if(playpump_readiness[i].generation==generation)playpump_readiness[i].queued=0;
                    pthread_mutex_unlock(&playpump_callback_lock);
                }
            }
        }
    }
    return NULL;
}
static void playpump_data_ready(struct Playpump *pump)
{
    (void)pump;
    if (!playpump_callbacks_enabled()) return;
    pthread_mutex_lock(&playpump_callback_lock);
    if (!playpump_callback_started) {
        pthread_t thread;
        playpump_callback_started = !pthread_create(&thread, NULL, playpump_callback_loop, NULL);
        if (playpump_callback_started) fprintf(stderr, "OPENTE3_PLAYPUMP_CALLBACKS started\n");
    }
    pthread_cond_signal(&playpump_callback_wake);
    pthread_mutex_unlock(&playpump_callback_lock);
}
static void playpump_wait_for_space(struct Playpump *pump)
{
    if(!playpump_callbacks_enabled())return;
    pthread_mutex_lock(&playpump_callback_lock);
    if(pump->running)playpump_ready_arm(&playpump_readiness[pump-playpumps]);
    pthread_mutex_unlock(&playpump_callback_lock);playpump_data_ready(pump);
}
static void playpump_cancel_ready(struct Playpump *pump)
{
    pthread_mutex_lock(&playpump_callback_lock);
    unsigned slot=(unsigned)(pump-playpumps);pump->running=0;
    playpump_ready_cancel(&playpump_readiness[slot]);
    playpump_shadow_release(playpump_shadows[slot]);playpump_shadows[slot]=NULL;
    pthread_mutex_unlock(&playpump_callback_lock);
}
#include "nexus_decode.h"

/* The virtual board has no analogue caption input. Both Nexus readers return
   an empty batch, rather than calling the absent Broadcom kernel driver.
   ABI: original HPK ReadClosedCaptioning, IDA 0x6b9ec. */
int NEXUS_VideoInput_ReadClosedCaption608(uintptr_t input, void *data,
                                        unsigned int capacity, unsigned int *written)
{
    (void)input; (void)data; (void)capacity;
    if (!written)
        return invalid_parameter;
    *written = 0;
    return 0;
}

int NEXUS_VideoInput_ReadClosedCaption708(uintptr_t input, void *data,
                                        unsigned int capacity, unsigned int *written)
{
    return NEXUS_VideoInput_ReadClosedCaption608(input, data, capacity, written);
}

void NEXUS_StcChannel_GetDefaultSettings(unsigned int index, uint32_t *settings)
{
    memset(settings, 0, 0x34);
    settings[0] = index;
    settings[1] = 1;
    ((uint8_t *)settings)[8] = 1;
    settings[3] = UINT32_MAX;
    settings[5] = 8;
    settings[6] = 255;
    settings[8] = 2;
    settings[9] = 1;
    settings[10] = 100;
    settings[12] = 100;
}

uintptr_t NEXUS_StcChannel_Open(unsigned int index, const void *settings)
{
    if (index >= 2)
        return 0;
    if (settings)
        memcpy(stc_settings[index], settings, sizeof(stc_settings[index]));
    else
        NEXUS_StcChannel_GetDefaultSettings(index, stc_settings[index]);
    return stc_handle + index;
}

void NEXUS_AudioDecoder_GetDefaultOpenSettings(void *settings)
{
    memset(settings, 0, 0x10);
}

uintptr_t NEXUS_AudioDecoder_Open(unsigned int index, const void *settings)
{
    (void)settings;
    return index < 2 ? audio_decoder_handle + index : 0;
}

uintptr_t NEXUS_AudioDecoder_GetConnector(uintptr_t decoder, unsigned int port)
{
    return decoder >= audio_decoder_handle && decoder < audio_decoder_handle + 2 && port < 3
        ? audio_input_handle + (decoder - audio_decoder_handle) * 3 + port : 0;
}

void NEXUS_AudioDecoder_GetSettings(uintptr_t decoder, void *settings)
{
    if (decoder >= audio_decoder_handle && decoder < audio_decoder_handle + 2)
        memcpy(settings, audio_settings[decoder - audio_decoder_handle], sizeof(audio_settings[0]));
}

int NEXUS_AudioDecoder_SetSettings(uintptr_t decoder, const void *settings)
{
    if (decoder < audio_decoder_handle || decoder >= audio_decoder_handle + 2 || !settings)
        return invalid_parameter;
    memcpy(audio_settings[decoder - audio_decoder_handle], settings, sizeof(audio_settings[0]));
    return 0;
}

int NEXUS_AudioDecoder_GetCodecSettings(uintptr_t decoder, unsigned int codec, uint32_t *settings)
{
    if (decoder < audio_decoder_handle || decoder >= audio_decoder_handle + 2 ||
        (codec != 7 && codec != 8) || !settings)
        return invalid_parameter;
    memcpy(settings, audio_codec_settings[decoder - audio_decoder_handle][codec - 7],
           sizeof(audio_codec_settings[0][0]));
    settings[0] = codec;
    return 0;
}

int NEXUS_AudioDecoder_SetCodecSettings(uintptr_t decoder, const uint32_t *settings)
{
    if (decoder < audio_decoder_handle || decoder >= audio_decoder_handle + 2 ||
        !settings || (settings[0] != 7 && settings[0] != 8))
        return invalid_parameter;
    memcpy(audio_codec_settings[decoder - audio_decoder_handle][settings[0] - 7], settings,
           sizeof(audio_codec_settings[0][0]));
    return 0;
}

void NEXUS_SyncChannel_GetDefaultSettings(void *settings)
{
    memset(settings, 0, sizeof(sync_settings));
    ((uint8_t *)settings)[0x0c] = ((uint8_t *)settings)[0x0d] = 1;
}

uintptr_t NEXUS_SyncChannel_Create(const void *settings)
{
    NEXUS_SyncChannel_GetDefaultSettings(sync_settings);
    if (settings)
        memcpy(sync_settings, settings, sizeof(sync_settings));
    return sync_handle;
}

/* Original Nexus o32 wrappers: Get 0x34f3c, Set 0x34e9c. Retain the
   virtual sync configuration instead of entering the absent kernel driver.
   Decoder timing remains the decoder backend's responsibility. */
void NEXUS_SyncChannel_GetSettings(uintptr_t channel, void *settings)
{
    if (channel == sync_handle && settings)
        memcpy(settings, sync_settings, sizeof(sync_settings));
}

int NEXUS_SyncChannel_SetSettings(uintptr_t channel, const void *settings)
{
    if (channel != sync_handle || !settings)
        return invalid_parameter;
    memcpy(sync_settings, settings, sizeof(sync_settings));
    return 0;
}

void NEXUS_VideoDecoder_GetDefaultOpenSettings(uint32_t *settings)
{
    memset(settings, 0, 0x14);
    settings[1] = 0x4000;
}

uintptr_t NEXUS_VideoDecoder_Open(unsigned int index, const void *settings)
{
    (void)settings;
    fprintf(stderr,"OPENTE3_NEXUS_VIDEO_OPEN index=%u\n",index);
    return index == 0 ? video_decoder_handle : 0;
}

uintptr_t NEXUS_VideoDecoder_GetConnector(uintptr_t decoder)
{
    return decoder == video_decoder_handle ? video_connector : 0;
}

void NEXUS_VideoDecoder_GetSettings(uintptr_t decoder, void *settings)
{
    if (decoder == video_decoder_handle)
        memcpy(settings, video_settings, sizeof(video_settings));
}

int NEXUS_VideoDecoder_SetSettings(uintptr_t decoder, const void *settings)
{
    if (decoder != video_decoder_handle || !settings)
        return invalid_parameter;
    pthread_mutex_lock(&decoder_lifecycle_lock);
    memcpy(video_settings, settings, sizeof(video_settings));
    /* Original bcm7405 Stop keeps its picture only for modes 1/3. HPK
       selects mode 3 for its live-to-buffer pause; detach remains separate. */
    uint32_t mode;memcpy(&mode,video_settings+4,sizeof mode);
    if(mode<=3)decoder_channel_change_mode(mode);
    pthread_mutex_unlock(&decoder_lifecycle_lock);
    return 0;
}

uintptr_t NEXUS_VideoWindow_Open(uintptr_t display, unsigned int index)
{
    return display >= 1 && display <= 2 && index == 0 ? video_window_handle + display - 1 : 0;
}

void NEXUS_VideoWindow_GetSettings(uintptr_t window, void *settings)
{
    if (window >= video_window_handle && window < video_window_handle + 2 && settings)
        memcpy(settings, window_settings[window - video_window_handle], sizeof(window_settings[0]));
}

int NEXUS_VideoWindow_SetSettings(uintptr_t window, const void *settings)
{
    if (window < video_window_handle || window >= video_window_handle + 2 || !settings)
        return invalid_parameter;
    memcpy(window_settings[window - video_window_handle], settings, sizeof(window_settings[0]));
    if(window==video_window_handle)decoder_window(settings,sizeof(window_settings[0]));
    return 0;
}

int NEXUS_VideoWindow_AddInput(uintptr_t window, uintptr_t input)
{
    if (window < video_window_handle || window >= video_window_handle + 2 || input != video_connector)
        return invalid_parameter;
    pthread_mutex_lock(&window_inputs_lock);
    if (window_inputs[window - video_window_handle] != input) {
        window_inputs[window - video_window_handle] = input;
        decoder_window_inputs((!!window_inputs[0]) | (!!window_inputs[1] << 1));
    }
    pthread_mutex_unlock(&window_inputs_lock);
    return 0;
}

void NEXUS_VideoWindow_RemoveAllInputs(uintptr_t window)
{
    if (window < video_window_handle || window >= video_window_handle + 2) return;
    pthread_mutex_lock(&window_inputs_lock);
    if (window_inputs[window - video_window_handle]) {
        window_inputs[window - video_window_handle] = 0;
        decoder_window_inputs((!!window_inputs[0]) | (!!window_inputs[1] << 1));
    }
    pthread_mutex_unlock(&window_inputs_lock);
}

/* HPK comfort-noise channel (libhpkhl 20.7.4d).
 *
 * HPK shares three PCM channels between all firmware processes
 * (Gen07PcmSharedState; AllocatePcmChannelLocked 0x83248). The
 * TvHpkOutputNexusApi constructor (0x78874, and its twin) takes one through
 * Audio_CreatePcmPlayer (0x785ac; calls return to 0x79cdc / 0x7cec4) and
 * TvHpkOutputPcmChannel::StartNoiseThread (0x7f5b8) then plays +/-1 LSB
 * dither forever to keep the board's physical HDMI/S/PDIF receivers locked.
 * With the UI sound mixer and the TTS player holding the other two,
 * MomMusicController's TvMomPcmSink found no free channel, so music never
 * played ("Failed to find free channel").
 *
 * This virtual board has no physical audio link to keep alive, so that one
 * player is not created. Every other PCM player is unchanged. The destructor
 * stops the noise channel (0x810f4) and deletes it only when it is non-NULL.
 * Only three libhpkhl GOT slots change, each checked against its original
 * target first. No code bytes are modified.
 */
enum {
    hpk_got = 0x15ac50,
    hpk_slot_create_pcm = 143, hpk_create_pcm = 0x785ac,
    hpk_slot_start_noise = 658, hpk_start_noise = 0x7f5b8,
    hpk_slot_stop_noise = 626, hpk_stop_noise = 0x810f4,
    hpk_noise_call = 0x79cdc, hpk_noise_call_twin = 0x7cec4,
};
static uintptr_t hpk_base;
static int (*original_create_pcm)(void *, void **, void *, void *);
static int (*original_start_noise)(void *);
static int (*original_stop_noise)(void *);

static int create_pcm_without_noise(void *api, void **player, void *third, void *fourth)
{
    const uintptr_t call = (uintptr_t)__builtin_return_address(0) - hpk_base;
    if (call == hpk_noise_call || call == hpk_noise_call_twin) {
        if (player)
            *player = NULL;
        fprintf(stderr, "OPENTE3_HPK_PCM_NOISE_SKIPPED pid=%d\n", getpid());
        return 0;
    }
    return original_create_pcm(api, player, third, fourth);
}

static int start_noise_if_present(void *channel)
{
    return channel ? original_start_noise(channel) : 0;
}

static int stop_noise_if_present(void *channel)
{
    return channel ? original_stop_noise(channel) : 0;
}

static void skip_hpk_noise_channel(const void *caller)
{
    static int checked;
    Dl_info owner;
    if (checked || !dladdr(caller, &owner) || !owner.dli_fname ||
        strcmp(owner.dli_fname, "/platform/lib/libhpkhl.so") != 0)
        return;
    checked = 1;
    const uintptr_t base = (uintptr_t)owner.dli_fbase;
    uintptr_t *got = (uintptr_t *)(base + hpk_got);
    if (got[hpk_slot_create_pcm] != base + hpk_create_pcm ||
        got[hpk_slot_start_noise] != base + hpk_start_noise ||
        got[hpk_slot_stop_noise] != base + hpk_stop_noise) {
        fprintf(stderr, "OPENTE3_HPK_PCM_NOISE_HOOK unexpected-libhpkhl\n");
        return;
    }
    hpk_base = base;
    original_create_pcm = (int (*)(void *, void **, void *, void *))got[hpk_slot_create_pcm];
    original_start_noise = (int (*)(void *))got[hpk_slot_start_noise];
    original_stop_noise = (int (*)(void *))got[hpk_slot_stop_noise];
    got[hpk_slot_create_pcm] = (uintptr_t)create_pcm_without_noise;
    got[hpk_slot_start_noise] = (uintptr_t)start_noise_if_present;
    got[hpk_slot_stop_noise] = (uintptr_t)stop_noise_if_present;
}

uintptr_t NEXUS_AudioMixer_Open(const void *settings)
{
    (void)settings;
    /* TvHpkOutputNexusApi opens the mixer before its comfort-noise player. */
    skip_hpk_noise_channel(__builtin_return_address(0));
    return mixer_handle;
}

uintptr_t NEXUS_AudioMixer_GetConnector(uintptr_t mixer)
{
    return mixer == mixer_handle ? mixer_connector : 0;
}

int NEXUS_AudioMixer_AddInput(uintptr_t mixer, uintptr_t input)
{
    if (mixer != mixer_handle)
        return invalid_parameter;
    if (input >= audio_input_handle && input < audio_input_handle + 6)
        mixer_inputs[(input - audio_input_handle) / 3] = input;
    else if (input >= playback_handle && input < playback_handle + pcm_channels)
        mixer_inputs[2 + input - playback_handle] = input;
    else
        return invalid_parameter;
    return 0;
}

uintptr_t NEXUS_AudioDac_GetConnector(uintptr_t dac)
{
    (void)dac;
    return silent_output;
}

uintptr_t NEXUS_HdmiOutput_GetAudioConnector(uintptr_t hdmi)
{
    (void)hdmi;
    return silent_output;
}

uintptr_t NEXUS_SpdifOutput_GetConnector(uintptr_t spdif)
{
    (void)spdif;
    return silent_output;
}

void NEXUS_SpdifOutput_GetSettings(uintptr_t output, void *settings)
{
    (void)output;
    memcpy(settings, spdif_settings, sizeof(spdif_settings));
}

int NEXUS_SpdifOutput_SetSettings(uintptr_t output, const void *settings)
{
    (void)output;
    if (!settings)
        return invalid_parameter;
    memcpy(spdif_settings, settings, sizeof(spdif_settings));
    return 0;
}

void NEXUS_AudioOutput_GetSettings(uintptr_t output, void *settings)
{
    if (output == silent_output)
        memcpy(settings, audio_output, sizeof(audio_output));
}

int NEXUS_AudioOutput_SetSettings(uintptr_t output, const void *settings)
{
    if (output != silent_output || !settings)
        return invalid_parameter;
    memcpy(audio_output, settings, sizeof(audio_output));
    return 0;
}

int NEXUS_AudioOutput_AddInput(uintptr_t output, uintptr_t input)
{
    return output == silent_output && input == mixer_connector ? 0 : invalid_parameter;
}

int NEXUS_AudioOutput_RemoveAllInputs(uintptr_t output)
{
    return output == silent_output ? 0 : invalid_parameter;
}

void NEXUS_HdmiOutput_GetSettings(uintptr_t hdmi, void *settings)
{
    (void)hdmi;
    memcpy(settings, hdmi_settings, sizeof(hdmi_settings));
}

int NEXUS_HdmiOutput_SetSettings(uintptr_t hdmi, const void *settings)
{
    (void)hdmi;
    memcpy(hdmi_settings, settings, sizeof(hdmi_settings));
    return 0;
}

void NEXUS_HdmiOutput_GetHdcpSettings(uintptr_t hdmi, void *settings)
{
    (void)hdmi;
    memcpy(settings, hdmi_hdcp_settings, sizeof(hdmi_hdcp_settings));
}

int NEXUS_HdmiOutput_SetHdcpSettings(uintptr_t hdmi, const void *settings)
{
    (void)hdmi;
    // Keep the disconnected output's configuration. There is no physical link.
    memcpy(hdmi_hdcp_settings, settings, sizeof(hdmi_hdcp_settings));
    return 0;
}

int NEXUS_HdmiOutput_GetStatus(uintptr_t hdmi, void *status)
{
    (void)hdmi;
    memset(status, 0, 0x1b0);
    return 0;
}

void NEXUS_AudioPlayback_GetDefaultOpenSettings(void *settings)
{
    memset(settings, 0, sizeof(playback_settings[0]));
}

uintptr_t NEXUS_AudioPlayback_Open(unsigned int index, const void *settings)
{
    if (index >= pcm_channels)
        return 0;
    if (settings)
        memcpy(playback_settings[index], settings, sizeof(playback_settings[index]));
    return playback_handle + index;
}

uintptr_t NEXUS_AudioPlayback_GetConnector(uintptr_t playback)
{
    return playback >= playback_handle && playback < playback_handle + pcm_channels ? playback : 0;
}

void NEXUS_AudioPlayback_GetSettings(uintptr_t playback, void *settings)
{
    if (playback >= playback_handle && playback < playback_handle + pcm_channels)
        memcpy(settings, playback_output[playback - playback_handle], sizeof(playback_output[0]));
}

int NEXUS_AudioPlayback_SetSettings(uintptr_t playback, const void *settings)
{
    if (playback < playback_handle || playback >= playback_handle + pcm_channels || !settings)
        return invalid_parameter;
    memcpy(playback_output[playback - playback_handle], settings, sizeof(playback_output[0]));
    return 0;
}

void NEXUS_AudioPlayback_GetDefaultStartSettings(uint32_t *settings)
{
    memset(settings, 0, sizeof(playback_start[0]));
    settings[1] = 48000;
    settings[2] = 16;
    settings[3] = UINT32_MAX;
    ((uint8_t *)settings)[0x10] = ((uint8_t *)settings)[0x11] = 1;
}

int NEXUS_AudioPlayback_Start(uintptr_t playback, const void *settings)
{
    if (playback < playback_handle || playback >= playback_handle + pcm_channels || !settings)
        return invalid_parameter;
    memcpy(playback_start[playback - playback_handle], settings, sizeof(playback_start[0]));
    playback_running[playback - playback_handle] = 1;
    playback_clock[playback - playback_handle] = pcm_now();
    return 0;
}

void NEXUS_AudioPlayback_Stop(uintptr_t playback)
{
    if (playback >= playback_handle && playback < playback_handle + pcm_channels) {
        playback_running[playback - playback_handle] = 0;
        playback_pending[playback - playback_handle] = 0;
    }
}

void NEXUS_AudioPlayback_GetStatus(uintptr_t playback, uint8_t *status)
{
    if (playback >= playback_handle && playback < playback_handle + pcm_channels && status) {
        const unsigned int index = playback - playback_handle;
        pcm_drain(index);
        memset(status, 0, 0x30);
        memcpy(status, playback_start[index], 0x20);
        status[0x20] = playback_running[index];
        ((uint32_t *)status)[9] = (uint32_t)playback_pending[index];
        ((uint32_t *)status)[10] = pcm_capacity;
        ((uint32_t *)status)[11] = playback_played[index];
    }
}

int NEXUS_AudioPlayback_GetBuffer(uintptr_t playback, void **buffer, unsigned int *size)
{
    if (playback < playback_handle || playback >= playback_handle + pcm_channels || !buffer || !size)
        return invalid_parameter;
    const unsigned int index = playback - playback_handle;
    pcm_drain(index);
    *buffer = playback_buffer[index];
    *size = pcm_capacity - (unsigned int)playback_pending[index];
    *size &= ~3U;
    return 0;
}

int NEXUS_AudioPlayback_ReadComplete(uintptr_t playback, unsigned int size)
{
    if (playback < playback_handle || playback >= playback_handle + pcm_channels || size > pcm_capacity)
        return invalid_parameter;
    const unsigned int index = playback - playback_handle;
    pcm_drain(index);
    if (size > pcm_capacity - (unsigned int)playback_pending[index])
        return invalid_parameter;
    pcm_send(index, playback_buffer[index], size);
    playback_pending[index] += size;
    return 0;
}

void NEXUS_Playpump_GetDefaultOpenSettings(uint32_t settings[3])
{
    settings[0] = 0x178000;
    settings[1] = 12;
    settings[2] = 100;
}

static struct Playpump *get_playpump(uintptr_t handle)
{
    if (handle < playpump_base || handle >= playpump_base + playpump_count)
        return NULL;
    struct Playpump *pump = &playpumps[handle - playpump_base];
    return pump->buffer ? pump : NULL;
}

uintptr_t NEXUS_Playpump_Open(unsigned int index, const uint32_t settings[3])
{
    (void)index;
    if (!settings || !settings[0] || settings[0] > playpump_limit)
        return 0;
    pthread_mutex_lock(&playpump_callback_lock);
    for (unsigned int i = 0; i < playpump_count; ++i) {
        struct Playpump *pump = &playpumps[i];
        if (pump->buffer)
            continue;
        pump->buffer = calloc(1, settings[0]);
        if (!pump->buffer) {pthread_mutex_unlock(&playpump_callback_lock);return 0;}
        pump->capacity = settings[0];
        pump->decoder_fd=-1;
        pump->decoder_generation=__sync_add_and_fetch(&playpump_generation,1);
        pthread_mutex_init(&pump->transport_lock,NULL);
        playpump_ready_cancel(&playpump_readiness[i]);
        pthread_mutex_unlock(&playpump_callback_lock);
        return playpump_base + i;
    }
    pthread_mutex_unlock(&playpump_callback_lock);return 0;
}

/* Original ABI: Open(pump, uint16_t pid, settings), Close(pump, channel),
   Nexus 0x21114/0x21074. These handles bind stream PIDs to their owning
   pump; allocating one does not report a running or decoded video frame. */
uintptr_t NEXUS_Playpump_OpenPidChannel(uintptr_t handle, uint16_t pid, const void *settings)
{
    (void)settings;
    struct Playpump *pump = get_playpump(handle);
    if (!pump || pid > 0x1fff)
        return 0;
    for (unsigned int i = 0; i < pid_channels_per_pump; ++i) {
        if (pump->pid_used & (1u << i))
            continue;
        pump->pid_used |= 1u << i;
        pump->pids[i] = pid;
        return pid_channel_base + (handle - playpump_base) * pid_channels_per_pump + i;
    }
    return 0;
}

int NEXUS_Playpump_ClosePidChannel(uintptr_t handle, uintptr_t channel)
{
    struct Playpump *pump = get_playpump(handle);
    uintptr_t first = pid_channel_base + (handle - playpump_base) * pid_channels_per_pump;
    if (!pump || channel < first || channel >= first + pid_channels_per_pump)
        return invalid_parameter;
    unsigned int index = channel - first;
    if (!(pump->pid_used & (1u << index)))
        return invalid_parameter;
    pump->pid_used &= ~(1u << index);
    pump->pids[index] = 0;
    return 0;
}

/* Pid of a playpump PID channel, for nexus_transport.c PidChannel_GetStatus. */
int opente3_playpump_pid(uintptr_t channel)
{
    if (channel < pid_channel_base || channel >= pid_channel_base + playpump_count * pid_channels_per_pump)
        return -1;
    unsigned int offset = channel - pid_channel_base;
    const struct Playpump *pump = &playpumps[offset / pid_channels_per_pump];
    unsigned int index = offset % pid_channels_per_pump;
    return pump->buffer && (pump->pid_used & (1u << index)) ? pump->pids[index] : -1;
}

int NEXUS_Playpump_GetStatus(uintptr_t handle, uint32_t *status)
{
    const struct Playpump *pump = get_playpump(handle);
    if (!pump || !status)
        return invalid_parameter;
    memset(status, 0, 0x3c);
    /* Forwarded compressed bytes are still queued until the host decoder
       consumes them. Reporting zero here makes native scan/EOF discard
       buffered pictures and pause at the recording end almost instantly. */
    unsigned queued;uint64_t played;
    if(decoder_queue((struct Playpump *)pump,&queued,&played))return unsupported;
    status[0] = pump->running != 0;
    status[1] = queued>pump->capacity?pump->capacity:(uint32_t)queued;
    status[2] = pump->capacity;
    status[5] = (uintptr_t)pump->buffer;
    status[6] = (uint32_t)(played >> 32);
    status[7] = (uint32_t)played;
    status[0x34 / 4] = 3;
    return 0;
}

void NEXUS_Playpump_GetSettings(uintptr_t handle, void *settings)
{
    const struct Playpump *pump = get_playpump(handle);
    if (pump && settings)
        memcpy(settings, pump->settings, sizeof(pump->settings));
}

int NEXUS_Playpump_SetSettings(uintptr_t handle, const void *settings)
{
    struct Playpump *pump = get_playpump(handle);
    if (!pump || !settings)
        return invalid_parameter;
    pthread_mutex_lock(&playpump_callback_lock);
    memcpy(pump->settings, settings, sizeof(pump->settings));
    playpump_register_ready(pump);
    pthread_mutex_unlock(&playpump_callback_lock);
    return 0;
}

void NEXUS_Playpump_Stop(uintptr_t handle)
{
    struct Playpump *pump=get_playpump(handle);
    if(pump){
        /* Clears running under the callback mutex before resetting the host. */
        playpump_cancel_ready(pump);
        decoder_send(pump,9,NULL,0,0);
    }
}

void NEXUS_Playpump_Close(uintptr_t handle)
{
    struct Playpump *pump = get_playpump(handle);
    if (pump) {
        playpump_cancel_ready(pump);
        decoder_close(pump);
        pthread_mutex_destroy(&pump->transport_lock);
        pthread_mutex_lock(&playpump_callback_lock);
        free(pump->buffer);
        *pump = (struct Playpump){0};
        pthread_mutex_unlock(&playpump_callback_lock);
    }
}

void NEXUS_Security_GetDefaultKeySlotSettings(uint32_t *settings)
{
    settings[0] = 0;
    settings[1] = 0;
}

uintptr_t NEXUS_Security_AllocateKeySlot(const uint32_t *settings)
{
    // Reserve opaque slots for HPK's idle graph. No key or cipher is exposed.
    if (!settings)
        return 0;
    for (unsigned int i = 0; i < 32; ++i) {
        const uint32_t bit = UINT32_C(1) << i;
        if (!(__atomic_fetch_or(&reserved_slots, bit, __ATOMIC_RELAXED) & bit))
            return reserved_slot_base + i;
    }
    return 0;
}

void NEXUS_Security_FreeKeySlot(uintptr_t slot)
{
    if (slot >= reserved_slot_base && slot < reserved_slot_base + 32)
        __atomic_fetch_and(&reserved_slots, ~(UINT32_C(1) << (slot - reserved_slot_base)), __ATOMIC_RELAXED);
}
