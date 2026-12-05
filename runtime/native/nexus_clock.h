/* Original Premiere Nexus clock boundary, used by the native tuner transport.
 * bcm7405.ko GetTimebaseSettings 0x22590 copies exactly 0x6c bytes. Its
 * SetStcRate 0x24398 stores an 8-bit numerator / (encoded denominator + 1).
 * These software clocks follow decoded PTS or monotonic time; accepting a
 * Timebase recovery configuration does not assert hardware PCR lock.
 */
#ifndef OPENTE3_NEXUS_CLOCK_H
#define OPENTE3_NEXUS_CLOCK_H

#include <dlfcn.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum { opente3_timebase_bytes=108, opente3_timebase_count=1, opente3_stc_count=2 };
struct Opente3ClockObservation {
    double monotonic_seconds;
    uint32_t pts45, generation;
    unsigned decoded_valid;
};
/* Defined by the including adapter. decoded_valid must name the matching
 * decoder generation, rather than another pump's last presented picture. */
static struct Opente3ClockObservation opente3_clock_observe(void);

struct Opente3StcClock {
    uint32_t value, pts45, generation, numerator, encoded_denominator;
    double monotonic_seconds, fractional_ticks;
    unsigned initialized, frozen, decoded_anchor;
};
static struct Opente3StcClock opente3_stc_clocks[opente3_stc_count];
/* Initial software state is disabled/free running, using the fields written
 * by the original HPK DisablePcrRecovery (0xaf360), not guessed board state. */
static uint32_t opente3_timebase_settings[opente3_timebase_count][27]={{1,0,3}};
static pthread_mutex_t opente3_clock_lock=PTHREAD_MUTEX_INITIALIZER;

static int opente3_nexus_clock_native(void)
{
    const char *flag=getenv("OPENTE3_NATIVE_TUNERS");
    return (flag && !strcmp(flag,"1")) || !access("/dev/nim0",F_OK);
}

static int opente3_clock_observation_valid(struct Opente3ClockObservation observation)
{
    /* Reject NaN/infinite/negative observations before updating an anchor. */
    return observation.monotonic_seconds>=0 && observation.monotonic_seconds<1e12;
}

/* Caller holds opente3_clock_lock. A new decoded source establishes an anchor
 * without importing its unrelated absolute PTS. Decode deltas are already
 * paced by the media rate and must never be multiplied by the STC rate again. */
static int opente3_stc_clock_update(struct Opente3StcClock *clock,
                                   struct Opente3ClockObservation observation)
{
    if(!opente3_clock_observation_valid(observation))return 2;
    if(!clock->initialized) {
        clock->value=observation.decoded_valid?observation.pts45:0;
        clock->numerator=1;clock->encoded_denominator=0;
        clock->fractional_ticks=0;clock->initialized=1;
    } else if(observation.monotonic_seconds<clock->monotonic_seconds) {
        /* A caller can sample before another thread, then acquire this lock
           later. Keep the newer settled state; set/rate/freeze may still act
           on it without rewinding either source anchor. */
        return 0;
    } else if(!clock->frozen) {
        double elapsed=observation.monotonic_seconds-clock->monotonic_seconds;
        uint32_t delta=observation.pts45-clock->pts45;
        if(observation.decoded_valid && clock->decoded_anchor &&
           observation.generation==clock->generation && delta<=INT32_MAX) {
            clock->value+=delta;clock->fractional_ticks=0;
        } else {
            double ticks=elapsed*45000.0*clock->numerator/
                (clock->encoded_denominator+1u)+clock->fractional_ticks;
            /* Reduce modulo 2^32 before conversion. This also avoids adding
               64-bit float conversion helpers to the original firmware ABI. */
            uint32_t wraps=(uint32_t)(ticks/4294967296.0);
            ticks-=(double)wraps*4294967296.0;
            uint32_t whole=(uint32_t)ticks;
            clock->value+=whole;
            clock->fractional_ticks=ticks-whole;
        }
    }
    clock->monotonic_seconds=observation.monotonic_seconds;
    clock->pts45=observation.pts45;clock->generation=observation.generation;
    clock->decoded_anchor=!!observation.decoded_valid;
    return 0;
}

