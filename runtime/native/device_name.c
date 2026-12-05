/* DVR Name: the name chosen in MIPSdvr setup.
 *
 * tivoapp 20.7.4d: SomaStringUtils::FriendlyNameForLocalDVR (0x2383f38)
 * returns the friendlyName of the billboard's TvPassKeyLocalHostnameInfo,
 * which only TiVo's service sets (DeviceNameManager), else "TiVo DVR".
 * SomaStringUtils::FriendlyNameWasDefinedByServer (0x2383e2c) is false
 * without that service, so Settings > Account & System Info > System
 * Information shows "<Name this DVR on www.tivo.com>".
 *
 * The session writes the setup name to /etc/opentivo-device-name
 * (tools/linux_translation.py). Only the GOT entries that dispatch to these
 * two functions change, each checked against the original address; the
 * returned TmkString is built with the firmware's own TmkString(const char*).
 * System Information's own DVR Name row reads the billboard record directly;
 * tools/system_info_name.py gives that screen the name through its resource.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#define FRIENDLY_NAME_FOR_LOCAL_DVR 0x2383f38u
#define FRIENDLY_NAME_WAS_DEFINED_BY_SERVER 0x2383e2cu
static const uintptr_t name_slots[] = {0x2e2444cu, 0x2ecaf94u, 0x2f1a770u, 0x2f2a5ecu};
static const uintptr_t defined_slots[] = {0x2e2ae2cu};

typedef void *(*name_fn)(void *);
typedef void (*string_ctor)(void *, const char *);
static name_fn original_name;
static string_ctor make_string;
static char device_name[64];

static void *friendly_name_for_local_dvr(void *result)
{
    if(!device_name[0])return original_name(result);
    make_string(result, device_name);
    return result;
}

static int friendly_name_was_defined(void)
{
    return 1;
}

static int load_name(void)
{
    int fd = open("/etc/opentivo-device-name", O_RDONLY);
    if(fd < 0)return 0;
    ssize_t n = read(fd, device_name, sizeof device_name - 1);
    close(fd);
    if(n <= 0){device_name[0] = 0;return 0;}
    device_name[n] = 0;
    char *end = device_name + strlen(device_name);
    while(end > device_name && (end[-1] == '\n' || end[-1] == '\r' || end[-1] == ' '))*--end = 0;
    return device_name[0] != 0;
}

static int writable(uintptr_t address)
{
    long size = sysconf(_SC_PAGESIZE);
    uintptr_t page = address & ~((uintptr_t)size - 1);
    return mprotect((void *)page, (size_t)size, PROT_READ | PROT_WRITE) == 0;
}

static unsigned redirect(const uintptr_t *slots, unsigned count, uintptr_t original, void *hook)
{
    unsigned i, done = 0;
    for(i = 0; i < count; i++)
        if(*(uintptr_t *)slots[i] != original)return 0;
    for(i = 0; i < count; i++)
        if(writable(slots[i])){*(uintptr_t *)slots[i] = (uintptr_t)hook;done++;}
    return done;
}

__attribute__((constructor)) static void install_device_name(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    void *name = dlsym(RTLD_DEFAULT, "_ZN15SomaStringUtils23FriendlyNameForLocalDVREv");
    void *defined = dlsym(RTLD_DEFAULT, "_ZN15SomaStringUtils30FriendlyNameWasDefinedByServerEv");
    make_string = (string_ctor)dlsym(RTLD_DEFAULT, "_ZN9TmkStringC1EPKc");
    if((uintptr_t)name != FRIENDLY_NAME_FOR_LOCAL_DVR ||
       (uintptr_t)defined != FRIENDLY_NAME_WAS_DEFINED_BY_SERVER || !make_string)
        return;  /* only this tivoapp */
    if(!load_name())return;
    original_name = (name_fn)name;
    unsigned a = redirect(name_slots, sizeof name_slots / sizeof *name_slots,
                          FRIENDLY_NAME_FOR_LOCAL_DVR, (void *)friendly_name_for_local_dvr);
    unsigned b = redirect(defined_slots, sizeof defined_slots / sizeof *defined_slots,
                          FRIENDLY_NAME_WAS_DEFINED_BY_SERVER, (void *)friendly_name_was_defined);
    fprintf(stderr, "OPENTE3_DEVICE_NAME_HOOK name=%u defined=%u\n", a, b);
}
