/* Adapt only the full Guide's optional last-channel billboard read. */
#ifndef OPENTE3_LIVE_GUIDE_FALLBACK_H
#define OPENTE3_LIVE_GUIDE_FALLBACK_H
#include <stdint.h>
#include <string.h>
struct LiveGuideChannelOps {
 int (*recent)(unsigned*,unsigned*,char[33]);
 void *(*load)(void*,unsigned,unsigned);
 unsigned long (*kind)(const void*);
 void (*release)(void*);
};
static int live_guide_fallback(void **output,void *pool,uintptr_t caller,
 uint32_t requested,uint32_t expected,int authorized,const struct LiveGuideChannelOps *ops)
{
 if(!output || !pool || caller!=0x10d613cu || requested!=expected || !authorized ||
    !ops || !ops->recent || !ops->load || !ops->kind || !ops->release)return 0;
 unsigned major,minor;char identity[33];
 if(!ops->recent(&major,&minor,identity))return 0;
 const uint8_t *previous=*output;
 if(previous) {
  if(ops->kind(previous)!=0x280a0)return 0;
  uint32_t number;memcpy(&number,previous+60,4);
  if(previous[56] && (number&65535)==major && (number>>31?(number>>16)&32767:0)==minor)return 0;
 }
 uint8_t *channel=ops->load(pool,major,minor);
 if(!channel)return 0;
 if(ops->kind(channel)!=0x280a0) {
  ops->release(channel);return 0;
 }
 uint32_t number;memcpy(&number,channel+60,4);
 if(!channel[56] || (number&65535)!=major ||
    (number>>31?(number>>16)&32767:0)!=minor) {
  ops->release(channel);return 0;
 }
 /* load returns the caller-owned original native reference. Its station /
    channel IDs, type, pool and every other field stay byte-for-byte intact. */
 *output=channel;if(previous)ops->release((void*)previous);return 1;
}
#endif
