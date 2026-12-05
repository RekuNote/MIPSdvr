/* Channel logos from Jellyfin.
 *
 * tivoapp 20.7.4d: TvVideoUtils::GetChannelLogoImage (0x16469bc) builds the
 * image URL with TmkString::Format("/logo/%ld/%d", logoIndex, size), which
 * TvShmemd serves from TiVo's downloaded logo store (MFS /LogoGroup). That
 * store is empty without TiVo's service.
 *
 * tools/channel_logos.py saves each Jellyfin channel's logo as
 * /.opente3/logos/<logoIndex>.png and sets CsChannel.logoIndex. Here only the
 * GOT entry that GetChannelLogoImage's code region uses for TmkString::Format
 * (0x2f04f9c) is redirected; calls with that exact format string get a file
 * URL instead, every other call is forwarded unchanged.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#define GET_CHANNEL_LOGO_IMAGE 0x16469bcu
#define FORMAT_SLOT 0x2f04f9cu
#define LOGO_FORMAT 0x2a3e8e8u   /* "/logo/%ld/%d" in .rodata (guide) */
#define LOGO_FORMAT_LL 0x2a03514u /* "/logo/%ld/%ld" (banner, info) */
#define LOGO_FORMAT_LU 0x29f5eacu /* "/logo/%lu/%lu" */
#define GOT_START 0x2e21000u
#define GOT_SIZE 0x110f94u

/* o32 varargs are plain words in a3 and on the stack: forwarding 24 words
 * keeps every value of any Format call (extra words are only read). */
typedef void *(*format_fn)(void *, void *, const char *, long, long, long, long, long, long, long, long, long, long, long, long, long, long, long, long, long, long, long, long, long, long, long, long);
static format_fn original_format;

static void *format_hook(void *out, void *pool, const char *format, long v0, long v1, long v2, long v3, long v4, long v5, long v6, long v7, long v8, long v9, long v10, long v11, long v12, long v13, long v14, long v15, long v16, long v17, long v18, long v19, long v20, long v21, long v22, long v23)
{
    uintptr_t which = (uintptr_t)format;
    if((which == LOGO_FORMAT || which == LOGO_FORMAT_LL || which == LOGO_FORMAT_LU) && v0 > 0){
        char path[64];
        snprintf(path, sizeof path, "/.opente3/logos/%ld.png", v0);
        if(access(path, R_OK) == 0)
            return original_format(out, pool, "file://%s", (long)path, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0);
    }
    return original_format(out, pool, format, v0, v1, v2, v3, v4, v5, v6, v7, v8, v9, v10, v11, v12, v13, v14, v15, v16, v17, v18, v19, v20, v21, v22, v23);
}

__attribute__((constructor)) static void install_channel_logos(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    void *logo = dlsym(RTLD_DEFAULT, "_ZN12TvVideoUtils19GetChannelLogoImageEP10TmkMempoolPK25TvNpkChannelDefinitionTmk8TvDbSize");
    void *format = dlsym(RTLD_DEFAULT, "_ZN9TmkString6FormatEP10TmkMempoolPKcz");
    if((uintptr_t)logo != GET_CHANNEL_LOGO_IMAGE || !format)return;  /* only this tivoapp */
    /* The slot may resolve to another library's copy of the same symbol. */
    Dl_info info;
    void *target = (void *)*(uintptr_t *)FORMAT_SLOT;
    if(!dladdr(target, &info) || !info.dli_sname ||
       strcmp(info.dli_sname, "_ZN9TmkString6FormatEP10TmkMempoolPKcz")){
        fprintf(stderr, "OPENTE3_CHANNEL_LOGO_SKIPPED slot=%p\n", target);
        return;
    }
    format = target;
    if(((const char *)LOGO_FORMAT)[0] != '/' || ((const char *)LOGO_FORMAT)[1] != 'l')return;
    if(((const char *)LOGO_FORMAT_LL)[6] != '%' || ((const char *)LOGO_FORMAT_LU)[6] != '%')return;
    long size = sysconf(_SC_PAGESIZE);
    uintptr_t first = GOT_START & ~((uintptr_t)size - 1);
    if(mprotect((void *)first, (GOT_START + GOT_SIZE) - first, PROT_READ | PROT_WRITE))return;
    original_format = (format_fn)format;
    /* Every GOT entry (all multi-GOT regions) that dispatches to Format. */
    unsigned slots = 0;
    for(uintptr_t *slot = (uintptr_t *)GOT_START; slot < (uintptr_t *)(GOT_START + GOT_SIZE); slot++)
        if(*slot == (uintptr_t)format){*slot = (uintptr_t)format_hook;slots++;}
    fprintf(stderr, "OPENTE3_CHANNEL_LOGO_HOOK\n");
}
