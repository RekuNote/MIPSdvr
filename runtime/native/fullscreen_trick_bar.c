/* Reveal the original replay bar for fullscreen transport controls only. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <dlfcn.h>
#include <sys/mman.h>
#include <unistd.h>
#include "fullscreen_trick_bar.h"

__attribute__((constructor)) static void install_fullscreen_trick_bar(void)
{
    const char *mode=getenv("OPENTE3_LINUX_USER");
    if(!mode || strcmp(mode,"1"))return;
    struct {const char *name;uintptr_t address;void **method;} required[]={
        {"_ZN21TvVideoPlaybackScreen16DispatchKeyEventEP10SiKeyEvent",0x1530668,(void **)&fullscreen_trick_bar_ops.dispatch},
        {"_ZNK10SiKeyEvent10GetKeyCodeEv",0x249aeb0,(void **)&fullscreen_trick_bar_ops.key_code},
        {"_ZN10SiHostUtil16GetCurrentScreenEv",0x2496ba8,(void **)&fullscreen_trick_bar_ops.current_screen},
        {"_ZN12SiKeyManager3GetEv",0x249b404,(void **)&fullscreen_trick_bar_ops.key_manager},
        {"_ZN12SiKeyManager12SetFocusRootEP11SiComponent",0x249d0dc,NULL},
        {"_ZN6SiHost11EnterScreenEv",0x235b30c,NULL},
        {"_ZN6SiHost10ExitScreenEv",0x235b25c,NULL},
        {"_ZN18TvReplayBaseWidget12ForceDisplayEv",0x1590cf0,(void **)&fullscreen_trick_bar_ops.force_display},
        {"_ZN12TvBaseWidget9SetActiveEb",0x157bd98,NULL},
        {"_ZN18TvReplayBaseWidget19ResetFadeoutTimeoutE11TvRemoteKeyii",0x158d314,NULL}
    };
    for(unsigned i=0;i<sizeof required/sizeof *required;i++)
        if((uintptr_t)dlsym(RTLD_DEFAULT,required[i].name)!=required[i].address)return;
    /* Three multi-GOT call references and four original vtable entries.
     * Subclass WatchLive, WatchRecording and WatchVod dispatchers all reach
     * this base call. No input aliases, executable instructions or UI change. */
    const uintptr_t slots[]={0x2d6a954,0x2d844c4,0x2da5d04,0x2da6074,
                            0x2e22b68,0x2f06c60,0x2f26854};
    for(unsigned i=0;i<sizeof slots/sizeof *slots;i++)
        if(*(const uintptr_t *)slots[i]!=0x1530668)return;
    void *library=dlopen("/lib/libtmk.so",RTLD_LAZY|RTLD_LOCAL);
    if(!library)return;
    fullscreen_trick_bar_ops.release=dlsym(library,"_ZN7TmkCore7DownRefEv");
    if(!fullscreen_trick_bar_ops.release)return;
    const uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!page || (page&(page-1)))return;
    for(unsigned i=0;i<sizeof slots/sizeof *slots;i++)
        if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    for(unsigned i=0;i<sizeof required/sizeof *required;i++)
        if(required[i].method)*required[i].method=(void *)required[i].address;
    for(unsigned i=0;i<sizeof slots/sizeof *slots;i++)
        *(uintptr_t *)slots[i]=(uintptr_t)fullscreen_trick_bar_dispatch;
    fprintf(stderr,"OPENTE3_FULLSCREEN_TRICK_BAR installed=1 slots=7\n");
}
