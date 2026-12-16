/* Actual nexus_live.h + actual nexus_transport.c metadata; only the host
 * decoder/Playpump boundary is stubbed. Loopback feeders exercise real TCP. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

struct Playpump { void *buffer; unsigned capacity, generation; };
static struct Playpump playpumps[8];
static pthread_mutex_t fixture_lock = PTHREAD_MUTEX_INITIALIZER;
static unsigned next_generation;
struct Stats { unsigned opens, closes, starts, audio, pump_starts, packets, writes; };
static struct Stats stats[8];
static int backpressure, fail_data, closed_while_writing, inflight[8];
static int video_enabled[8];
static uint32_t selected_audio[8];
static unsigned fail_applied_op;
static uint16_t feeder_ports[4];
static struct Playpump *get_playpump(uintptr_t handle)
{
    assert(handle >= 0x700 && handle < 0x708);
    struct Playpump *pump = &playpumps[handle - 0x700];
    return pump->buffer ? pump : NULL;
}
static uint32_t decoder_token(struct Playpump *pump)
{ return ((uint32_t)getpid() << 8) | (uint32_t)(pump - playpumps + 1); }
static int decoder_send(struct Playpump *pump, unsigned op, const void *data,
                        unsigned size, int reply)
{
    (void)reply;
    pthread_mutex_lock(&fixture_lock);
    assert(pump >= playpumps && pump < playpumps + 8 && pump->buffer);
    unsigned at = (unsigned)(pump - playpumps);
    if (op == 3) {
        assert(size == 8 && ntohl(((const uint32_t *)data)[0]) <= 0x1fff);
        ++stats[at].starts;
        video_enabled[at] = 1;
    } else if (op == 10) {
        assert(size == 4); ++stats[at].audio;
        selected_audio[at] = ntohl(*(const uint32_t *)data);
    } else { assert(op == 4); video_enabled[at] = 0; }
    /* The host applies the request, but its acknowledgement is lost. */
    int failed = op == fail_applied_op;
    if (failed) fail_applied_op = 0;
    pthread_mutex_unlock(&fixture_lock);
    return failed;
}
#define OPENTE3_LIVE_FEEDER_ADDRESS 0x7f000001u
#define OPENTE3_LIVE_FEEDER_PORT(tuner) feeder_ports[tuner]
static void opente3_live_before_close(struct Playpump *pump) { assert(pump && pump->buffer); }
#include "nexus_live.h"

int opente3_playpump_pid(uintptr_t channel) { (void)channel; return -1; }
uintptr_t NEXUS_PidChannel_Open(unsigned, unsigned, const void *);
void NEXUS_PidChannel_Close(uintptr_t);
void NEXUS_PidChannel_CloseAll(unsigned);
int NEXUS_ParserBand_SetSettings(unsigned, const uint32_t *);

