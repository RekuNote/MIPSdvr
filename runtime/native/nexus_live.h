/* Native tuner PID -> existing host compressed transport. Included after
 * decoder_pid: the slot is an ordinary, independently allocated Playpump.
 * The firmware continues to own its recording and live-cache pumps. */
#ifndef OPENTE3_NEXUS_LIVE_H
#define OPENTE3_NEXUS_LIVE_H
#include <fcntl.h>
#include <poll.h>
#include <sys/time.h>

int opente3_tuner_pid_info(uintptr_t, unsigned *, unsigned *, uint64_t *);
int opente3_tuner_feed_index(unsigned);
void NEXUS_Playpump_GetDefaultOpenSettings(uint32_t settings[3]);
uintptr_t NEXUS_Playpump_Open(unsigned, const uint32_t settings[3]);
int NEXUS_Playpump_Start(uintptr_t);
int NEXUS_Playpump_GetBuffer(uintptr_t, void **, unsigned *);
int NEXUS_Playpump_ReadComplete(uintptr_t, unsigned, unsigned);
void NEXUS_Playpump_Stop(uintptr_t);
void NEXUS_Playpump_Close(uintptr_t);
/* Implemented by the decoder integration; ends a monitor holding this pump. */
static void opente3_live_before_close(struct Playpump *);

#ifndef OPENTE3_LIVE_FEEDER_ADDRESS
#define OPENTE3_LIVE_FEEDER_ADDRESS 0x0a000202u
#endif
#ifndef OPENTE3_LIVE_FEEDER_PORT
#define OPENTE3_LIVE_FEEDER_PORT(tuner) (11430u + (tuner))
#endif

enum { opente3_live_owners = 3, opente3_live_bands = 4, opente3_live_packet = 188 };
struct Opente3LiveOwner {
    uintptr_t channel;
    uint64_t generation;
    unsigned pid, codec;
    int used, ready;
};
struct Opente3Live {
    pthread_mutex_t lock;
    pthread_t thread;
    int active, thread_valid, stop, finished, fd;
    unsigned band, tuner;
    uintptr_t handle;
    struct Playpump *pump;
    struct Opente3LiveOwner owners[opente3_live_owners];
};
static struct Opente3Live opente3_live[opente3_live_bands];
static struct Opente3Live *opente3_live_owner[opente3_live_owners];
static pthread_mutex_t opente3_live_lifecycle = PTHREAD_MUTEX_INITIALIZER;
static pthread_once_t opente3_live_once = PTHREAD_ONCE_INIT;

static void opente3_live_init(void)
{
    for (unsigned i = 0; i < opente3_live_bands; ++i) {
        pthread_mutex_init(&opente3_live[i].lock, NULL);
        opente3_live[i].fd = -1;
    }
}
static void opente3_live_pause(void)
{
    struct timespec pause = {0, 5000000};
    nanosleep(&pause, NULL);
}
/* Caller holds this context's lock. Revalidate even while waiting for space;
 * a closed/reused PID or changed parser route cannot keep feeding old data. */
static unsigned opente3_live_valid(struct Opente3Live *live, int ready_only)
{
    unsigned count = 0;
    for (unsigned i = 0; i < opente3_live_owners; ++i) {
        struct Opente3LiveOwner *owner = &live->owners[i];
        unsigned band, pid;
        uint64_t generation;
        if (owner->used && (!ready_only || owner->ready)
            && opente3_tuner_pid_info(owner->channel, &band, &pid, &generation)
            && band == live->band && pid == owner->pid && generation == owner->generation)
            ++count;
    }
    return count;
}
static int opente3_live_connect(unsigned tuner)
{
    int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0) return -1;
    struct sockaddr_in host = {.sin_family = AF_INET,
        .sin_port = htons((uint16_t)OPENTE3_LIVE_FEEDER_PORT(tuner)),
        .sin_addr.s_addr = htonl(OPENTE3_LIVE_FEEDER_ADDRESS)};
    if (connect(fd, (struct sockaddr *)&host, sizeof host) && errno != EINPROGRESS) {
        close(fd); return -1;
    }
    struct pollfd writable = {.fd = fd, .events = POLLOUT};
    int error = 0;
    socklen_t size = sizeof error;
    if (poll(&writable, 1, 100) <= 0
        || getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &size) || error
        || fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) & ~O_NONBLOCK) < 0) {
        close(fd); return -1;
    }
    struct timeval timeout = {.tv_usec = 100000};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
    return fd;
}
static void opente3_live_disconnect(struct Opente3Live *live)
{
    pthread_mutex_lock(&live->lock);
    if (live->fd >= 0) { close(live->fd); live->fd = -1; }
    pthread_mutex_unlock(&live->lock);
}
/* Caller holds context lock. Replay only owners whose original Start has
 * succeeded. This also reopens the generation-registered DATA connection. */
