/* Live TV, mini guide and On Demand banner title: leave boat-anchor mode when
 * the MIPSdvr local service policy is installed.
 *
 * IDA 9.1, tivoapp: TvBannerBaseWidget's constructor (0x1565cc8) reads the
 * TIVOPVR spigot control 1502 FChannelBannerNormal once. Without a control
 * set, TvSpigotClient::GetBool (0x2723a4c) returns false and the widget sets
 * byte +612, the boat-anchor message mode; nothing reads the control again.
 * TvBannerControlHd::PaintComponent (0x15785a0) then replaces the programme
 * title with "TiVo Service Unavailable". On the laptop (2026-11-26) SiHost's
 * TIVOPVR client had no control set at paint time (1502, 513 and 522 all read
 * false), although the local policy grants them.
 *
 * Only the PaintComponent vtable slots are redirected. Before the original
 * paint runs, boat-anchor mode is cleared with the firmware's own
 * SetBoatAnchorMessageMode(false) when the firmware's TIVOPVR client reports
 * FChannelBannerNormal, or when the local service policy that grants it is
 * installed (/etc/opente3-local-guide-policy.bin). No code bytes are changed.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>

#define BOAT_ANCHOR_MODE_OFFSET 612
#define CHANNEL_BANNER_NORMAL 1502

typedef int (*paint_fn)(void *, void *);
static paint_fn original_hd_paint, original_sd_paint;
static void (*get_pvr_policy)(void **);
static int (*spigot_get_bool)(void *, unsigned long);
static void (*core_down_ref)(void *);
static void (*set_boat_anchor_mode)(void *, int);

static int local_service_policy(void)
{
    static int known = -1;
    if(known < 0)known = access("/etc/opente3-local-guide-policy.bin", R_OK) == 0;
    return known;
}

static void leave_boat_anchor_mode(void *banner)
{
    if(!*((uint8_t *)banner + BOAT_ANCHOR_MODE_OFFSET))return;
    int normal = local_service_policy();
    if(!normal) {
        void *client = NULL;
        get_pvr_policy(&client);
        if(!client)return;
        normal = spigot_get_bool(client, CHANNEL_BANNER_NORMAL);
        core_down_ref(client);
    }
    if(normal) {
        static int traced;
        set_boat_anchor_mode(banner, 0);
        if(!traced++)fprintf(stderr, "OPENTE3_BANNER_SERVICE boat_anchor=0 pid=%d\n", (int)getpid());
    }
}

static int hd_paint(void *banner, void *graphics)
{
    leave_boat_anchor_mode(banner);
    return original_hd_paint(banner, graphics);
}

static int sd_paint(void *banner, void *graphics)
{
    leave_boat_anchor_mode(banner);
    return original_sd_paint(banner, graphics);
}

static int redirect(const char *table_name, const char *method_name, uintptr_t expected,
                    void *replacement, paint_fn *original)
{
    uintptr_t *table = dlsym(RTLD_DEFAULT, table_name);
    void *method = dlsym(RTLD_DEFAULT, method_name);
    if(!table || (uintptr_t)method != expected)return 0;
    long page_size = sysconf(_SC_PAGESIZE);
    int count = 0;
    for(unsigned i = 2; i < 160; i++) {
        if(table[i] != (uintptr_t)method)continue;
        uintptr_t page = (uintptr_t)(table + i) & ~((uintptr_t)page_size - 1);
        if(mprotect((void *)page, page_size, PROT_READ | PROT_WRITE))return count;
        *original = (paint_fn)method;
        table[i] = (uintptr_t)replacement;
        count++;
    }
    return count;
}

__attribute__((constructor)) static void install_banner_service(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    get_pvr_policy = dlsym(RTLD_DEFAULT, "_ZN12TvAtlasUtils16GetTivoPvrPolicyEv");
    spigot_get_bool = dlsym(RTLD_DEFAULT, "_ZNK14TvSpigotClient7GetBoolEm");
    core_down_ref = dlsym(RTLD_DEFAULT, "_ZN7TmkCore7DownRefEv");
    set_boat_anchor_mode = dlsym(RTLD_DEFAULT, "_ZN18TvBannerBaseWidget24SetBoatAnchorMessageModeEb");
    if((uintptr_t)get_pvr_policy != 0x1a114a8 || (uintptr_t)spigot_get_bool != 0x2723a4c ||
       !core_down_ref || (uintptr_t)set_boat_anchor_mode != 0x155cae8)
        return;
    int hd = redirect("_ZTV17TvBannerControlHd", "_ZN17TvBannerControlHd14PaintComponentEP10SiGraphics",
                      0x15785a0, (void *)hd_paint, &original_hd_paint);
    int sd = redirect("_ZTV15TvBannerControl", "_ZN15TvBannerControl14PaintComponentEP10SiGraphics",
                      0x15685d4, (void *)sd_paint, &original_sd_paint);
    if(hd || sd)fprintf(stderr, "OPENTE3_BANNER_SERVICE_HOOK hd=%d sd=%d\n", hd, sd);
}
