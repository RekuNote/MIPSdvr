/* Premiere channel updates can retain an entry whose definition failed to
 * load. FindChannels assumes every linked entry has a definition (+28) and
 * crashes at 0x26281c0. Remove only incomplete in-memory cache entries after
 * the original update, while its caller still owns the manager's write lock.
 * No database, channel bits, numbering or received preferences are changed.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>

typedef uintptr_t Word;
static int (*original_update)(void*,void*,void*,void*);
static void (*down_ref)(void*);
static void (*remove_hash)(void*,void*);
static void (*remove_array)(void*,int,int);
static void retain(void *p){if(p)__sync_add_and_fetch((unsigned*)p+2,1);}

static unsigned prune_incomplete(void *manager){
    Word **link=(Word**)((char*)manager+32);unsigned removed=0;
    for(unsigned visited=0;*link && visited<100000;visited++){
        Word *entry=*link;
        if(entry[7] && entry[8]){link=(Word**)(entry+3);continue;}
        Word *next=(Word*)entry[3];retain(next);
        remove_hash((char*)manager+64,entry+4);
        *link=next;down_ref(entry);removed++;
    }
    if(removed){
        /* Discard derived preferred-HD alternatives; the next original cache
         * update rebuilds them. They must not retain an incomplete entry. */
        remove_array((char*)manager+36,0,*(unsigned short*)((char*)manager+46));
    }
    return removed;
}
static int update(void *self,void *database,void *manager,void *entries){
    int result=original_update(self,database,manager,entries);
    unsigned removed=prune_incomplete(manager);
    if(removed)fprintf(stderr,"OPENTE3_CHANNEL_CACHE_INCOMPLETE removed=%u\n",removed);
    return result;
}
#ifndef OPENTE3_CHANNEL_CACHE_TEST
__attribute__((constructor)) static void install_channel_cache_safety(void){
    if(!getenv("OPENTE3_LINUX_USER"))return;
    void *target=dlsym(RTLD_DEFAULT,"_ZN12NetAppSqlUcl22ChannelListCacheUpdateEP13TvSqlDatabaseP22TvNpkSqlChannelListMgrP24TvNpkSqlChannelListCache");
    if((uintptr_t)target!=0x2638274u)return;
    down_ref=dlsym(RTLD_DEFAULT,"_ZN7TmkCore7DownRefEv");
    remove_hash=dlsym(RTLD_DEFAULT,"_ZN13_TmkHashTable7_RemoveEPv");
    remove_array=dlsym(RTLD_DEFAULT,"_ZN15TmkGenericArray6RemoveEii");
    if(!down_ref || !remove_hash || !remove_array)return;
    original_update=target;
    uintptr_t first=0x2e21000u,last=first+0x110f94u;
    long page=sysconf(_SC_PAGESIZE);
    if(mprotect((void*)(first&~((uintptr_t)page-1)),last-(first&~((uintptr_t)page-1)),PROT_READ|PROT_WRITE))return;
    unsigned count=0;
    for(uintptr_t *slot=(uintptr_t*)first;slot<(uintptr_t*)last;slot++)
        if(*slot==(uintptr_t)target){*slot=(uintptr_t)update;count++;}
    if(count)fprintf(stderr,"OPENTE3_CHANNEL_CACHE_SAFETY slots=%u\n",count);
}
#endif
