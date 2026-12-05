/* Native tuner DVR transport (experimental, OPENTE3_NATIVE_TUNERS=1).
 *
 * The original HPK input stack (libhpkhl TvHpkInputNexusApi*) records each
 * tuner through Nexus parser band -> PID channels -> Recpump, and reads PSI
 * through Message section filters. There is no transport hardware here: each
 * tuner's MPEG-TS comes from the host feeder (tools/tuner_feeder.py) over the
 * private network, 10.0.2.2:11430+tuner, for the channel tuned on /dev/nimN.
 *
 * ABI notes (IDA libhpkhl):
 *  - Recpump is polled: GetDataBuffer/DataWriteComplete (0xb1110); the
 *    callbacks HPK registers are overflow handlers only (0xb0318).
 *  - RecpumpOpenSettings word 0 = data buffer size (Start, 0xb4xxx).
 *  - RecpumpStatus: data {u64 bytes, fifoDepth, fifoSize} at +8, index at +0x20
 *    (0xb3718).
 *  - PidChannelStatus word 0 = pid, word 1 = pid channel index.
 *  - ParserBandSettings word 0 = source type, word 1 = input band.
 *  - MessageSettings word 0 = buffer size; polled (dataReady is a null sub).
 *  - MessageStartSettings word 0 = pid channel; filter {mask, coefficient,
 *    exclusion}[16] at +16. Filter byte 0 is table_id, bytes 1.. are section
 *    bytes 3.. (section_length skipped). Sections are padded to 4 bytes.
 *
 * With the flag unset, every call forwards to the original libnexus.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <netinet/in.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

enum {
    ok = 0, invalid = 2,
    pid_base = 0x2000, pid_count = 256,
    recpump_base = 0x3000, recpump_count = 8,
    message_base = 0x3100, message_count = 64,
    band_count = 32, packet = 188, feeder_port = 11430,
    playpump_pid_first = 0x1000, playpump_pid_last = 0x1000 + 8 * 16,
};

typedef uintptr_t (*Forward)(uintptr_t, uintptr_t, uintptr_t, uintptr_t);

static int native(void)
{
    static int value = -1;
    if (value < 0) {
        /* Tmk-spawned daemons (transportapp, podapp) lack the session
           environment; /dev/nim0 is bound only with native tuners on. */
        const char *flag = getenv("OPENTE3_NATIVE_TUNERS");
        value = (flag && !strcmp(flag, "1")) || !access("/dev/nim0", F_OK);
    }
    return value;
}

