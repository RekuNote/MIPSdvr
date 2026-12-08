/* PC shares in the original My Shows > Devices: Stream and Transfer.
 *
 * tivoapp 20.7.4d: the classic remote program screen
 * (TvNowPlayingRemoteProgram::SetUpMenu 0x11cdd60) shows "Transfer" only when
 * TvNowPlayingGroupData::FAllowInHomeViewing (0x11a8a68) is true, i.e.
 * recording storage AND TvAppActClient::GetAppActive(1); "Stream" needs
 * FAllowInHomeStreaming (0x11a8a34) = GetAppActive(0x13) and
 * TvAtlasRecordingData::IsStreamingPermitted (0x16cfa7c). The activations were
 * granted by TiVo's service ("DoAppActTask: fHasAppActTableM == false"), and
 * the original never streamed from PCs.
 *
 * The original transfer path schedules an MFS network recording; under
 * translation SchedulerActivity crashes once that is allowed (activations 4/6,
 * TvSchedulerSingleNetworkRequestHandler::DoSpigotCheck 0x1dde3d8), so those
 * stay off. Instead the two menu commands
 * (TransferCommand::ProcessActionEvent 0x11cd070 / thunk 0x11cd050,
 * StreamCommand::ProcessActionEvent 0x11cc60c / thunk 0x11cc5ec) ask the
 * appliance companion to play the selected PC video in the original player
 * or download it into My Shows (the item is the one this screen just loaded
 * from the companion's TiVoConnect server). If the companion declines, the
 * original command runs.
 *
 * Only GOT entries and data slots in the two command vtables change, each
 * checked against the original address. No code bytes are modified.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <netinet/in.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#define GOT_START 0x2e21000u
#define GOT_SIZE 0x110f94u
#define GET_APP_ACTIVE 0x2720498u
#define IS_STREAMING_PERMITTED 0x16cfa7cu
#define TRANSFER_ACTION 0x11cd070u
#define TRANSFER_THUNK 0x11cd050u
#define STREAM_ACTION 0x11cc60cu
#define STREAM_THUNK 0x11cc5ecu
#define SET_UP_MENU 0x11cdd60u

static int (*original_get_app_active)(int);
static int (*original_transfer)(void *, void *);
static int (*original_transfer_thunk)(void *, void *);
static int (*original_stream)(void *, void *);
static int (*original_stream_thunk)(void *, void *);

/* The list marks a PC's programs as transfer-only (screen byte 643, not 644).
 * The companion plays every video it can transfer, so offer both buttons. */
static int (*original_set_up_menu)(void *, void *);
static int set_up_menu(void *self, void *component)
{
    unsigned char *screen = self;
    if(screen[643])screen[644] = 1;
    return original_set_up_menu(self, component);
}

static int get_app_active(int definition)
{
    if(definition == 1 || definition == 0x13)return 1;
    return original_get_app_active(definition);
}

static int is_streaming_permitted(void *self, void *recording)
{
    (void)self;(void)recording;
    return 1;
}

/* POST to the appliance companion (host 10.0.2.2:11440); 1 only for HTTP 200. */
static int companion(const char *action)
{
    int fd = socket(AF_INET, SOCK_STREAM, 0);if(fd < 0)return 0;
    struct timeval timeout = {8, 0};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
    struct sockaddr_in host;memset(&host, 0, sizeof host);
    host.sin_family = AF_INET;host.sin_port = htons(11440);host.sin_addr.s_addr = htonl(0x0a000202);
    int ok = 0;
    if(!connect(fd, (struct sockaddr *)&host, sizeof host)) {
        char request[200];
        int length = snprintf(request, sizeof request,
            "POST /native/pc-libraries/tivoconnect/%s HTTP/1.0\r\nHost: 10.0.2.2\r\nContent-Length: 0\r\n\r\n", action);
        if(length > 0 && length < (int)sizeof request && send(fd, request, length, 0) == length) {
            char reply[64];ssize_t count = recv(fd, reply, sizeof reply - 1, 0);
            if(count > 12){reply[count] = 0;ok = !strncmp(reply + 9, "200", 3);}
        }
    }
    close(fd);
    fprintf(stderr, "OPENTE3_DEVICES_PC_ACTION %s accepted=%d\n", action, ok);
    return ok;
}