static int opente3_live_replay(struct Opente3Live *live)
{
    if (NEXUS_Playpump_Start(live->handle)) return -1;
    for (unsigned i = 0; i < opente3_live_owners; ++i) {
        struct Opente3LiveOwner *owner = &live->owners[i];
        unsigned band, pid;
        uint64_t generation;
        if (!owner->used || !owner->ready
            || !opente3_tuner_pid_info(owner->channel, &band, &pid, &generation)
            || band != live->band || pid != owner->pid || generation != owner->generation)
            continue;
        uint32_t start[] = {htonl(owner->pid), htonl(owner->codec)};
        if (decoder_send(live->pump, i ? 10 : 3, start, i ? 4 : sizeof start, 1))
            return -1;
    }
    return 0;
}
static void *opente3_live_run(void *argument)
{
    struct Opente3Live *live = argument;
    uint8_t data[opente3_live_packet * 128];
    size_t held = 0;
    for (;;) {
        pthread_mutex_lock(&live->lock);
        int stop = live->stop || !opente3_live_valid(live, 0);
        unsigned ready = opente3_live_valid(live, 1);
        int fd = live->fd;
        pthread_mutex_unlock(&live->lock);
        if (stop) break;
        if (!ready) { opente3_live_pause(); continue; }
        if (fd < 0) {
            fd = opente3_live_connect(live->tuner);
            if (fd < 0) { opente3_live_pause(); continue; }
            pthread_mutex_lock(&live->lock);
            if (live->stop || !opente3_live_valid(live, 1)) {
                pthread_mutex_unlock(&live->lock); close(fd); continue;
            }
            live->fd = fd;
            int failed = opente3_live_replay(live);
            pthread_mutex_unlock(&live->lock);
            if (failed) { opente3_live_disconnect(live); opente3_live_pause(); continue; }
            held = 0;
        }
        /* Retain a fragmented tail, never pass an incomplete TS packet. On
         * corruption, search for the next sync; two available sync bytes must
         * agree before accepting a candidate boundary. */
        ssize_t got = recv(fd, data + held, sizeof data - held, 0);
        if (got <= 0) {
            if (got < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) continue;
            opente3_live_disconnect(live); held = 0; continue;
        }
        held += (size_t)got;
        size_t offset = 0;
        int failed = 0;
        while (held - offset >= opente3_live_packet) {
            if (data[offset] != 0x47
                || (held - offset >= 2 * opente3_live_packet
                    && data[offset + opente3_live_packet] != 0x47)) { ++offset; continue; }
            size_t bytes = opente3_live_packet;
            while (held - offset - bytes >= opente3_live_packet && data[offset + bytes] == 0x47)
                bytes += opente3_live_packet;
            void *buffer = NULL;
            unsigned available = 0;
            pthread_mutex_lock(&live->lock);
            stop = live->stop || !opente3_live_valid(live, 1);
            pthread_mutex_unlock(&live->lock);
            if (stop) break;
            if (NEXUS_Playpump_GetBuffer(live->handle, &buffer, &available)) { failed = 1; break; }
            if (!buffer || available < opente3_live_packet) { opente3_live_pause(); continue; }
            if (bytes > available) bytes = (available / opente3_live_packet) * opente3_live_packet;
            memcpy(buffer, data + offset, bytes);
            if (NEXUS_Playpump_ReadComplete(live->handle, 0, (unsigned)bytes)) { failed = 1; break; }
            offset += bytes;
        }
        if (stop) break;
        if (failed) { opente3_live_disconnect(live); held = 0; continue; }
        if (offset) { held -= offset; memmove(data, data + offset, held); }
    }
    opente3_live_disconnect(live);
    pthread_mutex_lock(&live->lock);
    live->finished = 1;
    pthread_mutex_unlock(&live->lock);
    return NULL;
}
/* Lifecycle mutex held; never hold the state lock over pthread_join. A
 * socket shutdown interrupts recv, and DATA/control calls have bounded I/O. */
