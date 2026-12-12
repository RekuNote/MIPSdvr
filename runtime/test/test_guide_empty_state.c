/* Original no-channel notification sync before original paint; no rendering. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static unsigned char guts[192],container[512];
static unsigned updates,paints,step;
static void *test_container(void *self){assert(self==guts);return container;}
#define OPENTE3_GUIDE_EMPTY_STATE_TEST
#define OPENTE3_GUIDE_EMPTY_CONTAINER(self) test_container(self)
#include "../native/guide_empty_state.h"
static void word(unsigned char *object,unsigned offset,uint32_t value){memcpy(object+offset,&value,4);}
static void original_update(void *self) {
 assert(self==guts);updates++;assert(step==0);step=1;
 /* Reproduce the original setter's VERIFIED three flags, not new widgets. */
 container[352]=(guide_empty_word(guts,168)==0);container[353]=1;container[468]=1;
}
static void original_paint(void *self,void *graphics) {
 assert(self==guts && graphics==(void*)0x1234);paints++;step=2;
}
static void fixture(unsigned count,unsigned genre,unsigned shown) {
 memset(guts,0,sizeof guts);memset(container,0,sizeof container);
 word(guts,0,0x2daa638);word(guts,168,count);word(container,0,0x2d7c2c8);
 word(container,440,genre);container[352]=(unsigned char)shown;
 guide_empty_enabled=1;guide_empty_original_update=original_update;guide_empty_original_paint=original_paint;
 updates=paints=step=0;
}
int main(void) {
 fixture(0,7,0);guide_empty_paint(guts,(void*)0x1234);
 assert(updates==1 && paints==1 && step==2 && container[352] && container[353] && container[468]);
 assert(!guide_empty_word(guts,168) && guide_empty_word(container,440)==7);
 unsigned char expected[512];memset(expected,0,sizeof expected);word(expected,0,0x2d7c2c8);word(expected,440,7);
 expected[352]=expected[353]=expected[468]=1;assert(!memcmp(expected,container,sizeof expected));
 step=0;guide_empty_paint(guts,(void*)0x1234);assert(updates==1 && paints==2); /* No repeated flag changes. */
 fixture(12,10,1);guide_empty_paint(guts,(void*)0x1234);assert(updates==1 && !container[352]); /* Recovery. */
 fixture(12,10,0);guide_empty_paint(guts,(void*)0x1234);assert(!updates && paints==1);
 const unsigned native_filters[]={0,15,253,254,999};
 for(unsigned i=0;i<5;i++){fixture(0,native_filters[i],0);guide_empty_paint(guts,(void*)0x1234);assert(!updates && paints==1 && !container[352]);}
 fixture(0,7,0);word(guts,0,0x2d7b308);assert(!guide_empty_sync(guts) && !updates); /* SD. */
 fixture(0,7,0);word(container,0,0x2d7cd00);assert(!guide_empty_sync(guts) && !updates);
 fixture(10001,7,0);assert(!guide_empty_sync(guts) && !updates);
 fixture(0,7,2);assert(!guide_empty_sync(guts) && !updates);
 fixture(0,7,0);guide_empty_enabled=0;assert(!guide_empty_sync(guts) && !updates);
 fixture(0,7,0);guide_empty_original_update=NULL;assert(!guide_empty_sync(guts) && !updates);
 assert(!guide_empty_sync(NULL));
 uint32_t paint[]={0x3c1c0193,0x279ca73c,0x0399e021,0x27bdffc8};
 uint32_t update[]={0x27bdffd8,0xafbf0020,0xafb1001c,0xafb00018};
 assert(guide_empty_paint_guard(0x15dfa2c,paint));assert(guide_empty_update_guard(0x15dfc88,update));
 assert(!guide_empty_paint_guard(1,(const uint32_t*)1));assert(!guide_empty_update_guard(1,(const uint32_t*)1));
 assert(!guide_empty_paint_guard(0x15dfa2c,NULL));assert(!guide_empty_update_guard(0x15dfc88,NULL));
 for(unsigned i=0;i<4;i++){
  paint[i]^=4;assert(!guide_empty_paint_guard(0x15dfa2c,paint));paint[i]^=4;
  update[i]^=4;assert(!guide_empty_update_guard(0x15dfc88,update));update[i]^=4;
 }
 puts("Original HD Guide empty notification sync, recovery, unchanged category/count and ABI rejection passed");
 return 0;
}
