/* Observed live-source quality in the firmware's own channel definition.
 * HD/UHD are derived flags, not user channel preferences. No database writes.
 */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <dlfcn.h>
#include <time.h>
#include <sys/mman.h>
#include <unistd.h>
typedef void *(*definition_fn)(void*,void*,uint64_t,uint64_t,int,int);
static definition_fn original_definition;
static struct {unsigned major,minor,bits;} quality[1000];
static unsigned count;
static time_t checked;
static void refresh(void){
    time_t now=time(NULL);if(now==checked)return;checked=now;count=0;
    FILE *f=fopen("/etc/opente3-video-quality.tsv","r");if(!f)return;
    unsigned major,minor,bits;
    while(count<1000 && fscanf(f,"%u %u %u",&major,&minor,&bits)==3){
        if(major>65535 || minor>32767 || bits&~135266304u)continue;
        quality[count].major=major;quality[count].minor=minor;quality[count++].bits=bits;
    }
    fclose(f);
}
static void *definition(void *out,void *self,uint64_t id,uint64_t body,int options,int mask){
    void *result=original_definition(out,self,id,body,options,mask);
    uint32_t *value=*(uint32_t**)out;if(!value)return result;
    refresh();unsigned number=value[15];
    unsigned major=number&65535,minor=number&0x80000000u?(number>>16)&32767:0;
    for(unsigned i=0;i<count;i++)if(quality[i].major==major && quality[i].minor==minor){
        value[11]=(value[11]&~135266304u)|quality[i].bits;break;
    }
    return result;
}
#ifndef OPENTE3_QUALITY_TEST
__attribute__((constructor)) static void install_quality(void){
    if(!getenv("OPENTE3_LINUX_USER"))return;
    void *target=dlsym(RTLD_DEFAULT,"_ZN22TvNpkSqlChannelListMgr20GetChannelDefinitionEyy29TvNpkChannelDefinitionOptions20TvNpkChannelBitField");
    if((uintptr_t)target!=0x26278b8u)return;
    original_definition=(definition_fn)target;
    uintptr_t first=0x2e21000u,last=first+0x110f94u;long page=sysconf(_SC_PAGESIZE);
    uintptr_t base=first&~((uintptr_t)page-1);
    if(mprotect((void*)base,last-base,PROT_READ|PROT_WRITE))return;
    unsigned slots=0;
    for(uintptr_t *slot=(uintptr_t*)first;slot<(uintptr_t*)last;slot++)
        if(*slot==(uintptr_t)target){*slot=(uintptr_t)definition;slots++;}
    fprintf(stderr,"OPENTE3_CHANNEL_QUALITY slots=%u\n",slots);
}
#endif
