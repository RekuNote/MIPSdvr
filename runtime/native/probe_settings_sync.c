/* Load only in the firmware's original tivosh. Read settings via its original
 * synchronous utility (not a replacement server and not a timed async probe).
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <time.h>

static uint64_t now_us(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000000 + now.tv_nsec / 1000;
}

int Probe_Init(void *interp)
{
    (void)interp;
    typedef long (*GetLong)(unsigned long, unsigned long, long);
    GetLong call = dlsym(RTLD_DEFAULT, "_ZN14TvSettingsUtil7GetLongEmml");
    if (!call) {fprintf(stderr, "OPENTE3_SYNC_PROBE unresolved\n"); return 1;}
    for (int i=0; i<8; ++i) {
        uint64_t start = now_us();
        long value = call(0x2c25, 0x7b6c6e, 1);
        fprintf(stderr, "OPENTE3_SYNC_PROBE sample=%d elapsed_us=%llu value=%ld\n", i,
                (unsigned long long)(now_us()-start), value);
    }
    return 0;
}