static int transfer_action(void *self, void *event){return companion("download") ? 1 : original_transfer(self, event);}
static int transfer_thunk(void *self, void *event){return companion("download") ? 1 : original_transfer_thunk(self, event);}
static int stream_action(void *self, void *event){return companion("stream") ? 1 : original_stream(self, event);}
static int stream_thunk(void *self, void *event){return companion("stream") ? 1 : original_stream_thunk(self, event);}

static unsigned patch_vtable(const char *name, uintptr_t method, void *replacement, uintptr_t thunk, void *thunk_replacement)
{
    uintptr_t *table = dlsym(RTLD_DEFAULT, name);
    if(!table)return 0;
    long page = sysconf(_SC_PAGESIZE);unsigned changed = 0;
    for(unsigned i = 0; i < 13; i++) {
        void *value = NULL;
        if(table[i] == method)value = replacement;
        else if(table[i] == thunk)value = thunk_replacement;
        if(!value)continue;
        if(mprotect((void *)((uintptr_t)(table + i) & ~((uintptr_t)page - 1)), page, PROT_READ | PROT_WRITE))continue;
        table[i] = (uintptr_t)value;changed++;
    }
    return changed;
}

__attribute__((constructor)) static void install_appact_mrv(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    void *original = dlsym(RTLD_DEFAULT, "_ZN14TvAppActClient12GetAppActiveE16AppActDefinition");
    void *streaming = dlsym(RTLD_DEFAULT, "_ZN20TvAtlasRecordingData20IsStreamingPermittedEPK16TvDbRecordingTmk");
    if((uintptr_t)original != GET_APP_ACTIVE || (uintptr_t)streaming != IS_STREAMING_PERMITTED)return;  /* only this tivoapp */
    original_get_app_active = (int (*)(int))original;
    original_transfer = (int (*)(void *, void *))TRANSFER_ACTION;
    original_transfer_thunk = (int (*)(void *, void *))TRANSFER_THUNK;
    original_stream = (int (*)(void *, void *))STREAM_ACTION;
    if((uintptr_t)dlsym(RTLD_DEFAULT, "_ZN25TvNowPlayingRemoteProgram9SetUpMenuEP11SiComponent") == SET_UP_MENU)
        original_set_up_menu = (int (*)(void *, void *))SET_UP_MENU;
    original_stream_thunk = (int (*)(void *, void *))STREAM_THUNK;
    long size = sysconf(_SC_PAGESIZE);
    uintptr_t first = GOT_START & ~((uintptr_t)size - 1);
    if(mprotect((void *)first, (GOT_START + GOT_SIZE) - first, PROT_READ | PROT_WRITE))return;
    unsigned slots = 0;
    for(uintptr_t *slot = (uintptr_t *)GOT_START; slot < (uintptr_t *)(GOT_START + GOT_SIZE); slot++) {
        if(*slot == GET_APP_ACTIVE){*slot = (uintptr_t)get_app_active;slots++;}
        else if(*slot == IS_STREAMING_PERMITTED){*slot = (uintptr_t)is_streaming_permitted;slots++;}
        else if(original_set_up_menu && *slot == SET_UP_MENU){*slot = (uintptr_t)set_up_menu;slots++;}
    }
    /* The screen calls SetUpMenu through its vtable (entry 65 of 99). */
    uintptr_t *screen = dlsym(RTLD_DEFAULT, "_ZTV25TvNowPlayingRemoteProgram");
    if(original_set_up_menu && screen && screen[65] == SET_UP_MENU &&
       !mprotect((void *)((uintptr_t)(screen + 65) & ~((uintptr_t)size - 1)), size, PROT_READ | PROT_WRITE)) {
        screen[65] = (uintptr_t)set_up_menu;slots++;
    }
    unsigned commands = patch_vtable("_ZTVN25TvNowPlayingRemoteProgram15TransferCommandE", TRANSFER_ACTION, transfer_action,
                                     TRANSFER_THUNK, transfer_thunk)
                      + patch_vtable("_ZTVN25TvNowPlayingRemoteProgram13StreamCommandE", STREAM_ACTION, stream_action,
                                     STREAM_THUNK, stream_thunk);
    fprintf(stderr, "OPENTE3_APPACT_MRV_HOOK slots=%u commands=%u\n", slots, commands);
}