static void opente3_live_retire(struct Opente3Live *live)
{
    pthread_mutex_lock(&live->lock);
    live->stop = 1;
    if (live->fd >= 0) shutdown(live->fd, SHUT_RDWR);
    pthread_mutex_unlock(&live->lock);
    if (live->thread_valid) pthread_join(live->thread, NULL);
    if (live->handle) {
        opente3_live_before_close(live->pump);
        NEXUS_Playpump_Stop(live->handle);
        NEXUS_Playpump_Close(live->handle);
    }
    for (unsigned i = 0; i < opente3_live_owners; ++i)
        if (opente3_live_owner[i] == live) opente3_live_owner[i] = NULL;
    live->active = live->thread_valid = live->stop = live->finished = 0;
    live->handle = 0; live->pump = NULL; live->fd = -1;
    memset(live->owners, 0, sizeof live->owners);
}
static void opente3_live_release_locked(unsigned owner)
{
    struct Opente3Live *live = opente3_live_owner[owner];
    if (!live) return;
    pthread_mutex_lock(&live->lock);
    int was_used = live->owners[owner].used;
    memset(&live->owners[owner], 0, sizeof live->owners[owner]);
    unsigned used = 0;
    for (unsigned i = 0; i < opente3_live_owners; ++i) used += !!live->owners[i].used;
    /* START/AUDIO can take effect even when its acknowledgement fails and
     * the owner never becomes ready. A reconnect can also replay START
     * between the caller's STOP and release. Serialize the final disable
     * with replay before retaining a shared pump for its other owners. */
    if (was_used) {
        if (!owner) decoder_send(live->pump, 4, NULL, 0, 0);
        else {
            uint32_t audio = htonl(0xffffffffu);
            for (unsigned i = 1; i < opente3_live_owners; ++i) {
                struct Opente3LiveOwner *other = &live->owners[i];
                unsigned band, pid;
                uint64_t generation;
                if (other->used && other->ready
                    && opente3_tuner_pid_info(other->channel, &band, &pid, &generation)
                    && band == live->band && pid == other->pid && generation == other->generation)
                    audio = htonl(other->pid);
            }
            decoder_send(live->pump, 10, &audio, sizeof audio, 0);
        }
    }
    pthread_mutex_unlock(&live->lock);
    opente3_live_owner[owner] = NULL;
    if (!used) opente3_live_retire(live);
}
static void opente3_live_decoder_release(unsigned owner)
{
    if (owner >= opente3_live_owners) return;
    pthread_once(&opente3_live_once, opente3_live_init);
    pthread_mutex_lock(&opente3_live_lifecycle);
    opente3_live_release_locked(owner);
    pthread_mutex_unlock(&opente3_live_lifecycle);
}
static struct Playpump *opente3_live_decoder_acquire(uintptr_t channel, unsigned *pid, unsigned owner)
{
    unsigned band, value;
    uint64_t generation;
    if (owner >= opente3_live_owners || !pid
        || !opente3_tuner_pid_info(channel, &band, &value, &generation)) return NULL;
    pthread_once(&opente3_live_once, opente3_live_init);
    pthread_mutex_lock(&opente3_live_lifecycle);
    struct Opente3Live *live = NULL;
    for (unsigned i = 0; i < opente3_live_bands; ++i) {
        struct Opente3Live *candidate = &opente3_live[i];
        if (!candidate->active) continue;
        pthread_mutex_lock(&candidate->lock);
        int stale = candidate->finished || !opente3_live_valid(candidate, 0);
        pthread_mutex_unlock(&candidate->lock);
        if (stale) opente3_live_retire(candidate);
        else if (candidate->band == band) live = candidate;
    }
    if (opente3_live_owner[owner] && opente3_live_owner[owner] != live)
        opente3_live_release_locked(owner);
    if (!live) {
        for (unsigned i = 0; i < opente3_live_bands; ++i)
            if (!opente3_live[i].active) { live = &opente3_live[i]; break; }
        uint32_t settings[3];
        NEXUS_Playpump_GetDefaultOpenSettings(settings);
        uintptr_t handle = live ? NEXUS_Playpump_Open(0, settings) : 0;
        if (!handle) { pthread_mutex_unlock(&opente3_live_lifecycle); return NULL; }
        live->handle = handle; live->pump = get_playpump(handle);
        live->band = band; live->tuner = (unsigned)opente3_tuner_feed_index(band);
        live->active = 1;
        if (!live->pump || NEXUS_Playpump_Start(handle)) {
            opente3_live_retire(live);
            pthread_mutex_unlock(&opente3_live_lifecycle); return NULL;
        }
    }
    pthread_mutex_lock(&live->lock);
    live->owners[owner] = (struct Opente3LiveOwner){.channel = channel,
        .generation = generation, .pid = value, .used = 1};
    pthread_mutex_unlock(&live->lock);
    opente3_live_owner[owner] = live;
    if (!live->thread_valid) {
        if (pthread_create(&live->thread, NULL, opente3_live_run, live)) {
            opente3_live_retire(live);
            pthread_mutex_unlock(&opente3_live_lifecycle); return NULL;
        }
        live->thread_valid = 1;
    }
    struct Playpump *pump = live->pump;
    *pid = value;
    pthread_mutex_unlock(&opente3_live_lifecycle);
    return pump;
}
static int opente3_live_decoder_started(unsigned owner, unsigned pid, unsigned codec)
{
    if (owner >= opente3_live_owners) return 2;
    pthread_once(&opente3_live_once, opente3_live_init);
    pthread_mutex_lock(&opente3_live_lifecycle);
    struct Opente3Live *live = opente3_live_owner[owner];
    int result = 2;
    int trace_route = 0;
    uint32_t source_handle = 0;
    unsigned source_band = 0, source_tuner = 0;
    uint64_t source_generation = 0;
    if (live) {
        pthread_mutex_lock(&live->lock);
        struct Opente3LiveOwner *state = &live->owners[owner];
        unsigned band, actual_pid;
        uint64_t generation;
        if (!live->stop && !live->finished && state->used && state->pid == pid
            && opente3_tuner_pid_info(state->channel, &band, &actual_pid, &generation)
            && band == live->band && actual_pid == pid && generation == state->generation) {
            trace_route = !state->ready || state->codec != codec;
            state->codec = codec; state->ready = 1; result = 0;
            if (trace_route) {
                source_handle = decoder_token(live->pump);
                source_band = live->band; source_tuner = live->tuner;
                source_generation = state->generation;
            }
        }
        pthread_mutex_unlock(&live->lock);
    }
    pthread_mutex_unlock(&opente3_live_lifecycle);
    if (trace_route) {
        /* Snapshot under the existing locks; diagnostics neither hold those
         * locks during I/O nor change the caller's errno. */
        int saved_errno = errno;
        fprintf(stderr, "OPENTE3_LIVE_SOURCE_ROUTE decoder_handle=%u owner=%u band=%u tuner=%u pid=%u generation=%llu\n",
            source_handle, owner, source_band, source_tuner, pid, (unsigned long long)source_generation);
        errno = saved_errno;
    }
    return result;
}
__attribute__((destructor)) static void opente3_live_shutdown(void)
{
    pthread_once(&opente3_live_once, opente3_live_init);
    pthread_mutex_lock(&opente3_live_lifecycle);
    for (unsigned i = 0; i < opente3_live_bands; ++i)
        if (opente3_live[i].active) opente3_live_retire(&opente3_live[i]);
    pthread_mutex_unlock(&opente3_live_lifecycle);
}
#endif