void NEXUS_Playpump_GetDefaultOpenSettings(uint32_t settings[3])
{ settings[0] = 65536; settings[1] = settings[2] = 0; }
uintptr_t NEXUS_Playpump_Open(unsigned index, const uint32_t settings[3])
{
    (void)index;
    pthread_mutex_lock(&fixture_lock);
    for (unsigned i = 0; i < 8; ++i) if (!playpumps[i].buffer) {
        playpumps[i].buffer = calloc(1, settings[0]); assert(playpumps[i].buffer);
        playpumps[i].capacity = settings[0]; playpumps[i].generation = ++next_generation;
        ++stats[i].opens;
        pthread_mutex_unlock(&fixture_lock); return 0x700 + i;
    }
    pthread_mutex_unlock(&fixture_lock); return 0;
}
int NEXUS_Playpump_Start(uintptr_t handle)
{
    pthread_mutex_lock(&fixture_lock);
    assert(get_playpump(handle)); ++stats[handle - 0x700].pump_starts;
    pthread_mutex_unlock(&fixture_lock); return 0;
}
void NEXUS_Playpump_Stop(uintptr_t handle) { assert(get_playpump(handle)); }
void NEXUS_Playpump_Close(uintptr_t handle)
{
    pthread_mutex_lock(&fixture_lock);
    struct Playpump *pump = get_playpump(handle); assert(pump);
    if (inflight[handle - 0x700]) ++closed_while_writing;
    free(pump->buffer); memset(pump, 0, sizeof *pump); ++stats[handle - 0x700].closes;
    pthread_mutex_unlock(&fixture_lock);
}
int NEXUS_Playpump_GetBuffer(uintptr_t handle, void **buffer, unsigned *size)
{
    pthread_mutex_lock(&fixture_lock);
    struct Playpump *pump = get_playpump(handle); assert(pump);
    *buffer = backpressure ? NULL : pump->buffer;
    *size = backpressure ? 0 : pump->capacity;
    pthread_mutex_unlock(&fixture_lock); return 0;
}
int NEXUS_Playpump_ReadComplete(uintptr_t handle, unsigned skip, unsigned size)
{
    pthread_mutex_lock(&fixture_lock);
    struct Playpump *pump = get_playpump(handle); assert(pump);
    assert(!skip && size && size <= pump->capacity && !(size % 188));
    for (unsigned i = 0; i < size; i += 188) assert(((uint8_t *)pump->buffer)[i] == 0x47);
    if (fail_data) { --fail_data; pthread_mutex_unlock(&fixture_lock); return 8; }
    ++inflight[handle - 0x700];
    ++stats[handle - 0x700].writes; stats[handle - 0x700].packets += size / 188;
    pthread_mutex_unlock(&fixture_lock);
    usleep(500);
    pthread_mutex_lock(&fixture_lock);
    assert(pump->buffer); --inflight[handle - 0x700];
    pthread_mutex_unlock(&fixture_lock); return 0;
}

