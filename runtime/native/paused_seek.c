/* Start the original trick-play path when a paused adapted source receives
 * FF/REW. The stock policy instead emits one frame-step and returns speed0.
 * Its original caller retains all speed-change requests, OSD and navigation. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef OPENTE3_PAUSED_SEEK_TEST
#include <dlfcn.h>
#include <sys/mman.h>
#include <unistd.h>
#endif
#ifndef PAUSED_SEEK_POINTER
#define PAUSED_SEEK_POINTER(word) ((void *)(uintptr_t)(word))
#endif
static int (*original_play_direction)(void *,unsigned char);
static unsigned char (*original_trick_supported)(void *,int);
#ifndef OPENTE3_PAUSED_SEEK_TEST
static int paused_seek_active(void)
{
    if(!access("/run/opente3-vod-active",R_OK))return 1;
    const char *tuners=getenv("OPENTE3_NATIVE_TUNERS");
    return tuners && !strcmp(tuners,"1") &&
        !access("/run/opente3-native-live-experiment",F_OK) &&
        !access("/run/opente3-jellyfin-live-tv-authorized",F_OK);
}
#endif
static int paused_play_direction(void *policy,unsigned char forward)
{
    if(policy && forward<=1 && paused_seek_active()){
        uint32_t address;memcpy(&address,(const char *)policy+20,4);
        const void *state=PAUSED_SEEK_POINTER(address);
        int32_t speed=1;
        if(state)memcpy(&speed,(const char *)state+12,4);
        if(state && speed==0 && original_trick_supported(policy,forward?6:11)){
            /* HandleRemoteEvent155c328 takes this return through its original
             * RequestPlaySpeedChange155b7dc; these are its existing 3X speeds. */
            fprintf(stderr,"OPENTE3_PAUSED_SEEK direction=%s speed=%d\n",forward?"forward":"reverse",forward?300:-300);
            return forward?300:-300;
        }
    }
    return original_play_direction(policy,forward);
}
#ifndef OPENTE3_PAUSED_SEEK_TEST
__attribute__((constructor)) static void install_paused_seek(void)
{
    const char *mode=getenv("OPENTE3_LINUX_USER");
    if(!mode || strcmp(mode,"1") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN17TvTrickPlayPolicy22HandlePlayDirectionKeyEb")!=0x155be58 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN17TvTrickPlayPolicy29IsTrickplayOperationSupportedE23TvNpkTrickplayTrickMode")!=0x155b83c ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN17TvTrickPlayPolicy17HandleRemoteEventEP16TvRemoteEventTmk")!=0x155c328 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN17TvTrickPlayPolicy22RequestPlaySpeedChangeEi")!=0x155b7dc)return;
    uintptr_t slots[]={0x2e47480,0x2f03f34};
    for(unsigned i=0;i<2;i++)if(*(uintptr_t *)slots[i]!=0x155be58)return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!page || (page&(page-1)))return;
    for(unsigned i=0;i<2;i++)if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    original_play_direction=(void *)0x155be58;original_trick_supported=(void *)0x155b83c;
    for(unsigned i=0;i<2;i++)*(uintptr_t *)slots[i]=(uintptr_t)paused_play_direction;
    fprintf(stderr,"OPENTE3_PAUSED_SEEK installed=1 slots=2\n");
}
#endif
