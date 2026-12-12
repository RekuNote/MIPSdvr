/* Resynchronize the ORIGINAL HD Guide's no-channel notification before its
 * original grid paint. No drawing, replacement resources, channel IDs or DB
 * state are supplied here. The filtered native list remains genuinely empty.
 */
#ifndef OPENTE3_GUIDE_EMPTY_STATE_H
#define OPENTE3_GUIDE_EMPTY_STATE_H
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static void (*guide_empty_original_paint)(void *,void *);
static void (*guide_empty_original_update)(void *);
static unsigned guide_empty_enabled,guide_empty_traces;
static uint32_t guide_empty_word(const void *object,unsigned offset) {
 uint32_t value;memcpy(&value,(const char*)object+offset,sizeof value);return value;
}
static int guide_empty_category(unsigned genre) {
 return genre==5 || genre==6 || genre==7 || genre==8 || genre==9 || genre==10 || genre==18;
}
static void *guide_empty_container(void *guts) {
#ifdef OPENTE3_GUIDE_EMPTY_CONTAINER
 return OPENTE3_GUIDE_EMPTY_CONTAINER(guts);
#else
 return (void*)(uintptr_t)guide_empty_word(guts,12);
#endif
}
static int guide_empty_sync(void *guts) {
 if(!guide_empty_enabled || !guts || !guide_empty_original_update)return 0;
 uint32_t kind=guide_empty_word(guts,0);
 if(kind!=0x2daa638u && kind!=0x2daa498u && kind!=0x2daa7c0u)return 0;
 unsigned count=guide_empty_word(guts,168);if(count>10000)return 0;
 void *container=guide_empty_container(guts);
 if(!container || guide_empty_word(container,0)!=0x2d7c2c8u ||
    !guide_empty_category(guide_empty_word(container,440)))return 0;
 unsigned shown=((const unsigned char*)container)[352];if(shown>1)return 0;
 int changed=shown!=(count==0);
 /* This exact firmware routine calls the container's native notification
  * setter and the HD guts' native invalidation callback. It owns visibility,
  * dirty flags, text selection, fonts, background and subsequent repaint. */
 if(changed)guide_empty_original_update(guts);
 if(!count && guide_empty_traces++<8)
  fprintf(stderr,"OPENTE3_GUIDE_EMPTY_NATIVE channels=0 shown=%u sync=%d\n",shown,changed);
 return changed;
}
static void guide_empty_paint(void *guts,void *graphics) {
 guide_empty_sync(guts);guide_empty_original_paint(guts,graphics);
}
static int guide_empty_paint_guard(uintptr_t address,const uint32_t *code) {
 return address==0x15dfa2cu && code && code[0]==0x3c1c0193u &&
  code[1]==0x279ca73cu && code[2]==0x0399e021u && code[3]==0x27bdffc8u;
}
static int guide_empty_update_guard(uintptr_t address,const uint32_t *code) {
 return address==0x15dfc88u && code && code[0]==0x27bdffd8u &&
  code[1]==0xafbf0020u && code[2]==0xafb1001cu && code[3]==0xafb00018u;
}
#ifndef OPENTE3_GUIDE_EMPTY_STATE_TEST
static void guide_empty_install(void) {
 void *paint=dlsym(RTLD_DEFAULT,"_ZN19TvGridGuideBaseGuts14PaintComponentEP10SiGraphics");
 void *update=dlsym(RTLD_DEFAULT,"_ZN19TvGridGuideBaseGuts31UpdateContainerNotificationTextEv");
 if(!guide_empty_paint_guard((uintptr_t)paint,paint) ||
    !guide_empty_update_guard((uintptr_t)update,update))return;
 /* Exact +112 paint slots of the three ORIGINAL HD grid guts vtables.
  * SD and list Guide dispatch remain unchanged. Validate all before writes. */
 const uintptr_t slots[]={0x2daa508u,0x2daa6a8u,0x2daa830u};
 for(unsigned i=0;i<3;i++)if(*(uint32_t*)slots[i]!=0x15dfa2cu)return;
 long page=sysconf(_SC_PAGESIZE);if(page<=0)return;
 for(unsigned i=0;i<3;i++)if(mprotect((void*)(slots[i]&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE))return;
 guide_empty_original_paint=paint;guide_empty_original_update=update;
 for(unsigned i=0;i<3;i++)*(uint32_t*)slots[i]=(uint32_t)(uintptr_t)guide_empty_paint;
 guide_empty_enabled=1;
 fprintf(stderr,"OPENTE3_GUIDE_EMPTY_NATIVE_STAGED original_notification=1 slots=3\n");
}
#endif
#endif
