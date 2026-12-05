/* Local backend capabilities, using the firmware's explicit INSECURE status.
 * This is not a TiVo ticket or subscription response. The original service is
 * still queried; only its empty NO_VALID_TICKET result for TIVOPVR is adapted.
 */
#ifndef OPENTE3_TVBUS_GUIDE_POLICY_H
#define OPENTE3_TVBUS_GUIDE_POLICY_H
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <stdio.h>
#include <sys/stat.h>

enum { guide_policy_max_age=1200 };

struct GuidePolicy { uint32_t expires_day; size_t size; uint8_t controls[256]; };
struct GuideLease {
 uint32_t client,server,session;
 uint64_t renew_at;
 size_t size;
 uint8_t reply[52+256];
};
static uint32_t guide_be32(const uint8_t *p) {
 return (uint32_t)p[0]<<24 | (uint32_t)p[1]<<16 | (uint32_t)p[2]<<8 | p[3];
}
static void guide_put32(uint8_t *p,uint32_t n) {
 p[0]=n>>24;p[1]=n>>16;p[2]=n>>8;p[3]=n;
}
static int guide_policy_load(struct GuidePolicy *policy,const uint8_t *bytes,size_t size) {
 if(size<16 || guide_be32(bytes)!=0x4f544750 || guide_be32(bytes+4)!=1) return 0;
 uint32_t count=guide_be32(bytes+12);
 if(!count || count>sizeof policy->controls || size!=16+count) return 0;
 policy->expires_day=guide_be32(bytes+8);policy->size=count;
 memcpy(policy->controls,bytes+16,count);return 1;
}
static int guide_policy_read(struct GuidePolicy *policy,const char *path,uint64_t utc_seconds) {
 /* Reopen after atomic replacement, and independently expire stale provider
  * checks even when a host helper has stopped or the network stays down. */
 struct GuidePolicy next={0};struct stat info;
 FILE *file=fopen(path,"rb");
 if(!file){*policy=next;return 0;}
 uint8_t bytes[sizeof next.controls+17];
 int fresh=fstat(fileno(file),&info)==0 && S_ISREG(info.st_mode) && info.st_mtime>0 &&
     utc_seconds>0 && (uint64_t)info.st_mtime<=utc_seconds &&
     utc_seconds-(uint64_t)info.st_mtime<=guide_policy_max_age;
 size_t size=fresh ? fread(bytes,1,sizeof bytes,file) : 0;
 int valid=fresh && !ferror(file) && guide_policy_load(&next,bytes,size) &&
     utc_seconds/86400<next.expires_day;
 fclose(file);*policy=valid ? next : (struct GuidePolicy){0};return valid;
}
static size_t guide_policy_unavailable(const struct GuideLease *lease,uint8_t *output,size_t capacity) {
 if(lease->size<52 || lease->size>sizeof lease->reply || capacity<52 ||
    guide_be32(lease->reply+40)!=2)return 0;
 memcpy(output,lease->reply,52);
 guide_put32(output+12,28);guide_put32(output+36,12);
 guide_put32(output+40,1);guide_put32(output+44,0);guide_put32(output+48,0);
 return 52;
}
static void guide_policy_update_lease(const struct GuidePolicy *policy,struct GuideLease *lease) {
 if(!lease->size || !policy->size || lease->size<52 || lease->size>sizeof lease->reply ||
    guide_be32(lease->reply+40)!=2)return;
 lease->size=52+policy->size;lease->renew_at=0;
 guide_put32(lease->reply+12,28+policy->size);guide_put32(lease->reply+36,12+policy->size);
 guide_put32(lease->reply+48,policy->size);memcpy(lease->reply+52,policy->controls,policy->size);
}
static size_t guide_policy_reply(const struct GuidePolicy *policy,uint32_t utc_day,
                                const uint8_t *input,size_t length,uint8_t *output,size_t capacity) {
 /* 24-byte bus header, 16-byte IDL envelope, three fixed U32 fields. */
 if(!policy->size || !utc_day || utc_day>=policy->expires_day || length!=52 ||
    guide_be32(input+8)!=0x16512 || guide_be32(input+12)!=28 ||
    guide_be32(input+20)!=0x7d3c14 || guide_be32(input+24)!=0x12340003 ||
    guide_be32(input+28)!=0x16515 || guide_be32(input+32)!=0x297163 ||
    guide_be32(input+36)!=12 || guide_be32(input+40)!=5 || guide_be32(input+48)!=0)
  return 0;
 const size_t total=52+policy->size;
 if(total>capacity) return 0;
 memcpy(output,input,52);
 guide_put32(output+12,28+policy->size);guide_put32(output+36,12+policy->size);
 guide_put32(output+40,2); /* Original enum: INSECURE; never SECURE. */
 guide_put32(output+44,0);guide_put32(output+48,policy->size);
 memcpy(output+52,policy->controls,policy->size);return total;
}

static size_t guide_policy_renew(const struct GuidePolicy *policy,uint32_t utc_day,
                                const struct GuideLease *lease,uint64_t now,
                                uint8_t *output,size_t capacity) {
 /* Original HandleUpdate keeps the first INSECURE timestamp on identical
  * updates and CheckExpiration removes it after 600s. A local backend lease
  * must be renewed as a new availability transition before that deadline.
  * Publish NO_SERVICE then the checked local INSECURE state together. Never
  * claim SECURE, extend a real ticket, or change another service/client.
  */
 if(!policy->size || !utc_day || utc_day>=policy->expires_day || !lease->size ||
    now<lease->renew_at || lease->size!=52+policy->size ||
    lease->size>sizeof lease->reply || capacity<52+lease->size ||
    guide_be32(lease->reply+40)!=2) return 0;
 memcpy(output,lease->reply,52);
 guide_put32(output+12,28);guide_put32(output+36,12);
 guide_put32(output+40,1);guide_put32(output+44,0);guide_put32(output+48,0);
 memcpy(output+52,lease->reply,lease->size);
 return 52+lease->size;
}
#endif