static int opente3_stc_clock_get(unsigned index,struct Opente3ClockObservation observation,
                                uint32_t *value)
{
    if(index>=opente3_stc_count || !value)return 2;
    pthread_mutex_lock(&opente3_clock_lock);
    int result=opente3_stc_clock_update(&opente3_stc_clocks[index],observation);
    if(!result)*value=opente3_stc_clocks[index].value;
    pthread_mutex_unlock(&opente3_clock_lock);
    return result;
}

static int opente3_stc_clock_set(unsigned index,uint32_t value,
                                struct Opente3ClockObservation observation)
{
    if(index>=opente3_stc_count)return 2;
    pthread_mutex_lock(&opente3_clock_lock);
    int result=opente3_stc_clock_update(&opente3_stc_clocks[index],observation);
    if(!result) {
        opente3_stc_clocks[index].value=value;
        opente3_stc_clocks[index].fractional_ticks=0;
    }
    pthread_mutex_unlock(&opente3_clock_lock);
    return result;
}

static int opente3_stc_clock_freeze(unsigned index,int frozen,
                                   struct Opente3ClockObservation observation)
{
    if(index>=opente3_stc_count)return 2;
    pthread_mutex_lock(&opente3_clock_lock);
    int result=opente3_stc_clock_update(&opente3_stc_clocks[index],observation);
    if(!result)opente3_stc_clocks[index].frozen=!!frozen;
    pthread_mutex_unlock(&opente3_clock_lock);
    return result;
}

static int opente3_stc_clock_rate(unsigned index,uint32_t numerator,uint32_t encoded_denominator,
                                 struct Opente3ClockObservation observation)
{
    if(index>=opente3_stc_count)return 2;
    /* Match the original hardware adapter's reduction, including its encoded
       denominator. (1000,999) becomes (250,249), which is exactly rate 1. */
    while(numerator>=256 || encoded_denominator>=256) {
        numerator>>=1;encoded_denominator>>=1;
    }
    pthread_mutex_lock(&opente3_clock_lock);
    int result=opente3_stc_clock_update(&opente3_stc_clocks[index],observation);
    if(!result) {
        opente3_stc_clocks[index].numerator=numerator;
        opente3_stc_clocks[index].encoded_denominator=encoded_denominator;
    }
    pthread_mutex_unlock(&opente3_clock_lock);
    return result;
}

int NEXUS_StcChannel_SetRate(uintptr_t channel,unsigned numerator,unsigned encoded_denominator)
{
    if(!opente3_nexus_clock_native()) {
        typedef int (*Original)(uintptr_t,unsigned,unsigned);
        Original original=(Original)dlsym(RTLD_NEXT,"NEXUS_StcChannel_SetRate");
        return original?original(channel,numerator,encoded_denominator):8;
    }
    if(channel<stc_handle || channel>=stc_handle+opente3_stc_count)return 2;
    return opente3_stc_clock_rate((unsigned)(channel-stc_handle),numerator,
                                 encoded_denominator,opente3_clock_observe());
}

void NEXUS_Timebase_GetSettings(unsigned index,void *settings)
{
    if(!opente3_nexus_clock_native()) {
        typedef void (*Original)(unsigned,void*);
        Original original=(Original)dlsym(RTLD_NEXT,"NEXUS_Timebase_GetSettings");
        if(original)original(index,settings);
        return;
    }
    if(index>=opente3_timebase_count || !settings)return;
    pthread_mutex_lock(&opente3_clock_lock);
    memcpy(settings,opente3_timebase_settings[index],opente3_timebase_bytes);
    pthread_mutex_unlock(&opente3_clock_lock);
}

int NEXUS_Timebase_SetSettings(unsigned index,const void *settings)
{
    if(!opente3_nexus_clock_native()) {
        typedef int (*Original)(unsigned,const void*);
        Original original=(Original)dlsym(RTLD_NEXT,"NEXUS_Timebase_SetSettings");
        return original?original(index,settings):8;
    }
    if(index>=opente3_timebase_count || !settings)return 2;
    uint32_t next[27];memcpy(next,settings,sizeof next);
    /* Kernel 0x22e1c accepts source modes 0..5. HPK recovery mode 0
       configures the PCR PID at word 10 and rejects values >=0x2000. */
    if(next[0]>=6 || (!next[0] && next[10]>=0x2000))return 2;
    pthread_mutex_lock(&opente3_clock_lock);
    memcpy(opente3_timebase_settings[index],next,sizeof next);
    pthread_mutex_unlock(&opente3_clock_lock);
    return 0;
}

#endif
