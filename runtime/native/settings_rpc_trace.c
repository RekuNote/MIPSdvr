/* Timing-only forwarding hooks for the original synchronous TvBus client.
 * IDA 9.1: libtvbushelpers Start 0x1194c, SimpleCall 0x11e74,
 * Shutdown 0x11a94. Never change requests, replies, timeouts or return values.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

static uint64_t now_us(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000000 + now.tv_nsec / 1000;
}

static void *resolve(const char *name)
{
    void *library = dlopen("/lib/libtvbushelpers.so", RTLD_LAZY);
    void *function = library ? dlsym(library, name) : NULL;
    if (!function) abort();
    return function;
}

unsigned long trace_settings_start(void *self)
    __asm__("_ZN19TvBusSyncHandlerTmk5StartEv");
unsigned long trace_settings_start(void *self)
{
    typedef unsigned long (*Call)(void *);
    Call call = resolve("_ZN19TvBusSyncHandlerTmk5StartEv");
    uint64_t start = now_us();
    unsigned long result = call(self);
    uint64_t elapsed = now_us() - start;
    if (elapsed > 100000)
        fprintf(stderr, "OPENTE3_RPC_START pid=%d elapsed_us=%llu result=%#lx\n",
                getpid(), (unsigned long long)elapsed, result);
    return result;
}

unsigned long trace_settings_call(void *self, unsigned long protocol,
                                 unsigned long checksum, void *request, void *reply)
    __asm__("_ZN19TvBusSyncHandlerTmk10SimpleCallEmmP14TvIdlStructTmkR3refIS0_E");
unsigned long trace_settings_call(void *self, unsigned long protocol,
                                 unsigned long checksum, void *request, void *reply)
{
    typedef unsigned long (*Call)(void *, unsigned long, unsigned long, void *, void *);
    Call call = resolve("_ZN19TvBusSyncHandlerTmk10SimpleCallEmmP14TvIdlStructTmkR3refIS0_E");
    uint64_t start = now_us();
    unsigned long result = call(self, protocol, checksum, request, reply);
    uint64_t elapsed = now_us() - start;
    if (protocol == 0x2c25 || elapsed > 1000000)
        fprintf(stderr, "OPENTE3_RPC_CALL pid=%d protocol=%#lx elapsed_us=%llu result=%#lx\n",
                getpid(), protocol, (unsigned long long)elapsed, result);
    return result;
}

unsigned long trace_settings_shutdown(void *self)
    __asm__("_ZN19TvBusSyncHandlerTmk8ShutdownEv");
unsigned long trace_settings_shutdown(void *self)
{
    typedef unsigned long (*Call)(void *);
    Call call = resolve("_ZN19TvBusSyncHandlerTmk8ShutdownEv");
    uint64_t start = now_us();
    unsigned long result = call(self);
    uint64_t elapsed = now_us() - start;
    if (elapsed > 100000)
        fprintf(stderr, "OPENTE3_RPC_SHUTDOWN pid=%d elapsed_us=%llu\n",
                getpid(), (unsigned long long)elapsed);
    return result;
}
