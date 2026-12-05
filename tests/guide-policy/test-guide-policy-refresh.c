#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <stdlib.h>
#include <unistd.h>
#include <utime.h>
#include "tvbus_guide_policy.h"

static void put_file(const char *path,const uint8_t *bytes,size_t size,time_t modified) {
 FILE *f=fopen(path,"wb");assert(f);assert(fwrite(bytes,1,size,f)==size);assert(!fclose(f));
 struct utimbuf stamp={modified,modified};assert(!utime(path,&stamp));
}
int main(void) {
 char folder[]="/tmp/opente3-guide-policy-test-XXXXXX";assert(mkdtemp(folder));
 char path[256],replacement[256];snprintf(path,sizeof path,"%s/policy",folder);
 snprintf(replacement,sizeof replacement,"%s/new",folder);
 uint8_t bytes[20]={0};guide_put32(bytes,0x4f544750);guide_put32(bytes+4,1);
 guide_put32(bytes+8,20792);guide_put32(bytes+12,4);memcpy(bytes+16,"test",4);
 uint64_t midnight=UINT64_C(20791)*86400;
 struct GuidePolicy policy={0};
 put_file(path,bytes,sizeof bytes,midnight-10);
 assert(guide_policy_read(&policy,path,midnight+10)); /* crosses UTC midnight */
 assert(policy.size==4 && !memcmp(policy.controls,"test",4));
 assert(guide_policy_read(&policy,path,midnight+1190));
 assert(!guide_policy_read(&policy,path,midnight+1191));assert(!policy.size);
 put_file(path,bytes,sizeof bytes,midnight+11);
 assert(!guide_policy_read(&policy,path,midnight+10)); /* future-dated cache */
 put_file(path,bytes,sizeof bytes,midnight);
 assert(guide_policy_read(&policy,path,midnight+10));
 memcpy(bytes+16,"next",4);put_file(replacement,bytes,sizeof bytes,midnight);
 assert(!rename(replacement,path)); /* reopen the replacement inode */
 assert(guide_policy_read(&policy,path,midnight+10));assert(!memcmp(policy.controls,"next",4));
 assert(!unlink(path));assert(!guide_policy_read(&policy,path,midnight+10));assert(!policy.size);
 put_file(path,bytes,19,midnight);assert(!guide_policy_read(&policy,path,midnight+10));
 guide_put32(bytes+8,20791);put_file(path,bytes,20,midnight);
 assert(!guide_policy_read(&policy,path,midnight+10)); /* old UTC-day grant */
 uint8_t input[52]={0},reply[512]={0},renewal[512]={0};
 guide_put32(input+8,0x16512);guide_put32(input+12,28);guide_put32(input+20,0x7d3c14);
 guide_put32(input+24,0x12340003);guide_put32(input+28,0x16515);guide_put32(input+32,0x297163);
 guide_put32(input+36,12);guide_put32(input+40,5);
 policy=(struct GuidePolicy){.expires_day=20792,.size=4};memcpy(policy.controls,"test",4);
 assert(guide_policy_reply(&policy,20791,input,52,reply,sizeof reply)==56);
 assert(guide_be32(reply+40)==2); /* INSECURE, never SECURE */
 struct GuideLease lease={.size=56,.renew_at=300};memcpy(lease.reply,reply,56);
 memcpy(policy.controls,"less",4);guide_policy_update_lease(&policy,&lease);
 assert(!lease.renew_at && !memcmp(lease.reply+52,"less",4));
 assert(guide_policy_renew(&policy,20791,&lease,1,renewal,sizeof renewal)==108);
 assert(guide_be32(renewal+40)==1 && guide_be32(renewal+52+40)==2);
 assert(guide_policy_unavailable(&lease,reply,sizeof reply)==52);
 assert(guide_be32(reply+40)==1 && !guide_be32(reply+48));
 guide_put32(input+20,0x123456);assert(!guide_policy_reply(&policy,20791,input,52,reply,sizeof reply));
 guide_put32(input+20,0x7d3c14);guide_put32(input+40,3);
 assert(!guide_policy_reply(&policy,20791,input,52,reply,sizeof reply)); /* no real-ticket adaptation */
 unlink(path);rmdir(folder);puts("Guide policy: midnight/freshness/replacement/revocation/scope PASS");
 return 0;
}
