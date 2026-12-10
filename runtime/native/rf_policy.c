/* Keep the original explicit digital search for owned virtual RF channels.
 * Eiger's implicit channel-plan path reduces the major to an 8-bit physical
 * channel. Its explicit AtscV2 path already carries the full RF frequency. */
#include "rf_policy.h"
#include <dlfcn.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>

static unsigned char (*original_research)(void*,void*);
static void (*release_network)(void*);

static unsigned char explicit_rf(void *self,void *request)
{
    uint8_t *t=request;const uint8_t *c=NULL;
    if(t)memcpy(&c,t+44,sizeof c);
    uint32_t major=0,bits=0;
    if(c){memcpy(&major,c+60,4);memcpy(&bits,c+44,4);}
    if(!c || !c[56] || major<1 || major>9999 || !c[40] || !(bits&256u) ||
       access("/run/opente3-jellyfin-live-tv-authorized",R_OK))return original_research(self,request);
    uint32_t *flags=(uint32_t*)(t+52);
    if(!(*flags&256u) || (*flags&64u) || !(*flags&4096u))return original_research(self,request);
    FILE *file=fopen("/etc/opente3-jellyfin-channel-map.tsv","r");
    if(!file)return original_research(self,request);
    int owned=rf_owned_stream(file,major);fclose(file);
    if(!owned)return original_research(self,request);
    typedef int (*NetworkGet)(unsigned,const void*,void**);
    void *network=NULL;
    int found=((NetworkGet)(uintptr_t)0x27cdc0c)(171085,c,&network);
    int valid=found && rf_network_matches(major,network);
    if(network)release_network(network);
    if(!valid)return original_research(self,request);
    *flags &= ~256u;
    unsigned char result=original_research(self,request);
    *flags |= 256u;
    return result;
}

__attribute__((constructor)) static void install_explicit_rf(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    original_research=dlsym(RTLD_DEFAULT,"_ZN30NetAppNetworkSearchPolicyEiger27NetworkReSearchMomTuneSetupEP17NetAppTuneRequest");
    release_network=dlsym(RTLD_DEFAULT,"_ZN7TmkCore7DownRefEv");
    uintptr_t *table=dlsym(RTLD_DEFAULT,"_ZTV30NetAppNetworkSearchPolicyEiger");
    const uint32_t *get=(const uint32_t*)(uintptr_t)0x27cdc0c;
    if(!table || !release_network || (uintptr_t)original_research!=0x21f9534 ||
       (uintptr_t)(table+2)!=0x2ddfbf0 || table[6]!=(uintptr_t)original_research ||
       get[0]!=0x3c1c006e || get[1]!=0x279ccf74 || get[3]!=0x27bdffc8)return;
    long size=sysconf(_SC_PAGESIZE);
    if(size<=0)return;
    uintptr_t page=(uintptr_t)(table+6)&~((uintptr_t)size-1);
    if(mprotect((void*)page,(size_t)size,PROT_READ|PROT_WRITE))return;
    table[6]=(uintptr_t)explicit_rf;
    fprintf(stderr,"OPENTE3_EXPLICIT_RF installed=1\n");
}
