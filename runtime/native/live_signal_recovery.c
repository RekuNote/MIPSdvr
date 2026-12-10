/* Complete the original Live TV signal recovery when a delayed failure
 * notice races its ACCESS_LOCK update. A decoded picture alone never grants
 * signal/access: only the native status callback and its cleared failure
 * flag can authorize this use of the original HideLostSignalHelp path. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef OPENTE3_SIGNAL_RECOVERY_TEST
#include <pthread.h>
#include <dlfcn.h>
#include <sys/mman.h>
#include <unistd.h>
#endif
#ifndef SIGNAL_RECOVERY_POINTER
#define SIGNAL_RECOVERY_POINTER(value) ((void *)(uintptr_t)(value))
#endif

struct SignalRecovery {
    void *watch;
    uint64_t input;
    unsigned recovered,logged;
};
static struct SignalRecovery signal_recovery[8];
static unsigned signal_recovery_next;
static pthread_mutex_t signal_recovery_lock=PTHREAD_MUTEX_INITIALIZER;
static int (*original_signal_status)(void *,void *);
static int (*original_show_signal)(void *,void *);
static int (*original_signal_playinfo)(void *,void *);
static int (*original_hide_signal)(void *);
static int (*original_signal_visible)(void *,int);
static unsigned long (*signal_recovery_kind)(const void *);

static uint32_t signal_recovery_word(const void *object,unsigned offset)
{uint32_t value;memcpy(&value,(const char *)object+offset,sizeof value);return value;}
static uint64_t signal_recovery_input(const void *status)
{uint64_t value;memcpy(&value,(const char *)status+16,sizeof value);return value;}
static int signal_recovery_failed(const void *watch)
{return ((const unsigned char *)watch)[848]!=0;}

static struct SignalRecovery *signal_recovery_find(void *watch)
{
    for(unsigned i=0;i<8;i++)if(signal_recovery[i].watch==watch)return &signal_recovery[i];
    return NULL;
}
static void signal_recovery_observe(void *watch,void *status)
{
    if(!watch || !status || !signal_recovery_kind || signal_recovery_kind(status)!=170297)return;
    unsigned state=signal_recovery_word(status,36);
    pthread_mutex_lock(&signal_recovery_lock);
    struct SignalRecovery *entry=signal_recovery_find(watch);
    if(!entry){entry=&signal_recovery[signal_recovery_next++%8];memset(entry,0,sizeof *entry);}
    entry->watch=watch;entry->input=signal_recovery_input(status);
    entry->recovered=state==3 && !signal_recovery_failed(watch);
    entry->logged=0;
    pthread_mutex_unlock(&signal_recovery_lock);
}
static int signal_recovery_allowed(void *watch,void *status)
{
    if(!watch || signal_recovery_failed(watch))return 0;
    if(status && (!signal_recovery_kind || signal_recovery_kind(status)!=170297 ||
                  signal_recovery_word(status,36)>=3))return 0;
    pthread_mutex_lock(&signal_recovery_lock);
    struct SignalRecovery *entry=signal_recovery_find(watch);
    int allowed=entry && entry->recovered &&
                (!status || entry->input==signal_recovery_input(status));
    pthread_mutex_unlock(&signal_recovery_lock);
    return allowed;
}
static void signal_recovery_log(void *watch,const char *reason)
{
    pthread_mutex_lock(&signal_recovery_lock);
    struct SignalRecovery *entry=signal_recovery_find(watch);
    if(entry && !entry->logged){
        entry->logged=1;
        fprintf(stderr,"OPENTE3_LIVE_SIGNAL_RECOVERED reason=%s native_access_lock=3\n",reason);
    }
    pthread_mutex_unlock(&signal_recovery_lock);
}
static int recover_signal_status(void *watch,void *status)
{
    int result=original_signal_status(watch,status);
    signal_recovery_observe(watch,status);
    return result;
}
static int recover_signal_show(void *watch,void *status)
{
    if(signal_recovery_allowed(watch,status)){
        signal_recovery_log(watch,"late_notice");
        return original_hide_signal(watch);
    }
    return original_show_signal(watch,status);
}
static int recover_signal_playinfo(void *watch,void *info)
{
    int result=original_signal_playinfo(watch,info);
    if(!signal_recovery_allowed(watch,NULL))return result;
    void *widget=SIGNAL_RECOVERY_POINTER(signal_recovery_word(watch,588));
    /* These are exactly the original lost signal/data/access notice IDs
     * removed by HideLostSignalHelp153c4f4; other notices are untouched. */
    if(widget && (original_signal_visible(widget,50) ||
                  original_signal_visible(widget,11) || original_signal_visible(widget,13))){
        original_hide_signal(watch);
        signal_recovery_log(watch,"pending_notice");
    }
    return result;
}

#ifndef OPENTE3_SIGNAL_RECOVERY_TEST
__attribute__((constructor)) static void install_live_signal_recovery(void)
{
    const char *mode=getenv("OPENTE3_LINUX_USER"),*tuners=getenv("OPENTE3_NATIVE_TUNERS");
    if(!mode || strcmp(mode,"1") || !tuners || strcmp(tuners,"1") ||
       access("/run/opente3-jellyfin-live-tv-authorized",F_OK))return;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN15TvWatchLiveBase31ProcessSignalStatusChangeHelperEP27TvVideoInputSignalStatusTmk")!=0x153f798 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN15TvWatchLiveBase18ShowLostSignalHelpEP27TvVideoInputSignalStatusTmk")!=0x153e644 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN15TvWatchLiveBase18HideLostSignalHelpEv")!=0x153c4f4 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN15TvWatchLiveBase27ProcessPlayInfoChangeHelperEP18TvVideoPlayInfoTmk")!=0x15467b8)return;
    void *library=dlopen("/lib/libtvbustmk.so",RTLD_LAZY|RTLD_LOCAL);
    if(!library)return;
    signal_recovery_kind=dlsym(library,"_ZNK14TvIdlStructTmk11IdlStructIdEv");
    if(!signal_recovery_kind)return;
    /* Exact multi-GOT references from this Premiere executable. No renderer,
     * status payload, source lock decision or executable instruction changes. */
    uintptr_t slots[]={0x2e4a3c0,0x2f1150c,0x2e8f5e0,0x2f0bd30,0x2e63538,0x2f09b84};
    uintptr_t expected[]={0x153f798,0x153f798,0x153e644,0x153e644,0x15467b8,0x15467b8};
    uintptr_t replacement[]={(uintptr_t)recover_signal_status,(uintptr_t)recover_signal_status,
        (uintptr_t)recover_signal_show,(uintptr_t)recover_signal_show,
        (uintptr_t)recover_signal_playinfo,(uintptr_t)recover_signal_playinfo};
    for(unsigned i=0;i<6;i++)if(*(uintptr_t *)slots[i]!=expected[i])return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!page || (page&(page-1)))return;
    for(unsigned i=0;i<6;i++)if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    original_signal_status=(void *)0x153f798;original_show_signal=(void *)0x153e644;
    original_signal_playinfo=(void *)0x15467b8;original_hide_signal=(void *)0x153c4f4;
    original_signal_visible=(void *)0x15858a8;
    for(unsigned i=0;i<6;i++)*(uintptr_t *)slots[i]=replacement[i];
    fprintf(stderr,"OPENTE3_LIVE_SIGNAL_RECOVERY installed=1 slots=6\n");
}
#endif
