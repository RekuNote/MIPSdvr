/* Includes the production header unchanged; only OS/firmware observation and
 * original-library forwarding boundaries are stubbed. Run as a static o32 ELF. */
#define _GNU_SOURCE
#include <assert.h>
#include <dlfcn.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
_Static_assert(sizeof(void*)==4,"Production MIPS o32 fixture");
enum {stc_handle=0x100};
static int nim_present,forward_calls,observation_calls,missing_original;
static uintptr_t forward_channel;
static unsigned forward_num,forward_den,forward_index;
static int original_rate(uintptr_t channel,unsigned numerator,unsigned denominator)
{
    ++forward_calls;forward_channel=channel;forward_num=numerator;forward_den=denominator;return 77;
}
static void original_get(unsigned index,void *settings)
{
    ++forward_calls;forward_index=index;if(settings)memset(settings,0x5a,108);
}
static int original_set(unsigned index,const void *settings)
{
    ++forward_calls;forward_index=index;(void)settings;return 78;
}
static void *fixture_dlsym(void *handle,const char *symbol)
{
    assert(handle==RTLD_NEXT);if(missing_original)return NULL;
    if(!strcmp(symbol,"NEXUS_StcChannel_SetRate"))return original_rate;
    if(!strcmp(symbol,"NEXUS_Timebase_GetSettings"))return original_get;
    if(!strcmp(symbol,"NEXUS_Timebase_SetSettings"))return original_set;
    abort();
}
static int fixture_access(const char *path,int mode)
{
    assert(!strcmp(path,"/dev/nim0") && mode==F_OK);return nim_present?0:-1;
}
#define dlsym fixture_dlsym
#define access fixture_access
#include "nexus_clock.h"
#undef access
#undef dlsym
static struct Opente3ClockObservation current;
static struct Opente3ClockObservation opente3_clock_observe(void)
{++observation_calls;return current;}

static struct Opente3ClockObservation observe(double seconds,uint32_t pts,unsigned valid,unsigned generation)
{
    return (struct Opente3ClockObservation){seconds,pts,generation,valid};
}
static void reset(void)
{
    memset(opente3_stc_clocks,0,sizeof opente3_stc_clocks);
    nim_present=forward_calls=observation_calls=missing_original=0;
    setenv("OPENTE3_NATIVE_TUNERS","1",1);current=observe(0,0,0,0);
}
static uint32_t value_at(double seconds,uint32_t pts,unsigned valid,unsigned generation)
{
    uint32_t value=0xbad;assert(!opente3_stc_clock_get(0,observe(seconds,pts,valid,generation),&value));return value;
}

