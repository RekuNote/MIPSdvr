/* Round Wine's original Encore video aperture with the original Graphics API.
 * TiVoVideoViewEmbeddedBaseImpl::renderVideoView (0x21c0c00) clears its Sprite,
 * beginFill(0,0), drawRect(0,0,w,h), endFill. Replace only that transparent
 * path, after the native method has placed the same Sprite. No video scaling,
 * widget construction, screen drawing, input or full-screen player changes.
 * Guide's separate native header/footer textures use the same 4px inner arc.
 */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef void (*GraphicsVoid)(void *,void *);
typedef void (*GraphicsPoint)(void *,void *,double,double);
typedef void (*GraphicsCurve)(void *,void *,double,double,double,double);
struct NullAlpha { unsigned char null; unsigned char padding[7]; double value; };
typedef void (*GraphicsFill)(void *,void *,int,const struct NullAlpha *);
struct ApertureGraphics {
    GraphicsVoid clear,end_fill;
    GraphicsFill begin_fill;
    GraphicsPoint move_to,line_to;
    GraphicsCurve curve_to;
};

static int wine_miniplayer(const char *theme,double width,double height)
{
    return theme && !strcmp(theme,"wine_red") && width==368.0 && height==207.0;
}

static void rounded_aperture(const struct ApertureGraphics *api,void *graphics,
                             double width,double height)
{
    unsigned char result[8]={0};
    const struct NullAlpha transparent={0,{0},0.0};
    const double radius=4.0;
    /* Four native quadratic segments form a circular quarter arc, with
     * radial error below 0.002px at the four-pixel native radius. */
    static const double arc[][2]={{0.0,1.0},
        {-0.3826834323650897717,0.9238795325112867561},
        {-0.7071067811865475244,0.7071067811865475244},
        {-0.9238795325112867561,0.3826834323650897717},{-1.0,0.0}};
    const double divisor=1.9238795325112867561;
    const double cx=radius,cy=height-radius;
    api->clear(result,graphics);
    api->begin_fill(result,graphics,0,&transparent);
    api->move_to(result,graphics,0.0,0.0);
    api->line_to(result,graphics,width,0.0);
    api->line_to(result,graphics,width,height);
    api->line_to(result,graphics,radius,height);
    for(unsigned i=0;i<4;i++)
        api->curve_to(result,graphics,
            cx+radius*(arc[i][0]+arc[i+1][0])/divisor,
            cy+radius*(arc[i][1]+arc[i+1][1])/divisor,
            cx+radius*arc[i+1][0],cy+radius*arc[i+1][1]);
    api->line_to(result,graphics,0.0,0.0);
    api->end_fill(result,graphics);
}

#ifndef OPENTE3_MINIPLAYER_MASK_TEST
#include <dlfcn.h>
#include <errno.h>
#include <stdio.h>
#include <sys/mman.h>
#include <unistd.h>

static void (*original_render)(void *,void *);
static const struct ApertureGraphics original_graphics={
    (GraphicsVoid)0x71b0ac,(GraphicsVoid)0x71ac7c,
    (GraphicsFill)0x71d1b0,(GraphicsPoint)0x71ab44,
    (GraphicsPoint)0x71abe0,(GraphicsCurve)0x71afc0
};

static void render_video_aperture(void *out,void *self)
{
    const int incoming_errno=errno;
    static unsigned diagnosed;
    unsigned ordinal=__atomic_fetch_add(&diagnosed,1,__ATOMIC_RELAXED);
    const int trace=ordinal<16;
    if(trace)fprintf(stderr,"OPENTE3_WINE_MINIPLAYER_MASK entry=1 ordinal=%u self_present=%u\n",
                     ordinal,self!=NULL);
    errno=incoming_errno;
    original_render(out,self);
    const int native_errno=errno;
    if(!self) {
        if(trace)fputs("OPENTE3_WINE_MINIPLAYER_MASK branch=no_self\n",stderr);
        goto done;
    }
    void *bounds=NULL,*sprite=NULL;
    memcpy(&bounds,(unsigned char *)self+48,sizeof bounds);
    memcpy(&sprite,(unsigned char *)self+44,sizeof sprite);
    if(!bounds || !sprite) {
        if(trace)fprintf(stderr,"OPENTE3_WINE_MINIPLAYER_MASK branch=missing_state bounds=%u sprite=%u\n",
                         bounds!=NULL,sprite!=NULL);
        goto done;
    }
    double width,height;
    memcpy(&height,(unsigned char *)bounds+8,sizeof height);
    memcpy(&width,(unsigned char *)bounds+16,sizeof width);
    const char *theme=getenv("OPENTE3_UI_THEME");
    if(!wine_miniplayer(theme,width,height)) {
        if(trace)fprintf(stderr,"OPENTE3_WINE_MINIPLAYER_MASK branch=geometry width=%.17g height=%.17g wine=%u\n",
                         width,height,theme && !strcmp(theme,"wine_red"));
        goto done;
    }
    void *graphics=NULL;
    uintptr_t *sprite_table=*(uintptr_t **)sprite;
    ((void (*)(void **,void *))sprite_table[340/4])(&graphics,sprite);
    if(!graphics || *(uintptr_t **)graphics!=(uintptr_t *)0x46c2110) {
        if(trace)fprintf(stderr,"OPENTE3_WINE_MINIPLAYER_MASK branch=graphics graphics=%u table=%lx\n",
                         graphics!=NULL,(unsigned long)(graphics?*(uintptr_t *)graphics:0));
        goto done;
    }
    rounded_aperture(&original_graphics,graphics,width,height);
    static unsigned seen;
    if(seen++<4)fprintf(stderr,"OPENTE3_WINE_MINIPLAYER_MASK native_graphics=1 width=368 height=207 lower_left_radius=4\n");
done:
    errno=native_errno;
}

__attribute__((constructor)) static void install_miniplayer_mask(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       !wine_miniplayer(getenv("OPENTE3_UI_THEME"),368.0,207.0))return;
    if((uintptr_t)dlsym(RTLD_DEFAULT,
       "_ZN3com4tivo3edk33TiVoVideoViewEmbeddedBaseImpl_obj15renderVideoViewEv")!=0x21c0c00)return;
    /* Two original implementation tables and the two direct-call GOT aliases.
     * Do not patch .eh_frame or relocation records containing the same word. */
    const uintptr_t slots[]={0x491272c,0x4912874,0x4a9f28c,0x4b78b74};
    const struct {unsigned offset;uintptr_t target;} graphics_words[]={
        {168,0x71b0ac},{216,0x71ac7c},{160,0x71d1b0},
        {236,0x71ab44},{232,0x71abe0},{172,0x71afc0}
    };
    for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++)
        if(*(uintptr_t *)slots[i]!=0x21c0c00)return;
    for(unsigned i=0;i<sizeof graphics_words/sizeof graphics_words[0];i++)
        if(*(uintptr_t *)(0x46c2110+graphics_words[i].offset)!=graphics_words[i].target)return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!page || (page&(page-1)))return;
    for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++)
        if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    original_render=(void (*)(void *,void *))0x21c0c00;
    for(unsigned i=0;i<sizeof slots/sizeof slots[0];i++)
        *(uintptr_t *)slots[i]=(uintptr_t)render_video_aperture;
    fprintf(stderr,"OPENTE3_WINE_MINIPLAYER_MASK installed=4 native_aperture_only=1\n");
}
#endif
