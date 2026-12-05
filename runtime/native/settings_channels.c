/* Settings > Channels on a board without RF inputs.
 *
 * IDA 9.1, tivoapp: TvSettingsSettingsMenu::UpdateButtons (0x00e8579c) shows
 * the first Settings button (document+264, "Channels") only when
 * TvHwCap::GetNumInputs() > 0. MIPSdvr's channels come from Jellyfin, not
 * an RF input, so the original Channel List, where a viewer hides channels
 * they don't want (NPK RECEIVED), was unreachable.
 *
 * Only the Enter vtable slot (_ZTV22TvSettingsSettingsMenu, slot 31) is
 * redirected: the original Enter runs (and with it UpdateButtons), then the
 * button's own SetVisible(true) (its vtable +28, the call UpdateButtons
 * makes) shows Channels when the local Jellyfin lineup is installed. No
 * code bytes change; hardware capabilities are not faked.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>

#define MENU_DOCUMENT_OFFSET 564   /* this+141 words */
#define CHANNELS_BUTTON_OFFSET 264 /* document field */
#define ENTER_SLOT 31

typedef void (*Enter)(void*);
typedef void (*SetVisible)(void*,int);
static Enter original_enter;

static void settings_enter(void *menu)
{
    original_enter(menu);
    if(access("/etc/opente3-jellyfin-channel-map.tsv",R_OK))return;
    uint8_t *document=menu?*(uint8_t**)((uint8_t*)menu+MENU_DOCUMENT_OFFSET):NULL;
    void *button=document?*(void**)(document+CHANNELS_BUTTON_OFFSET):NULL;
    if(!button)return;
    uintptr_t *methods=*(uintptr_t**)button;
    ((SetVisible)methods[7])(button,1);
    static int traced;
    if(!traced++)fprintf(stderr,"OPENTE3_SETTINGS_CHANNELS_VISIBLE\n");
}

__attribute__((constructor)) static void install_settings_channels(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    uintptr_t *table=dlsym(RTLD_DEFAULT,"_ZTV22TvSettingsSettingsMenu");
    void *enter=dlsym(RTLD_DEFAULT,"_ZN22TvSettingsSettingsMenu5EnterEv");
    if(!table || !enter)return;  /* the slot check below pins this firmware */
    uintptr_t *slot=table+2+ENTER_SLOT;
    if(*slot!=(uintptr_t)enter)return;
    long size=sysconf(_SC_PAGESIZE);
    uintptr_t page=(uintptr_t)slot&~((uintptr_t)size-1);
    if(mprotect((void*)page,size,PROT_READ|PROT_WRITE))return;
    original_enter=(Enter)enter;*slot=(uintptr_t)settings_enter;
    fprintf(stderr,"OPENTE3_SETTINGS_CHANNELS_HOOK\n");
}