static void test_timebase_bounds(void)
{
    reset();long page=sysconf(_SC_PAGESIZE);assert(page>108);
    unsigned char *input=mmap(NULL,(size_t)page*2,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
    unsigned char *output=mmap(NULL,(size_t)page*2,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
    assert(input!=MAP_FAILED && output!=MAP_FAILED);
    assert(!mprotect(input+page,(size_t)page,PROT_NONE));
    assert(!mprotect(output+page,(size_t)page,PROT_NONE));
    unsigned char *source=input+page-108,*target=output+page-108;
    memset(target-16,0xa5,124);
    for(unsigned at=0;at<108;at++)source[at]=(unsigned char)(at*37u+11u);
    ((uint32_t*)source)[0]=1; /* inactive PCR mode leaves other fields opaque */
    assert(!NEXUS_Timebase_SetSettings(0,source));
    NEXUS_Timebase_GetSettings(0,target);
    assert(!memcmp(source,target,108));
    for(unsigned at=0;at<16;at++)assert(target[-16+(int)at]==0xa5);
    unsigned char before[108];memcpy(before,target,108);
    NEXUS_Timebase_GetSettings(1,target);assert(!memcmp(before,target,108));
    NEXUS_Timebase_GetSettings(UINT32_MAX,target);assert(!memcmp(before,target,108));
    NEXUS_Timebase_GetSettings(0,NULL);
    assert(NEXUS_Timebase_SetSettings(1,source)==2);
    assert(NEXUS_Timebase_SetSettings(UINT32_MAX,source)==2);
    assert(NEXUS_Timebase_SetSettings(0,NULL)==2);
    ((uint32_t*)source)[0]=6;assert(NEXUS_Timebase_SetSettings(0,source)==2);
    NEXUS_Timebase_GetSettings(0,target);assert(!memcmp(before,target,108));
    ((uint32_t*)source)[0]=0;((uint32_t*)source)[10]=0x2000;
    assert(NEXUS_Timebase_SetSettings(0,source)==2);
    ((uint32_t*)source)[10]=0x1fff;assert(!NEXUS_Timebase_SetSettings(0,source));
    NEXUS_Timebase_GetSettings(0,target);assert(!memcmp(source,target,108));
    for(unsigned mode=1;mode<6;mode++) {
        ((uint32_t*)source)[0]=mode;assert(!NEXUS_Timebase_SetSettings(0,source));
    }
    assert(!munmap(input,(size_t)page*2) && !munmap(output,(size_t)page*2));
    puts("PASS exact108-byte read/write at guard pages, roundtrip, rejected inputs leave state unchanged");
}

static void test_wall_rate_freeze(void)
{
    reset();assert(!opente3_stc_clock_set(0,200,observe(10,0,0,0)));
    current=observe(10,0,0,0);assert(!NEXUS_StcChannel_SetRate(stc_handle,1000,999));
    assert(opente3_stc_clocks[0].numerator==250 && opente3_stc_clocks[0].encoded_denominator==249);
    assert(value_at(11,0,0,0)==45200);
    current=observe(11,0,0,0);assert(!NEXUS_StcChannel_SetRate(stc_handle,2,0));
    assert(value_at(11,0,0,0)==45200 && value_at(12,0,0,0)==135200);
    assert(!opente3_stc_clock_freeze(0,1,observe(12,0,0,0)));
    assert(value_at(100,0,0,0)==135200);
    current=observe(150,0,0,0);assert(!NEXUS_StcChannel_SetRate(stc_handle,1,0));
    assert(value_at(150,0,0,0)==135200);
    assert(!opente3_stc_clock_freeze(0,0,observe(200,0,0,0)));
    assert(value_at(200,0,0,0)==135200 && value_at(201,0,0,0)==180200);
    assert(!opente3_stc_clock_set(0,7,observe(201,0,0,0)));
    assert(value_at(202,0,0,0)==45007);
    current=observe(202,0,0,0);assert(!NEXUS_StcChannel_SetRate(stc_handle,0,0));
    assert(value_at(203,0,0,0)==45007);
    puts("PASS normal1000/999, rational wall rates, freeze/rate/SetStc continuity; SetRate does not unfreeze");
}

static void test_decoded_source_continuity(void)
{
    reset();assert(!opente3_stc_clock_set(0,1000,observe(0,100000,1,1)));
    assert(value_at(1,145000,1,1)==46000);
    current=observe(1,145000,1,1);assert(!NEXUS_StcChannel_SetRate(stc_handle,2,0));
    assert(value_at(2,235000,1,1)==136000); /* 90k delta, never double-scaled */
    assert(value_at(3,235000,0,1)==226000);
    assert(value_at(4,900000,1,2)==316000); /* new absolute PTS cannot jump clock */
    assert(value_at(5,945000,1,2)==361000);
    assert(!opente3_stc_clock_freeze(0,1,observe(5,945000,1,2)));
    assert(value_at(9,1200000,1,2)==361000);
    assert(!opente3_stc_clock_freeze(0,0,observe(10,1300000,1,2)));
    assert(value_at(11,1345000,1,2)==406000);
    assert(value_at(12,100,1,2)==496000); /* backwards discontinuity reanchors */
    reset();assert(!opente3_stc_clock_set(0,5,observe(0,UINT32_MAX-100u,1,3)));
    assert(value_at(.005,124,1,3)==230);
    reset();assert(value_at(100,70000,1,10)==70000);
    puts("PASS decoded PTS unscaled, wall/PTS/generation switches, freeze/resume, backwards PTS and wrap");
}

static void test_invalid_and_independent(void)
{
    reset();uint32_t value=0x12345678;
    assert(NEXUS_StcChannel_SetRate(stc_handle-1,1000,999)==2);
    assert(NEXUS_StcChannel_SetRate(stc_handle+2,1000,999)==2 && observation_calls==0);
    assert(opente3_stc_clock_get(2,current,&value)==2 && value==0x12345678);
    assert(opente3_stc_clock_get(0,current,NULL)==2);
    assert(opente3_stc_clock_set(2,1,current)==2);
    assert(opente3_stc_clock_freeze(2,1,current)==2);
    assert(!opente3_stc_clock_set(0,100,observe(10,0,0,0)));
    assert(!opente3_stc_clock_set(1,900,observe(10,0,0,0)));
    assert(!opente3_stc_clock_get(0,observe(9,0,0,0),&value) && value==100);
    assert(opente3_stc_clocks[0].monotonic_seconds==10);
    assert(opente3_stc_clock_get(0,observe(NAN,0,0,0),&value)==2);
    assert(opente3_stc_clock_get(0,observe(INFINITY,0,0,0),&value)==2);
    assert(!opente3_stc_clock_freeze(0,1,observe(10,0,0,0)));
    assert(!opente3_stc_clock_get(0,observe(9,0,0,0),&value) && value==100);
    assert(!opente3_stc_clock_get(1,observe(11,0,0,0),&value) && value==45900);
    assert(value_at(11,0,0,0)==100);
    reset();assert(!opente3_stc_clock_set(0,10,observe(10,0,0,0)));
    assert(!opente3_stc_clock_rate(0,2,0,observe(20,0,0,0)));
    assert(!opente3_stc_clock_rate(0,1,0,observe(15,0,0,0)));
    assert(opente3_stc_clocks[0].monotonic_seconds==20);
    assert(value_at(20,0,0,0)==450010 && value_at(21,0,0,0)==495010);
    assert(!opente3_stc_clock_freeze(0,1,observe(19,0,0,0)));
    assert(value_at(22,0,0,0)==495010);
    reset();assert(!opente3_stc_clock_set(0,UINT32_MAX-99u,observe(0,0,0,0)));
    assert(value_at(1,0,0,0)==44900);
    reset();assert(!opente3_stc_clock_set(0,0,observe(0,0,0,0)));
    for(unsigned at=1;at<=10000;at++)value=value_at((double)at/90000,0,0,0);
    assert(value>=4999 && value<=5000);
    puts("PASS invalid observations/handles, reordered read/rate/freeze snapshots, independent clocks and wrap");
}

static void test_original_forwarding(void)
{
    reset();unsigned char settings[108];
    const char *flags[]={"0","true","01","",NULL};
    for(unsigned i=0;i<sizeof flags/sizeof flags[0];i++) {
        if(flags[i])setenv("OPENTE3_NATIVE_TUNERS",flags[i],1);else unsetenv("OPENTE3_NATIVE_TUNERS");
        assert(NEXUS_StcChannel_SetRate(0xabcdef,99999,123456)==77);
        assert(forward_channel==0xabcdef && forward_num==99999 && forward_den==123456);
        assert(NEXUS_Timebase_SetSettings(999,settings)==78 && forward_index==999);
        memset(settings,0,108);NEXUS_Timebase_GetSettings(999,settings);
        assert(forward_index==999);for(unsigned at=0;at<108;at++)assert(settings[at]==0x5a);
    }
    assert(observation_calls==0 && forward_calls==15);
    missing_original=1;assert(NEXUS_Timebase_SetSettings(0,settings)==8);
    assert(NEXUS_StcChannel_SetRate(stc_handle,1000,999)==8);
    nim_present=1;assert(!NEXUS_StcChannel_SetRate(stc_handle,1000,999));
    assert(observation_calls==1 && forward_calls==15);
    puts("PASS original forwarding preserves arguments when native off; Tmk daemon /dev/nim0 gate supported");
}
int main(void)
{
    test_timebase_bounds();test_wall_rate_freeze();test_decoded_source_continuity();
    test_invalid_and_independent();test_original_forwarding();return 0;
}
