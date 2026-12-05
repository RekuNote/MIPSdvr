/*
 * Supply the firmware's enUS startup preference before the launcher and
 * database services exist. Preserve any locale already in the Billboard.
 */
#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

extern void tmk_down_ref(void *item) __asm__("_ZN7TmkCore7DownRefEv");

int64_t billboard_get_int(const uint32_t *id, int required)
    __asm__("_ZN17TvBillboardReader6GetIntE17TvBillboardItemIdNS_20ItemRequiredOptionalE");

int64_t billboard_get_int(const uint32_t *id, int required)
{
    typedef int64_t (*GetInt)(const uint32_t *, int);
    typedef void (*GetReadItem)(void **, const uint32_t *, int);
    void *library = dlopen("/lib/libbillboard.so", RTLD_LAZY);
    if (!library)
        abort();
    const GetInt get_int = (GetInt)dlsym(
        library, "_ZN17TvBillboardReader6GetIntE17TvBillboardItemIdNS_20ItemRequiredOptionalE");
    if (!get_int || get_int == billboard_get_int)
        abort();

    const char *locale = getenv("TV_LOCALE");
    const uint32_t *country = dlsym(RTLD_DEFAULT, "bbidSettingsUserCountry");
    const uint32_t *language = dlsym(RTLD_DEFAULT, "bbidSettingsUserLanguage");
    if (locale && strcmp(locale, "enUS") == 0 &&
        ((country && *id == *country) || (language && *id == *language))) {
        const GetReadItem get_item = (GetReadItem)dlsym(
            library, "_ZN17TvBillboardReader11GetReadItemE17TvBillboardItemIdNS_20ItemRequiredOptionalE");
        if (!get_item)
            abort();
        void *item = 0;
        get_item(&item, id, 1);
        if (!item) {
            dlclose(library);
            // The original locale-cache updater lists US and enUS first.
            return 1;
        }
        tmk_down_ref(item);
    }
    const int64_t result = get_int(id, required);
    dlclose(library);
    return result;
}

