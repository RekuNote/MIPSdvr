/* Fill Wine's measured black rim using the original square video aperture.
 * The unchanged presentation adapter fits decoded video to this actual OSD
 * aperture. Only the368x207 HD miniplayer matches; no fullscreen/Blue change.
 */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

struct MiniAlpha {unsigned char null,padding[7];double value;};
struct MiniGraphics {
    void (*clear)(void *,void *);
    void (*begin)(void *,void *,int,const struct MiniAlpha *);
    void (*rectangle)(void *,void *,double,double,double,double);
    void (*end)(void *,void *);
};
static int mini_wine_rectangle(const char *theme,double width,double height)
{return theme && !strcmp(theme,"wine_red") && width==368.0 && height==207.0;}

static void mini_draw_aperture(const struct MiniGraphics *api,void *graphics)
{
    unsigned char out[8]={0};const struct MiniAlpha transparent={0,{0},0.0};
    api->clear(out,graphics);api->begin(out,graphics,0,&transparent);
    /* Actual1280x720 OSD: original[909,1,368,207]. Adjacent authored black
     * pixels are x908, x1277..1278, y0 and y208. Retain square corners. */
    api->rectangle(out,graphics,-1.0,-1.0,371.0,209.0);api->end(out,graphics);
}

#ifndef OPENTE3_MINIPLAYER_APERTURE_TEST
#include <dlfcn.h>
#include <errno.h>
#include <stdio.h>
#include <sys/mman.h>
#include <unistd.h>
static void (*mini_original_render)(void *,void *);
static const struct MiniGraphics mini_graphics={
    (void *)0x71b0ac,(void *)0x71d1b0,(void *)0x71acd0,(void *)0x71ac7c
};
static void mini_render_aperture(void *out,void *self)
{
    mini_original_render(out,self);int saved_errno=errno;
    void *bounds=NULL,*sprite=NULL;
    if(!self)goto done;
    memcpy(&bounds,(const uint8_t *)self+48,sizeof bounds);
    memcpy(&sprite,(const uint8_t *)self+44,sizeof sprite);
    if(!bounds || !sprite)goto done;
    double width,height;
    memcpy(&height,(const uint8_t *)bounds+8,sizeof height);
    memcpy(&width,(const uint8_t *)bounds+16,sizeof width);
    if(!mini_wine_rectangle(getenv("OPENTE3_UI_THEME"),width,height))goto done;
    void *graphics=NULL;
    ((void (*)(void **,void *))(*(uintptr_t **)sprite)[340/4])(&graphics,sprite);
    if(!graphics || *(uintptr_t *)graphics!=0x46c2110)goto done;
    mini_draw_aperture(&mini_graphics,graphics);
    static unsigned logged;
    if(logged++<4)fputs("OPENTE3_WINE_MINIPLAYER_APERTURE square=1 rim_filled=1\n",stderr);
done:
    errno=saved_errno;
}
__attribute__((constructor)) static void install_miniplayer_aperture(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       !mini_wine_rectangle(getenv("OPENTE3_UI_THEME"),368.0,207.0) ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo3edk33TiVoVideoViewEmbeddedBaseImpl_obj15renderVideoViewEv")!=0x21c0c00)return;
    const uintptr_t slots[]={0x491272c,0x4912874,0x4a9f28c,0x4b78b74};
    const struct {unsigned offset;uintptr_t method;} methods[]={
        {168,0x71b0ac},{160,0x71d1b0},{196,0x71acd0},{216,0x71ac7c}
    };
    for(unsigned i=0;i<sizeof slots/sizeof *slots;i++)
        if(*(uintptr_t *)slots[i]!=0x21c0c00)return;
    for(unsigned i=0;i<sizeof methods/sizeof *methods;i++)
        if(*(uintptr_t *)(0x46c2110+methods[i].offset)!=methods[i].method)return;
    const uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!page || (page&(page-1)))return;
    for(unsigned i=0;i<sizeof slots/sizeof *slots;i++)
        if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    mini_original_render=(void *)0x21c0c00;
    for(unsigned i=0;i<sizeof slots/sizeof *slots;i++)*(uintptr_t *)slots[i]=(uintptr_t)mini_render_aperture;
    fputs("OPENTE3_WINE_MINIPLAYER_APERTURE_READY slots=4\n",stderr);
}
#endif