struct Feeder {
    int listen_fd, stop, pause, drop;
    pthread_t thread;
    unsigned accepted;
};
static struct Feeder feeders[4];
static void *feeder_run(void *argument)
{
    struct Feeder *feeder = argument;
    int clients[8]; unsigned offsets[8];
    for (unsigned i = 0; i < 8; ++i) { clients[i] = -1; offsets[i] = 0; }
    uint8_t stream[188 * 4];
    memset(stream, 0x11, sizeof stream);
    for (unsigned i = 0; i < sizeof stream; i += 188) stream[i] = 0x47;
    for (;;) {
        pthread_mutex_lock(&fixture_lock);
        int stop = feeder->stop, pause = feeder->pause, drop = feeder->drop;
        feeder->drop = 0;
        pthread_mutex_unlock(&fixture_lock);
        if (stop) break;
        if (drop) for (unsigned i = 0; i < 8; ++i) if (clients[i] >= 0) {
            close(clients[i]); clients[i] = -1;
        }
        int fd = accept4(feeder->listen_fd, NULL, NULL, SOCK_NONBLOCK | SOCK_CLOEXEC);
        if (fd >= 0) {
            unsigned i;
            for (i = 0; i < 8 && clients[i] >= 0; ++i) {}
            assert(i < 8); clients[i] = fd; offsets[i] = 0;
            const uint8_t prefix[] = {0, 1, 0x47, 2, 3, 4, 5};
            assert(send(fd, prefix, sizeof prefix, MSG_NOSIGNAL) == sizeof prefix);
            pthread_mutex_lock(&fixture_lock); ++feeder->accepted; pthread_mutex_unlock(&fixture_lock);
        }
        if (!pause) for (unsigned i = 0; i < 8; ++i) if (clients[i] >= 0) {
            unsigned count = sizeof stream - offsets[i];
            if (count > 301) count = 301; /* deliberately fragment TS packets */
            ssize_t sent = send(clients[i], stream + offsets[i], count, MSG_NOSIGNAL | MSG_DONTWAIT);
            if (sent > 0) offsets[i] = (offsets[i] + (unsigned)sent) % sizeof stream;
            else if (sent == 0 || (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) {
                close(clients[i]); clients[i] = -1;
            }
        }
        usleep(2000);
    }
    for (unsigned i = 0; i < 8; ++i) if (clients[i] >= 0) close(clients[i]);
    return NULL;
}
static void feeders_start(void)
{
    for (unsigned i = 0; i < 4; ++i) {
        int fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0); assert(fd >= 0);
        struct sockaddr_in addr = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
        assert(!bind(fd, (struct sockaddr *)&addr, sizeof addr));
        socklen_t size = sizeof addr; assert(!getsockname(fd, (struct sockaddr *)&addr, &size));
        feeder_ports[i] = ntohs(addr.sin_port); assert(!listen(fd, 8));
        feeders[i].listen_fd = fd;
        assert(!pthread_create(&feeders[i].thread, NULL, feeder_run, &feeders[i]));
    }
}
static unsigned stat_value(unsigned at, unsigned kind)
{
    pthread_mutex_lock(&fixture_lock);
    unsigned result = kind == 0 ? stats[at].writes : kind == 1 ? stats[at].starts
        : kind == 2 ? stats[at].audio : kind == 3 ? stats[at].closes : stats[at].pump_starts;
    pthread_mutex_unlock(&fixture_lock); return result;
}
static unsigned accepts(unsigned tuner)
{
    pthread_mutex_lock(&fixture_lock); unsigned count = feeders[tuner].accepted;
    pthread_mutex_unlock(&fixture_lock); return count;
}
static void wait_stat(unsigned at, unsigned kind, unsigned target)
{
    for (unsigned i = 0; i < 2000; ++i) {
        if (stat_value(at, kind) >= target) return;
        usleep(1000);
    }
    fprintf(stderr, "timeout: slot=%u kind=%u actual=%u target=%u\n", at, kind, stat_value(at, kind), target);
    abort();
}
static void wait_finished(struct Opente3Live *live)
{
    for (unsigned i = 0; i < 2000; ++i) {
        pthread_mutex_lock(&live->lock); int finished = live->finished; pthread_mutex_unlock(&live->lock);
        if (finished) return;
        usleep(1000);
    }
    assert(!"worker failed to stop after stale PID");
}
static double now(void)
{
    struct timespec t; assert(!clock_gettime(CLOCK_MONOTONIC, &t)); return t.tv_sec + t.tv_nsec / 1e9;
}
static void begin(uintptr_t channel, unsigned owner, unsigned expected_slot)
{
    unsigned pid = 0; struct Playpump *pump = opente3_live_decoder_acquire(channel, &pid, owner);
    assert(pump == &playpumps[expected_slot]);
    assert(!opente3_live_decoder_started(owner, pid, owner ? 7 : 2));
}
int main(void)
{
    assert(!setenv("OPENTE3_NATIVE_TUNERS", "1", 1)); feeders_start();
    uint32_t defaults[3]; NEXUS_Playpump_GetDefaultOpenSettings(defaults);
    uintptr_t firmware = NEXUS_Playpump_Open(0, defaults); assert(firmware == 0x700);
    uintptr_t video = NEXUS_PidChannel_Open(3, 101, NULL), audio = NEXUS_PidChannel_Open(3, 102, NULL);
    unsigned band, pid; uint64_t generation, second_generation;
    assert(opente3_tuner_pid_info(video, &band, &pid, &generation) && band == 3 && pid == 101);
    assert(!opente3_live_decoder_acquire(0x1000, &pid, 0));
    assert(!opente3_live_decoder_acquire(video, &pid, 3));
    assert(!opente3_live_decoder_acquire(video, NULL, 0));
    assert(opente3_tuner_feed_index(3) == 0 && opente3_tuner_feed_index(6) == 3
        && opente3_tuner_feed_index(7) == 3);
    uintptr_t unknown = NEXUS_PidChannel_Open(2, 103, NULL);
    assert(!opente3_tuner_pid_info(unknown, NULL, NULL, NULL)); NEXUS_PidChannel_Close(unknown);
    begin(video, 0, 1); wait_stat(1, 0, 2);
    begin(audio, 1, 1); assert(opente3_live_owner[0] == opente3_live_owner[1]);
    assert(opente3_live_decoder_started(0, 999, 2) == 2);
    unsigned before = stat_value(1, 0), connections = accepts(0);
    usleep(20000); assert(accepts(0) == connections && stat_value(1, 0) > before);
    assert(stats[0].opens == 1 && !stats[0].closes); /* firmware pump never stolen */
    puts("PASS real free slot, exact tuner validation, shared video/audio feeder, complete fragmented TS");

    /* A recording/PSI subscriber is independent of the decoder subscriber. */
    int observer = opente3_live_connect(0); assert(observer >= 0);
    uint8_t observer_data[188 * 2]; assert(recv(observer, observer_data, sizeof observer_data, 0) > 0);
    close(observer);
    unsigned starts = stat_value(1, 1), audios = stat_value(1, 2), pumps = stat_value(1, 4);
    pthread_mutex_lock(&fixture_lock); feeders[0].drop = 1; pthread_mutex_unlock(&fixture_lock);
    wait_stat(1, 1, starts + 1); wait_stat(1, 2, audios + 1); wait_stat(1, 4, pumps + 1);
    before = stat_value(1, 0);
    pthread_mutex_lock(&fixture_lock); fail_data = 1; pthread_mutex_unlock(&fixture_lock);
    wait_stat(1, 1, starts + 2); wait_stat(1, 0, before + 2);
    puts("PASS independent subscriptions, feeder reconnect and decoder transport failure replay");

    before = stat_value(1, 0); opente3_live_decoder_release(0);
    assert(!opente3_live_owner[0] && opente3_live_owner[1]);
    pthread_mutex_lock(&fixture_lock); assert(!video_enabled[1]); pthread_mutex_unlock(&fixture_lock);
    wait_stat(1, 0, before + 2); assert(!stat_value(1, 3));

    /* A failed first START owns no ready video, while ready audio retains
     * the pump. Its applied host request still needs a final STOP. */
    struct Playpump *pending = opente3_live_decoder_acquire(video, &pid, 0);
    assert(pending == &playpumps[1] && !opente3_live_owner[0]->owners[0].ready);
    pthread_mutex_lock(&opente3_live_owner[0]->lock);
    pthread_mutex_lock(&fixture_lock); fail_applied_op = 3; pthread_mutex_unlock(&fixture_lock);
    uint32_t partial_start[] = {htonl(pid), htonl(2)};
    assert(decoder_send(pending, 3, partial_start, sizeof partial_start, 1));
    pthread_mutex_lock(&fixture_lock); assert(video_enabled[1]); pthread_mutex_unlock(&fixture_lock);
    pthread_mutex_unlock(&opente3_live_owner[0]->lock);
    opente3_live_decoder_release(0);
    pthread_mutex_lock(&fixture_lock); assert(!video_enabled[1]); pthread_mutex_unlock(&fixture_lock);
    assert(opente3_live_owner[1] && !stat_value(1, 3));

    /* Failed AUDIO selection must restore the other ready audio owner. */
    uintptr_t alternate_audio = NEXUS_PidChannel_Open(3, 103, NULL);
    pending = opente3_live_decoder_acquire(alternate_audio, &pid, 2);
    assert(pending == &playpumps[1] && !opente3_live_owner[2]->owners[2].ready);
    pthread_mutex_lock(&opente3_live_owner[2]->lock);
    pthread_mutex_lock(&fixture_lock); fail_applied_op = 10; pthread_mutex_unlock(&fixture_lock);
    uint32_t partial_audio = htonl(pid);
    assert(decoder_send(pending, 10, &partial_audio, sizeof partial_audio, 1));
    pthread_mutex_lock(&fixture_lock); assert(selected_audio[1] == 103); pthread_mutex_unlock(&fixture_lock);
    pthread_mutex_unlock(&opente3_live_owner[2]->lock);
    opente3_live_decoder_release(2);
    pthread_mutex_lock(&fixture_lock); assert(selected_audio[1] == 102); pthread_mutex_unlock(&fixture_lock);
    assert(opente3_live_owner[1] && !stat_value(1, 3)); NEXUS_PidChannel_Close(alternate_audio);
    puts("PASS applied START/AUDIO with lost acknowledgements disables video and restores shared audio");

    pthread_mutex_lock(&fixture_lock); backpressure = 1; pthread_mutex_unlock(&fixture_lock);
    double started = now(); opente3_live_decoder_release(1); assert(now() - started < .5);
    assert(stat_value(1, 3) == 1 && !closed_while_writing);
    pthread_mutex_lock(&fixture_lock); backpressure = 0; pthread_mutex_unlock(&fixture_lock);
    puts("PASS release retains remaining owner; backpressure shutdown joins before close");

    begin(video, 0, 1); wait_stat(1, 0, before + 3);
    NEXUS_PidChannel_Close(video); uintptr_t reused = NEXUS_PidChannel_Open(3, 101, NULL);
    assert(reused == video && opente3_tuner_pid_info(reused, NULL, NULL, &second_generation));
    assert(second_generation != generation);
    wait_finished(opente3_live_owner[0]); assert(opente3_live_decoder_started(0, 101, 2) == 2);
    begin(reused, 0, 1);
    uint32_t route[] = {1, 8}; assert(!NEXUS_ParserBand_SetSettings(3, route));
    wait_finished(opente3_live_owner[0]);
    begin(reused, 0, 1);
    uint64_t route_generation; assert(opente3_tuner_pid_info(reused, NULL, NULL, &route_generation));
    assert(!NEXUS_ParserBand_SetSettings(3, route));
    assert(opente3_tuner_pid_info(reused, NULL, NULL, &second_generation) && route_generation == second_generation);
    opente3_live_decoder_release(0);
    puts("PASS closed/reused PID rejection, changed parser routing retirement, unchanged routing stable");

    uintptr_t channels[4]; const unsigned bands[] = {3, 4, 5, 6};
    for (unsigned i = 0; i < 4; ++i) channels[i] = NEXUS_PidChannel_Open(bands[i], 200 + i, NULL);
    begin(channels[0], 0, 1); begin(channels[1], 1, 2); begin(channels[2], 2, 3);
    wait_stat(2, 0, 1); wait_stat(3, 0, 1);
    assert(opente3_live_owner[0] != opente3_live_owner[1] && opente3_live_owner[1] != opente3_live_owner[2]);
    /* Reassign one owner to the fourth tuner; previous band is joined/closed. */
    before = stat_value(3, 0);
    begin(channels[3], 2, 3);
    assert(opente3_live_owner[2]->band == 6 && opente3_live_owner[2]->tuner == 3);
    wait_stat(3, 0, before + 1); assert(accepts(3));
    uintptr_t legacy_band = NEXUS_PidChannel_Open(7, 207, NULL);
    before = stat_value(3, 0);
    begin(legacy_band, 2, 3);
    assert(opente3_live_owner[2]->band == 7 && opente3_live_owner[2]->tuner == 3);
    wait_stat(3, 0, before + 1);
    NEXUS_PidChannel_CloseAll(4); wait_finished(opente3_live_owner[1]);
    opente3_live_decoder_release(0); opente3_live_decoder_release(1); opente3_live_decoder_release(2);
    NEXUS_PidChannel_Close(legacy_band);
    puts("PASS multiple tuners, band6/band7 feeder3, owner retune, CloseAll generation retirement");

    uintptr_t reserved[7];
    for (unsigned i = 0; i < 7; ++i) { reserved[i] = NEXUS_Playpump_Open(0, defaults); assert(reserved[i]); }
    assert(!opente3_live_decoder_acquire(reused, &pid, 0));
    for (unsigned i = 0; i < 7; ++i) NEXUS_Playpump_Close(reserved[i]);
    puts("PASS exhausted slots fail safely without stealing firmware pumps");

    pthread_mutex_lock(&fixture_lock); feeders[0].pause = 1; pthread_mutex_unlock(&fixture_lock);
    begin(reused, 0, 1); usleep(20000);
    started = now(); opente3_live_shutdown(); assert(now() - started < .5);
    assert(!closed_while_writing && !opente3_live_owner[0]);
    NEXUS_Playpump_Close(firmware);
    for (unsigned i = 0; i < 4; ++i) {
        pthread_mutex_lock(&fixture_lock); feeders[i].stop = 1; pthread_mutex_unlock(&fixture_lock);
        pthread_join(feeders[i].thread, NULL); close(feeders[i].listen_fd);
    }
    puts("PASS idle receiver shutdown and process cleanup");
    return 0;
}
