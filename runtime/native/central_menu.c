/* TiVo Central: the classic TiVo Central menu
 * (My Shows; Find TV, Movies, & Videos; Manage Recordings & Downloads; Music &
 * Photos; Showcases & Apps; Settings & Messages).
 *
 * tcdui (b-tcdclient-20-7-4-mr): CentralScreenModel's main-menu builder
 * (0x1dca668) chooses between two original layouts with the runtime value
 * APPS_REORG_ENABLED (RuntimeValueEnum static 0x4cf248c). When it is true it
 * builds the 2016 "Apps" reorganisation: Find becomes "Apps", Manage becomes
 * "Search, OnePass, & Manage", and Music & Photos and Showcases are dropped.
 * When false it builds the classic layout from ResCentral.TIVO_LEFT_MENU,
 * TIVO_FIND_MENU and TIVO_MANAGE_MENU (tvlib/locale/.../ResCentral.val).
 * BaseRuntimeValuesImpl::isAppsReorgEnabled (0x32a245c) reads the compiled-in
 * CCB switch; there is no runtime override in release builds.
 *
 * Only the pointers that dispatch to isAppsReorgEnabled change (two vtable
 * slots and two GOT entries, each checked against the original address), so
 * the original classic menu code, strings and screens are used. No code bytes
 * are changed.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>

#define IS_APPS_REORG_ENABLED 0x32a245cu

static const uintptr_t reorg_slots[] = {0x4a779f4u, 0x4a77c04u, 0x4a937f8u, 0x4abb264u};

static int apps_reorg_disabled(void *values)
{
    (void)values;
    return 0;
}

static int writable(uintptr_t address)
{
    long size = sysconf(_SC_PAGESIZE);
    uintptr_t page = address & ~((uintptr_t)size - 1);
    return mprotect((void *)page, (size_t)size, PROT_READ | PROT_WRITE) == 0;
}

__attribute__((constructor)) static void install_central_menu(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    if(getenv("OPENTE3_APPS_REORG"))return;  /* keep the 2016 layout */
    void *method = dlsym(RTLD_DEFAULT,
        "_ZN3com4tivo6applib9templates25BaseRuntimeValuesImpl_obj18isAppsReorgEnabledEv");
    if((uintptr_t)method != IS_APPS_REORG_ENABLED)return;  /* only this tcdui */
    unsigned i, patched = 0;
    for(i = 0; i < sizeof reorg_slots / sizeof *reorg_slots; i++)
        if(*(uintptr_t *)reorg_slots[i] != IS_APPS_REORG_ENABLED)return;
    for(i = 0; i < sizeof reorg_slots / sizeof *reorg_slots; i++){
        if(!writable(reorg_slots[i]))continue;
        *(uintptr_t *)reorg_slots[i] = (uintptr_t)apps_reorg_disabled;
        patched++;
    }
    fprintf(stderr, "OPENTE3_CENTRAL_CLASSIC_MENU slots=%u\n", patched);
}