static uintptr_t forward(const char *name, uintptr_t a, uintptr_t b, uintptr_t c, uintptr_t d)
{
    Forward original = (Forward)dlsym(RTLD_NEXT, name);
    return original ? original(a, b, c, d) : invalid;
}
#define FORWARD(name, a, b, c, d) \
    do { if (!native()) return forward(#name, (uintptr_t)(a), (uintptr_t)(b), (uintptr_t)(c), (uintptr_t)(d)); } while (0)
#define FORWARD_VOID(name, a, b, c, d) \
    do { if (!native()) { forward(#name, (uintptr_t)(a), (uintptr_t)(b), (uintptr_t)(c), (uintptr_t)(d)); return; } } while (0)

/* Parser band -> tuner. Current original HPK parser settings report bands
 * 3/4/5/6 with input bands 0/1/2/3. Preserve band 7 for the earlier mapping
 * variant as well; band 6 must never fall through to tuner 2. */
static int tuner_for_band(unsigned band)
{
    switch (band) {
    case 3: return 0;
    case 4: return 1;
    case 5: return 2;
    case 6: return 3;
    case 7: return 3;
    default: return (int)(band % 4);
    }
}

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static struct { int used; unsigned band; unsigned pid; uint32_t generation; } pids[pid_count];
static uint32_t pid_generation, parser_generation[band_count];
static uint32_t parser_settings[band_count][2];

int opente3_playpump_pid(uintptr_t channel);

static int pid_of(uintptr_t channel, unsigned *band, unsigned *pid)
{
    if (channel >= pid_base && channel < pid_base + pid_count && pids[channel - pid_base].used) {
        if (band) *band = pids[channel - pid_base].band;
        if (pid) *pid = pids[channel - pid_base].pid;
        return (int)(channel - pid_base);
    }
    return -1;
}

/* Internal decoder bridge metadata. These are not Nexus handles or public
 * ABI changes. A saved snapshot must not survive PID slot reuse or a change
 * of parser routing. Accept the verified native bands and the earlier band-7
 * mapping variant; unknown bands cannot be used by the decoder bridge. */
int opente3_tuner_feed_index(unsigned band)
{
    switch (band) {
    case 3: return 0;
    case 4: return 1;
    case 5: return 2;
    case 6: return 3;
    case 7: return 3;
    default: return -1;
    }
}

int opente3_tuner_pid_info(uintptr_t channel, unsigned *band, unsigned *pid,
                         uint64_t *generation)
{
    if (!native()) return 0;
    pthread_mutex_lock(&lock);
    int index = pid_of(channel, NULL, NULL);
    int valid = index >= 0 && pids[index].band < band_count
        && opente3_tuner_feed_index(pids[index].band) >= 0;
    if (valid) {
        unsigned at = pids[index].band;
        if (band) *band = at;
        if (pid) *pid = pids[index].pid;
        if (generation) *generation = ((uint64_t)pids[index].generation << 32)
            | parser_generation[at];
    }
    pthread_mutex_unlock(&lock);
    return valid;
}

/* ---- Host feeder connection ------------------------------------------ */

static int feeder_connect(unsigned band)
{
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    struct sockaddr_in host;
    memset(&host, 0, sizeof host);
    host.sin_family = AF_INET;
    host.sin_port = htons((uint16_t)(feeder_port + tuner_for_band(band)));
    host.sin_addr.s_addr = htonl(0x0a000202);
    if (connect(fd, (struct sockaddr *)&host, sizeof host)) { close(fd); return -1; }
    struct timeval timeout = {1, 0};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
    return fd;
}

/* Read whole, sync-aligned TS packets; returns packets read, 0 on timeout,
 * -1 when the connection must be reopened. */
static int read_packets(int fd, uint8_t *buffer, size_t *held, size_t capacity)
{
    ssize_t got = recv(fd, buffer + *held, capacity - *held, 0);
    if (got == 0) return -1;
    if (got < 0) return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR ? 0 : -1;
    *held += (size_t)got;
    size_t start = 0;
    while (start < *held && buffer[start] != 0x47) ++start;
    if (start) { memmove(buffer, buffer + start, *held - start); *held -= start; }
    return (int)(*held / packet);
}

static void sleep_ms(long ms)
{
    struct timespec pause = {ms / 1000, (ms % 1000) * 1000000L};
    nanosleep(&pause, NULL);
}

/* ---- PID channels ---------------------------------------------------- */

void NEXUS_PidChannel_GetDefaultSettings(void *settings)
{
    FORWARD_VOID(NEXUS_PidChannel_GetDefaultSettings, settings, 0, 0, 0);
}

uintptr_t NEXUS_PidChannel_Open(unsigned band, unsigned pid, const void *settings)
{
    FORWARD(NEXUS_PidChannel_Open, band, pid, settings, 0);
    if (pid > 0x1fff) return 0;
    pthread_mutex_lock(&lock);
    for (int i = 0; i < pid_count; ++i)
        if (!pids[i].used) {
            pids[i].used = 1; pids[i].band = band; pids[i].pid = pid;
            if (!++pid_generation) ++pid_generation;
            pids[i].generation = pid_generation;
            pthread_mutex_unlock(&lock);
            return pid_base + (uintptr_t)i;
        }
    pthread_mutex_unlock(&lock);
    return 0;
}

void NEXUS_PidChannel_Close(uintptr_t channel)
{
    FORWARD_VOID(NEXUS_PidChannel_Close, channel, 0, 0, 0);
    pthread_mutex_lock(&lock);
    if (pid_of(channel, NULL, NULL) >= 0) pids[channel - pid_base].used = 0;
    pthread_mutex_unlock(&lock);
}

void NEXUS_PidChannel_CloseAll(unsigned band)
{
    FORWARD_VOID(NEXUS_PidChannel_CloseAll, band, 0, 0, 0);
    pthread_mutex_lock(&lock);
    for (int i = 0; i < pid_count; ++i)
        if (pids[i].used && pids[i].band == band) pids[i].used = 0;
    pthread_mutex_unlock(&lock);
}

int NEXUS_PidChannel_GetStatus(uintptr_t channel, uint32_t *status)
{
    FORWARD(NEXUS_PidChannel_GetStatus, channel, status, 0, 0);
    if (!status) return invalid;
    unsigned pid;
    int index = pid_of(channel, NULL, &pid);
    if (index < 0 && channel >= playpump_pid_first && channel < playpump_pid_last) {
        int value = opente3_playpump_pid(channel);
        if (value < 0) return invalid;
        pid = (unsigned)value; index = (int)(channel - playpump_pid_first) + pid_count;
    }
    if (index < 0) return invalid;
    status[0] = pid;
    status[1] = (uint32_t)index;
    return ok;
}

/* ---- Bands ----------------------------------------------------------- */

void NEXUS_ParserBand_GetSettings(unsigned band, uint32_t *settings)
{
    FORWARD_VOID(NEXUS_ParserBand_GetSettings, band, settings, 0, 0);
    pthread_mutex_lock(&lock);
    if (settings && band < band_count) { settings[0] = parser_settings[band][0]; settings[1] = parser_settings[band][1]; }
    pthread_mutex_unlock(&lock);
}

int NEXUS_ParserBand_SetSettings(unsigned band, const uint32_t *settings)
{
    FORWARD(NEXUS_ParserBand_SetSettings, band, settings, 0, 0);
    if (!settings || band >= band_count) return invalid;
    pthread_mutex_lock(&lock);
    if (parser_settings[band][0] != settings[0] || parser_settings[band][1] != settings[1])
        ++parser_generation[band];
    parser_settings[band][0] = settings[0]; parser_settings[band][1] = settings[1];
    pthread_mutex_unlock(&lock);
    fprintf(stderr, "OPENTE3_TRANSPORT_PARSER band=%u source=%u input=%u tuner=%d\n",
            band, settings[0], settings[1], tuner_for_band(band));
    return ok;
}

void NEXUS_InputBand_GetSettings(unsigned band, void *settings)
{
    FORWARD_VOID(NEXUS_InputBand_GetSettings, band, settings, 0, 0);
}

int NEXUS_InputBand_SetSettings(unsigned band, const void *settings)
{
    FORWARD(NEXUS_InputBand_SetSettings, band, settings, 0, 0);
    return ok;
}

/* ---- Recpump --------------------------------------------------------- */

struct Recpump {
    int used, running, stop;
    uint8_t *data;
    size_t capacity, length, read_offset, write_offset;
    uint64_t total;
    unsigned band;
    uint16_t pids[32];
    int pid_count;
    uint8_t settings[0x48];
    pthread_t thread;
    pthread_mutex_t lock;
    /* Start-code (SCT) index: 24-byte entries; HPK GetData only consumes
       data covered by index entries, and checks each against its packet. */
    uint8_t index[24 * 4096];
    size_t index_length;
    uint64_t index_total;
    uint8_t video_pids[8192 / 8];
    int pending_pts_valid;
    uint64_t pending_pts;
};
static struct Recpump recpumps[recpump_count];

/* Hardware DMA memory outlives a stopped record channel: HPK hands its media
   pointers to asynchronous disk-cache descriptors. Keep a bounded backing
   pool per handle for this process, including old allocations on growth.
   Closing/reopening a pump continues its physical cursor instead of freeing
   or immediately overwriting media still being flushed. Geometric growth
   and the 16-MiB open limit bound the retained pool; process exit reclaims it. */
struct RecpumpBacking {
    uint8_t *data;
    size_t capacity, cursor;
    uint8_t *retired[32];
    unsigned retired_count;
};
static struct RecpumpBacking recpump_backings[recpump_count];

/* A noncontiguous media fragment must begin at a 16-byte boundary. The native
   disk resizer combines equal head/tail residues, whereas CompleteBox only
   combines a noncontiguous head when it is aligned; an unaligned new head
   can otherwise cost one extra 16-byte vector. Four TS packets realign the
   physical cursor without compacting any previously submitted media. */
static size_t recpump_boundary(size_t cursor, size_t capacity)
{
    cursor = ((cursor + 4 * packet - 1) / (4 * packet)) * (4 * packet);
    return cursor < capacity ? cursor : 0;
}

/* IDA libhpkhl SCT print 0xc5d5c / CheckSct 0xc61e8 (big-endian words):
 * byte 0 type (1 = TF; start codes otherwise), (word0 >> 8) & 0x1fff pid,
 * byte 8 start code, bytes 9-10 following data, byte 11 offset of the
 * 00 00 01 prefix inside the 188-byte packet, byte 16 + word 3 the 40-bit
 * stream offset of that packet, bytes 17-19 and 21-23 more following data. */
static void sct_index(struct Recpump *pump, const uint8_t *ts, uint64_t offset)
{
    unsigned pid = ((ts[1] & 0x1f) << 8) | ts[2];
    /* Native HPK type-1/PCR: bit 0x80 of word +8, packet stream offset at
       +8/+12, PCR_base/2 at +20. HPK expands this to 27-MHz time with *600.
       Adaptation-only packets carry clocks too, so do this before payload. */
    if ((ts[3] & 0x20) && ts[4] >= 7 && ts[4] <= 183 && (ts[5] & 0x10) &&
        pump->index_length + 24 <= sizeof pump->index) {
        uint64_t base = ((uint64_t)ts[6] << 25) | ((uint64_t)ts[7] << 17) |
                        ((uint64_t)ts[8] << 9) | ((uint64_t)ts[9] << 1) | (ts[10] >> 7);
        uint32_t half = (uint32_t)(base >> 1);
        uint8_t *e = pump->index + pump->index_length;
        memset(e, 0, 24);
        e[0] = 1; e[1] = (uint8_t)(pid >> 8); e[2] = (uint8_t)pid;
        e[8] = (uint8_t)(offset >> 32); e[11] = 0x80;
        e[12] = (uint8_t)(offset >> 24); e[13] = (uint8_t)(offset >> 16);
        e[14] = (uint8_t)(offset >> 8); e[15] = (uint8_t)offset;
        e[20] = (uint8_t)(half >> 24); e[21] = (uint8_t)(half >> 16);
        e[22] = (uint8_t)(half >> 8); e[23] = (uint8_t)half;
        pump->index_length += 24; pump->index_total += 24;
    }
    unsigned start = 4;
    if (ts[3] & 0x20) start += 1 + ts[4];
    if (!(ts[3] & 0x10) || start + 4 > packet) return;
    if ((ts[1] & 0x40) && !ts[start] && !ts[start + 1] && ts[start + 2] == 1 &&
        (ts[start + 3] & 0xf0) == 0xe0) {
        pump->video_pids[pid >> 3] |= (uint8_t)(1u << (pid & 7));
        /* HPK GetData attaches SC 0xFE only to a preceding PES event (3),
           optionally across PCR events (4). H.264 slice events do not accept
           it: putting PTS after a slice silently loses the recording clock. */
        pump->pending_pts_valid = 0;
        const uint8_t *pes = ts + start;
        if (start + 14 <= packet && (pes[7] & 0x80)) {
            pump->pending_pts = ((uint64_t)(pes[9] & 0x0e) << 29) | ((uint64_t)pes[10] << 22) |
                                ((uint64_t)(pes[11] & 0xfe) << 14) | ((uint64_t)pes[12] << 7) |
                                (pes[13] >> 1);
            pump->pending_pts_valid = 1;
        }
    }
    if (!(pump->video_pids[pid >> 3] & (1u << (pid & 7)))) return;
    for (unsigned i = start; i + 3 < packet; ++i) {
        if (ts[i] || ts[i + 1] || ts[i + 2] != 1) continue;
        if (pump->index_length + 24 > sizeof pump->index) return;
        uint8_t follow[9] = {0};
        for (unsigned k = 0; k < 9 && i + 3 + k < packet; ++k) follow[k] = ts[i + 3 + k];
        /* Match the hardware's video start-code ranges. PES entries identify
           stream boundaries during native playback; SPS/PPS and first slices
           supply codec configuration and the picture/time index. The native
           TvMomTsDiskResizer budgets the resulting 24-byte indexes, including
           rounded headers and alignment, before assembling each disk record. */
        unsigned code = follow[0];
        int pes_header = code >= 0xe0 && code <= 0xef;
        unsigned type = code & 0x1f;
        int first_slice = (type == 1 || type == 5) && (follow[1] & 0x80);
        if (!(pes_header || type == 6 || type == 7 || type == 8 || type == 9 || first_slice)) { i += 2; continue; }
        uint8_t *e = pump->index + pump->index_length;
        memset(e, 0, 24);
        e[1] = (uint8_t)(pid >> 8); e[2] = (uint8_t)pid;
        e[8] = follow[0]; e[9] = follow[1]; e[10] = follow[2]; e[11] = (uint8_t)i;
        e[12] = (uint8_t)(offset >> 24); e[13] = (uint8_t)(offset >> 16);
        e[14] = (uint8_t)(offset >> 8); e[15] = (uint8_t)offset;
        e[16] = (uint8_t)(offset >> 32);
        e[17] = follow[3]; e[18] = follow[4]; e[19] = follow[5];
        e[21] = follow[6]; e[22] = follow[7]; e[23] = follow[8];
        pump->index_length += 24; pump->index_total += 24;
        /* libhpkhl GetData 0xca0dc, PTS branch: event type 3 is PES; PTS
           sets its flag 1 and 64-bit time. Keep the two SCT entries adjacent. */
        if (pes_header && pump->pending_pts_valid &&
            pump->index_length + 24 <= sizeof pump->index) {
            uint8_t *p = pump->index + pump->index_length;
            uint32_t half = (uint32_t)(pump->pending_pts >> 1);
            memset(p, 0, 24);
            p[1] = (uint8_t)(pid >> 8); p[2] = (uint8_t)pid;
            p[8] = 0xfe;
            p[12] = (uint8_t)(offset >> 24); p[13] = (uint8_t)(offset >> 16);
            p[14] = (uint8_t)(offset >> 8); p[15] = (uint8_t)offset;
            p[16] = (uint8_t)(half >> 24); p[17] = (uint8_t)(half >> 16);
            p[18] = (uint8_t)(half >> 8); p[19] = (uint8_t)half;
            pump->index_length += 24; pump->index_total += 24;
            pump->pending_pts_valid = 0;
        }
        i += 2;
    }
}

static struct Recpump *recpump(uintptr_t handle)
{
    if (handle < recpump_base || handle >= recpump_base + recpump_count) return NULL;
    struct Recpump *pump = &recpumps[handle - recpump_base];
    return pump->used ? pump : NULL;
}

/* Caller owns pump->lock. Producer and consumer advance independently;
   absolute SCT byte positions count only packets admitted to this FIFO. */
static int recpump_packet(struct Recpump *pump, const uint8_t *ts)
{
    if (pump->capacity - pump->length < packet) return 0;
    memcpy(pump->data + pump->write_offset, ts, packet);
    sct_index(pump, ts, pump->total);
    pump->write_offset = (pump->write_offset + packet) % pump->capacity;
    pump->length += packet; pump->total += packet;
    return 1;
}

/* Return the number of input packets consumed. Keep the rest in the feeder
   scratch buffer until HPK releases FIFO space; never discard wanted media. */
static size_t recpump_enqueue(struct Recpump *pump, const uint8_t *buffer, size_t count)
{
    size_t used = 0;
    for (; used < count; ++used) {
        const uint8_t *ts = buffer + used * packet;
        unsigned pid = ((ts[1] & 0x1f) << 8) | ts[2];
        int wanted = 0;
        for (int p = 0; p < pump->pid_count; ++p) if (pump->pids[p] == pid) { wanted = 1; break; }
        if (wanted && !recpump_packet(pump, ts)) break;
    }
    return used;
}

static void *recpump_feed(void *argument)
{
    struct Recpump *pump = argument;
    uint8_t *buffer = malloc(packet * 512);
    size_t held = 0;
    int fd = -1, announced = 0;
    while (buffer && !__atomic_load_n(&pump->stop, __ATOMIC_ACQUIRE)) {
        if (fd < 0) {
            fd = feeder_connect(pump->band);
            if (fd < 0) { sleep_ms(500); continue; }
            held = 0;
        }
        int count = held >= packet ? (int)(held / packet) : read_packets(fd, buffer, &held, packet * 512);
        if (count < 0) { close(fd); fd = -1; continue; }
        pthread_mutex_lock(&pump->lock);
        size_t used = recpump_enqueue(pump, buffer, (size_t)count) * packet;
        pthread_mutex_unlock(&pump->lock);
        if (count && !announced) {
            fprintf(stderr, "OPENTE3_TRANSPORT_RECPUMP_DATA band=%u tuner=%d\n", pump->band, tuner_for_band(pump->band));
            announced = 1;
        }
        memmove(buffer, buffer + used, held - used); held -= used;
        if (count && !used) sleep_ms(2);
    }
    if (fd >= 0) close(fd);
    free(buffer);
    return NULL;
}

void NEXUS_Recpump_GetDefaultOpenSettings(uint32_t *settings)
{
    FORWARD_VOID(NEXUS_Recpump_GetDefaultOpenSettings, settings, 0, 0, 0);
    if (settings) settings[0] = 3 * 1024 * 1024;
}

uintptr_t NEXUS_Recpump_Open(unsigned index, const uint32_t *settings)
{
    FORWARD(NEXUS_Recpump_Open, index, settings, 0, 0);
    size_t size = settings && settings[0] && settings[0] <= 16u * 1024 * 1024 ? settings[0] : 3u * 1024 * 1024;
    /* Every returned contiguous span and physical wrap ends on a TS packet. */
    size -= size % packet;
    if (size < packet) return 0;
    pthread_mutex_lock(&lock);
    for (int i = 0; i < recpump_count; ++i) {
        struct Recpump *pump = &recpumps[i];
        if (pump->used) continue;
        struct RecpumpBacking *backing = &recpump_backings[i];
        if (backing->capacity < size) {
            size_t allocation = backing->capacity * 2;
            if (allocation < size) allocation = size;
            if (allocation > 16u * 1024 * 1024) allocation = 16u * 1024 * 1024;
            allocation -= allocation % packet;
            if (backing->retired_count >= sizeof backing->retired / sizeof backing->retired[0]) break;
            uint8_t *data = NULL;
            if (posix_memalign((void **)&data, 64, allocation)) break;
            if (backing->data) backing->retired[backing->retired_count++] = backing->data;
            backing->data = data; backing->capacity = allocation; backing->cursor = 0;
        }
        memset(pump, 0, sizeof *pump);
        pump->data = backing->data;
        pump->capacity = backing->capacity; pump->used = 1;
        pump->read_offset = pump->write_offset = recpump_boundary(backing->cursor, pump->capacity);
        pthread_mutex_init(&pump->lock, NULL);
        pthread_mutex_unlock(&lock);
        fprintf(stderr, "OPENTE3_TRANSPORT_RECPUMP_OPEN index=%u size=%zu data=%p cursor=%zu\n",
                index, pump->capacity, (void *)pump->data, pump->write_offset);
        return recpump_base + (uintptr_t)i;
    }
    pthread_mutex_unlock(&lock);
    return 0;
}

void NEXUS_Recpump_GetSettings(uintptr_t handle, void *settings)
{
    FORWARD_VOID(NEXUS_Recpump_GetSettings, handle, settings, 0, 0);
    struct Recpump *pump = recpump(handle);
    if (pump && settings) memcpy(settings, pump->settings, sizeof pump->settings);
}

int NEXUS_Recpump_SetSettings(uintptr_t handle, const void *settings)
{
    FORWARD(NEXUS_Recpump_SetSettings, handle, settings, 0, 0);
    struct Recpump *pump = recpump(handle);
    if (!pump || !settings) return invalid;
    memcpy(pump->settings, settings, sizeof pump->settings);
    return ok;
}

void NEXUS_Recpump_GetDefaultAddPidChannelSettings(void *settings)
{
    FORWARD_VOID(NEXUS_Recpump_GetDefaultAddPidChannelSettings, settings, 0, 0, 0);
}

int NEXUS_Recpump_AddPidChannel(uintptr_t handle, uintptr_t channel, const void *settings)
{
    FORWARD(NEXUS_Recpump_AddPidChannel, handle, channel, settings, 0);
    struct Recpump *pump = recpump(handle);
    unsigned band, pid;
    if (!pump || pid_of(channel, &band, &pid) < 0) return invalid;
    pthread_mutex_lock(&pump->lock);
    pump->band = band;
    if (pump->pid_count < 32) pump->pids[pump->pid_count++] = (uint16_t)pid;
    pthread_mutex_unlock(&pump->lock);
    return ok;
}

int NEXUS_Recpump_RemovePidChannel(uintptr_t handle, uintptr_t channel)
{
    FORWARD(NEXUS_Recpump_RemovePidChannel, handle, channel, 0, 0);
    struct Recpump *pump = recpump(handle);
    unsigned pid;
    if (!pump || pid_of(channel, NULL, &pid) < 0) return invalid;
    pthread_mutex_lock(&pump->lock);
    for (int p = 0; p < pump->pid_count; ++p)
        if (pump->pids[p] == pid) { pump->pids[p] = pump->pids[--pump->pid_count]; break; }
    pthread_mutex_unlock(&pump->lock);
    return ok;
}

void NEXUS_Recpump_RemoveAllPidChannels(uintptr_t handle)
{
    FORWARD_VOID(NEXUS_Recpump_RemoveAllPidChannels, handle, 0, 0, 0);
    struct Recpump *pump = recpump(handle);
    if (!pump) return;
    pthread_mutex_lock(&pump->lock);
    pump->pid_count = 0;
    pthread_mutex_unlock(&pump->lock);
}

void NEXUS_Recpump_GetDefaultTpitFilter(void *filter)
{
    FORWARD_VOID(NEXUS_Recpump_GetDefaultTpitFilter, filter, 0, 0, 0);
}

int NEXUS_Recpump_SetTpitFilter(uintptr_t handle, uintptr_t channel, const void *filter)
{
    FORWARD(NEXUS_Recpump_SetTpitFilter, handle, channel, filter, 0);
    return recpump(handle) ? ok : invalid;
}

int NEXUS_Recpump_Start(uintptr_t handle)
{
    FORWARD(NEXUS_Recpump_Start, handle, 0, 0, 0);
    struct Recpump *pump = recpump(handle);
    if (!pump) return invalid;
    if (pump->running) return ok;
    pump->total = pump->index_total = 0;
    pump->length = pump->index_length = 0;
    pump->read_offset = pump->write_offset = recpump_boundary(pump->write_offset, pump->capacity);
    pump->pending_pts_valid = 0;
    memset(pump->video_pids, 0, sizeof pump->video_pids);
    pump->stop = 0;
    if (pthread_create(&pump->thread, NULL, recpump_feed, pump)) return invalid;
    pump->running = 1;
    fprintf(stderr, "OPENTE3_TRANSPORT_RECPUMP_START band=%u pids=%d\n", pump->band, pump->pid_count);
    return ok;
}

void NEXUS_Recpump_Stop(uintptr_t handle)
{
    FORWARD_VOID(NEXUS_Recpump_Stop, handle, 0, 0, 0);
    struct Recpump *pump = recpump(handle);
    if (!pump || !pump->running) return;
    __atomic_store_n(&pump->stop, 1, __ATOMIC_RELEASE);
    pthread_join(pump->thread, NULL);
    pump->running = 0;
    pthread_mutex_lock(&pump->lock);
    pump->length = 0; pump->index_length = 0;
    pump->read_offset = pump->write_offset;
    pthread_mutex_unlock(&pump->lock);
}

void NEXUS_Recpump_Close(uintptr_t handle)
{
    FORWARD_VOID(NEXUS_Recpump_Close, handle, 0, 0, 0);
    struct Recpump *pump = recpump(handle);
    if (!pump) return;
    if (pump->running) NEXUS_Recpump_Stop(handle);
    pthread_mutex_destroy(&pump->lock);
    pthread_mutex_lock(&lock);
    recpump_backings[handle - recpump_base].cursor = pump->write_offset;
    memset(pump, 0, sizeof *pump);
    pthread_mutex_unlock(&lock);
}

int NEXUS_Recpump_GetDataBuffer(uintptr_t handle, const void **buffer, size_t *size)
{
    FORWARD(NEXUS_Recpump_GetDataBuffer, handle, buffer, size, 0);
    struct Recpump *pump = recpump(handle);
    if (!pump || !buffer || !size) return invalid;
    pthread_mutex_lock(&pump->lock);
    /* HPK retains pointers into this DMA-style FIFO while the firmware
       splits media into disk records. Never compact it on WriteComplete:
       that moves media out from under outstanding native descriptors. */
    *buffer = pump->data + pump->read_offset;
    *size = pump->capacity - pump->read_offset;
    if (*size > pump->length) *size = pump->length;
    pthread_mutex_unlock(&pump->lock);
    return ok;
}

int NEXUS_Recpump_DataWriteComplete(uintptr_t handle, size_t amount)
{
    FORWARD(NEXUS_Recpump_DataWriteComplete, handle, amount, 0, 0);
    struct Recpump *pump = recpump(handle);
    if (!pump) return invalid;
    pthread_mutex_lock(&pump->lock);
    if (amount > pump->length || amount > pump->capacity - pump->read_offset || amount % packet) {
        pthread_mutex_unlock(&pump->lock);
        return invalid;
    }
    pump->read_offset = (pump->read_offset + amount) % pump->capacity;
    pump->length -= amount;
    pthread_mutex_unlock(&pump->lock);
    return ok;
}

/* No start-code index yet: an empty index buffer. */
int NEXUS_Recpump_GetIndexBuffer(uintptr_t handle, const void **buffer, size_t *size)
{
    FORWARD(NEXUS_Recpump_GetIndexBuffer, handle, buffer, size, 0);
    struct Recpump *pump = recpump(handle);
    if (!pump || !buffer || !size) return invalid;
    pthread_mutex_lock(&pump->lock);
    *buffer = pump->index; *size = pump->index_length;
    pthread_mutex_unlock(&pump->lock);
    return ok;
}

int NEXUS_Recpump_IndexWriteComplete(uintptr_t handle, size_t amount)
{
    FORWARD(NEXUS_Recpump_IndexWriteComplete, handle, amount, 0, 0);
    struct Recpump *pump = recpump(handle);
    if (!pump) return invalid;
    pthread_mutex_lock(&pump->lock);
    if (amount > pump->index_length) amount = pump->index_length;
    memmove(pump->index, pump->index + amount, pump->index_length - amount);
    pump->index_length -= amount;
    pthread_mutex_unlock(&pump->lock);
    return ok;
}

int NEXUS_Recpump_GetStatus(uintptr_t handle, uint32_t *status)
{
    FORWARD(NEXUS_Recpump_GetStatus, handle, status, 0, 0);
    struct Recpump *pump = recpump(handle);
    if (!pump || !status) return invalid;
    memset(status, 0, 0x30);
    pthread_mutex_lock(&pump->lock);
    status[2] = (uint32_t)(pump->total >> 32);
    status[3] = (uint32_t)pump->total;
    status[4] = (uint32_t)pump->length;
    status[5] = (uint32_t)pump->capacity;
    /* index {u64 bytes, fifoDepth, fifoSize} at +0x20 (IDA 0xb3718). */
    status[8] = (uint32_t)(pump->index_total >> 32);
    status[9] = (uint32_t)pump->index_total;
    status[10] = (uint32_t)pump->index_length;
    status[11] = (uint32_t)sizeof pump->index;
    pthread_mutex_unlock(&pump->lock);
    return ok;
}

/* ---- Message (PSI section filters) ----------------------------------- */

struct Message {
    int used, running, stop;
    uint8_t *data;
    size_t capacity, length;
    unsigned band, pid;
    uint8_t mask[16], coefficient[16];
    uint8_t section[4096 + 188];
    size_t section_length;
    int assembling;
    pthread_t thread;
    pthread_mutex_t lock;
};
static struct Message messages[message_count];

static struct Message *message(uintptr_t handle)
{
    if (handle < message_base || handle >= message_base + message_count) return NULL;
    struct Message *filter = &messages[handle - message_base];
    return filter->used ? filter : NULL;
}

static void message_section(struct Message *filter, const uint8_t *section, size_t length)
{
    for (int i = 0; i < 16; ++i) {
        size_t at = i ? (size_t)i + 2 : 0;
        if (at >= length) break;
        if ((section[at] ^ filter->coefficient[i]) & (uint8_t)~filter->mask[i]) return;
    }
    size_t padded = (length + 3) & ~(size_t)3;
    pthread_mutex_lock(&filter->lock);
    if (filter->capacity - filter->length >= padded) {
        memcpy(filter->data + filter->length, section, length);
        memset(filter->data + filter->length + length, 0xff, padded - length);
        filter->length += padded;
    }
    pthread_mutex_unlock(&filter->lock);
}

/* Reassemble PSI sections from one PID's TS payloads. */
static void message_packet(struct Message *filter, const uint8_t *ts)
{
    if (ts[1] & 0x80) return;                       /* transport error */
    unsigned control = (ts[3] >> 4) & 3;
    if (!(control & 1)) return;                     /* no payload */
    const uint8_t *payload = ts + 4;
    if (control == 3) payload += 1 + ts[4];
    const uint8_t *end = ts + packet;
    if (payload >= end) return;
    if (ts[1] & 0x40) {                             /* payload unit start */
        unsigned pointer = payload[0];
        payload += 1;
        if (filter->assembling && payload + pointer <= end &&
            filter->section_length + pointer <= sizeof filter->section) {
            memcpy(filter->section + filter->section_length, payload, pointer);
            filter->section_length += pointer;
            if (filter->section_length >= 3) {
                size_t total = 3 + (((size_t)(filter->section[1] & 0x0f) << 8) | filter->section[2]);
                if (filter->section_length >= total) message_section(filter, filter->section, total);
            }
        }
        payload += pointer;
        filter->assembling = 1;
        filter->section_length = 0;
        if (payload >= end) return;
        /* Several sections may follow in one packet. */
        while (payload < end && *payload != 0xff) {
            size_t available = (size_t)(end - payload);
            if (available < 3) {
                memcpy(filter->section, payload, available);
                filter->section_length = available;
                return;
            }
            size_t total = 3 + (((size_t)(payload[1] & 0x0f) << 8) | payload[2]);
            if (total > available) {
                memcpy(filter->section, payload, available);
                filter->section_length = available;
                return;
            }
            message_section(filter, payload, total);
            payload += total;
        }
        filter->assembling = 0;
        return;
    }
    if (!filter->assembling) return;
    size_t available = (size_t)(end - payload);
    if (filter->section_length + available > sizeof filter->section) { filter->assembling = 0; return; }
    memcpy(filter->section + filter->section_length, payload, available);
    filter->section_length += available;
    if (filter->section_length >= 3) {
        size_t total = 3 + (((size_t)(filter->section[1] & 0x0f) << 8) | filter->section[2]);
        if (filter->section_length >= total) {
            message_section(filter, filter->section, total);
            filter->assembling = 0;
        }
    }
}

static void *message_feed(void *argument)
{
    struct Message *filter = argument;
    uint8_t *buffer = malloc(packet * 256);
    size_t held = 0;
    int fd = -1;
    while (buffer && !__atomic_load_n(&filter->stop, __ATOMIC_ACQUIRE)) {
        if (fd < 0) {
            fd = feeder_connect(filter->band);
            if (fd < 0) { sleep_ms(500); continue; }
            held = 0;
        }
        int count = read_packets(fd, buffer, &held, packet * 256);
        if (count < 0) { close(fd); fd = -1; continue; }
        for (int i = 0; i < count; ++i) {
            const uint8_t *ts = buffer + i * packet;
            if ((((unsigned)(ts[1] & 0x1f) << 8) | ts[2]) == filter->pid) message_packet(filter, ts);
        }
        size_t used = (size_t)count * packet;
        memmove(buffer, buffer + used, held - used); held -= used;
    }
    if (fd >= 0) close(fd);
    free(buffer);
    return NULL;
}

void NEXUS_Message_GetDefaultSettings(uint32_t *settings)
{
    FORWARD_VOID(NEXUS_Message_GetDefaultSettings, settings, 0, 0, 0);
    if (settings) memset(settings, 0, 0x24), settings[0] = 4096;
}

uintptr_t NEXUS_Message_Open(const uint32_t *settings)
{
    FORWARD(NEXUS_Message_Open, settings, 0, 0, 0);
    size_t size = settings && settings[0] >= 1024 && settings[0] <= 1024 * 1024 ? settings[0] : 32768;
    pthread_mutex_lock(&lock);
    for (int i = 0; i < message_count; ++i) {
        struct Message *filter = &messages[i];
        if (filter->used) continue;
        memset(filter, 0, sizeof *filter);
        filter->data = malloc(size);
        if (!filter->data) break;
        filter->capacity = size; filter->used = 1;
        pthread_mutex_init(&filter->lock, NULL);
        pthread_mutex_unlock(&lock);
        return message_base + (uintptr_t)i;
    }
    pthread_mutex_unlock(&lock);
    return 0;
}

void NEXUS_Message_GetDefaultStartSettings(uintptr_t handle, uint32_t *settings)
{
    FORWARD_VOID(NEXUS_Message_GetDefaultStartSettings, handle, settings, 0, 0);
    if (!settings) return;
    memset(settings, 0, 16);
    memset(settings + 4, 0xff, 48);
}

int NEXUS_Message_Start(uintptr_t handle, const uint32_t *settings)
{
    FORWARD(NEXUS_Message_Start, handle, settings, 0, 0);
    struct Message *filter = message(handle);
    unsigned band, pid;
    if (!filter || !settings || pid_of(settings[0], &band, &pid) < 0) return invalid;
    if (filter->running) return ok;
    const uint8_t *bytes = (const uint8_t *)(settings + 4);
    memcpy(filter->mask, bytes, 16);
    memcpy(filter->coefficient, bytes + 16, 16);
    filter->band = band; filter->pid = pid;
    filter->length = 0; filter->assembling = 0; filter->stop = 0;
    if (pthread_create(&filter->thread, NULL, message_feed, filter)) return invalid;
    filter->running = 1;
    fprintf(stderr, "OPENTE3_TRANSPORT_MESSAGE_START band=%u pid=%#x table=%#x/%#x\n",
            band, pid, filter->coefficient[0], (uint8_t)~filter->mask[0]);
    return ok;
}

void NEXUS_Message_Stop(uintptr_t handle)
{
    FORWARD_VOID(NEXUS_Message_Stop, handle, 0, 0, 0);
    struct Message *filter = message(handle);
    if (!filter || !filter->running) return;
    __atomic_store_n(&filter->stop, 1, __ATOMIC_RELEASE);
    pthread_join(filter->thread, NULL);
    filter->running = 0;
}

void NEXUS_Message_Close(uintptr_t handle)
{
    FORWARD_VOID(NEXUS_Message_Close, handle, 0, 0, 0);
    struct Message *filter = message(handle);
    if (!filter) return;
    if (filter->running) NEXUS_Message_Stop(handle);
    pthread_mutex_destroy(&filter->lock);
    free(filter->data);
    pthread_mutex_lock(&lock);
    memset(filter, 0, sizeof *filter);
    pthread_mutex_unlock(&lock);
}

int NEXUS_Message_GetBuffer(uintptr_t handle, const void **buffer, size_t *size)
{
    FORWARD(NEXUS_Message_GetBuffer, handle, buffer, size, 0);
    struct Message *filter = message(handle);
    if (!filter || !buffer || !size) return invalid;
    pthread_mutex_lock(&filter->lock);
    *buffer = filter->length ? filter->data : NULL; *size = filter->length;
    pthread_mutex_unlock(&filter->lock);
    return ok;
}

int NEXUS_Message_ReadComplete(uintptr_t handle, size_t amount)
{
    FORWARD(NEXUS_Message_ReadComplete, handle, amount, 0, 0);
    struct Message *filter = message(handle);
    if (!filter) return invalid;
    pthread_mutex_lock(&filter->lock);
    if (amount > filter->length) amount = filter->length;
    memmove(filter->data, filter->data + amount, filter->length - amount);
    filter->length -= amount;
    pthread_mutex_unlock(&filter->lock);
    return ok;
}

/* ---- Security: clear streams only; keys are accepted and unused ------ */

void NEXUS_Security_GetDefaultAlgorithmSettings(void *settings)
{
    FORWARD_VOID(NEXUS_Security_GetDefaultAlgorithmSettings, settings, 0, 0, 0);
}
int NEXUS_Security_ConfigAlgorithm(uintptr_t slot, const void *settings)
{
    FORWARD(NEXUS_Security_ConfigAlgorithm, slot, settings, 0, 0);
    return ok;
}
void NEXUS_Security_GetDefaultClearKey(void *key)
{
    FORWARD_VOID(NEXUS_Security_GetDefaultClearKey, key, 0, 0, 0);
}
int NEXUS_Security_LoadClearKey(uintptr_t slot, const void *key)
{
    FORWARD(NEXUS_Security_LoadClearKey, slot, key, 0, 0);
    return ok;
}
int NEXUS_Security_AddPidChannelToKeySlot(uintptr_t slot, uintptr_t channel)
{
    FORWARD(NEXUS_Security_AddPidChannelToKeySlot, slot, channel, 0, 0);
    return ok;
}
int NEXUS_Security_RemovePidChannelFromKeySlot(uintptr_t slot, uintptr_t channel)
{
    FORWARD(NEXUS_Security_RemovePidChannelFromKeySlot, slot, channel, 0, 0);
    return ok;
}
