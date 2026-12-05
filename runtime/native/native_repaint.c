/* The translated DirectFB backend must repaint the original scene after
 * focus/discovery changes. Its partial pass restores a cached background
 * across static labels without repainting those labels. Use the firmware's
 * existing full-viewport damage path; never synthesize UI pixels or text.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>

typedef void (*StageRender)(void *,void *,int);
static StageRender original_render;
static unsigned char *full_damage;
static void *renderer_handle;

static void render_stage(void *out,void *stage,int send_enter_frame)
{
    if(!full_damage){
        /* NME loads after the executable's constructors. Resolve it here,
         * on its own event thread, once it is already loaded. */
        void *handle=dlopen("/usr/lib/haxe/openfl-tivo-stb.ndll",RTLD_LAZY|RTLD_NOLOAD);
        if(handle){
            void *(*entry)(void)=dlsym(handle,"nme_render_stage__1");
            void *dirty=dlsym(handle,"nme_stage_get_display_dirty_rect__1");
            Dl_info info;
            if(entry && dladdr((void *)entry,&info)){
                uintptr_t base=(uintptr_t)info.dli_fbase;
                /* Exact original Premiere library: export, implementation,
                 * debug export and its writable one-shot full-damage flag.
                 * IDA: RenderStage 0x48fac consumes/clears 0xc64ba only when
                 * the original stage is already dirty. Idle stays idle. */
                if((uintptr_t)entry==base+0x3606c &&
                   (uintptr_t)entry()==base+0x36f9c &&
                   (uintptr_t)dirty==base+0x362bc){
                    full_damage=(unsigned char *)(base+0xc64ba);
                    renderer_handle=handle;
                    fprintf(stderr,"OPENTE3_NATIVE_FULL_DAMAGE enabled=1\n");
                }
            }
            if(!full_damage)dlclose(handle);
        }
    }
    if(full_damage)*full_damage=1;
    original_render(out,stage,send_enter_frame);
}

__attribute__((constructor)) static void install_native_repaint(void)
{
    if(!getenv("OPENTE3_LINUX_USER") || getenv("OPENTE3_NATIVE_PARTIAL_REPAINT"))return;
    const char *name="_ZN6openfl7display9Stage_obj9nmeRenderEb";
    if((uintptr_t)dlsym(RTLD_DEFAULT,name)!=0x702ad0)return;
    uintptr_t slots[]={0x46c1350,0x4a8e274};
    for(unsigned i=0;i<2;i++)if(*(uintptr_t *)slots[i]!=0x702ad0)return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    for(unsigned i=0;i<2;i++)
        if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    original_render=(StageRender)0x702ad0;
    for(unsigned i=0;i<2;i++)*(uintptr_t *)slots[i]=(uintptr_t)render_stage;
}
