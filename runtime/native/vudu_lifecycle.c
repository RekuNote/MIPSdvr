/* Preserve the original Vudu stop/navigation path when its client fails to
 * exit. Application::Stop already sends STOP and waits the original 30s.
 * libtmk then sends SIGTERM, but its runner destructor waits indefinitely
 * if that handler aborts media without exiting. Only the exact owned Vudu
 * child is forced to finish after this original timeout; no host is killed.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

typedef int (*VuduTimeout)(void *);
typedef int (*RunnerGroupId)(void *);
typedef int (*RunnerTerminate)(void *);
typedef void (*SharedCtor)(void *);
typedef int (*SharedInitialize)(void *,unsigned);
typedef int (*SharedClose)(void *);
typedef void (*SharedDtor)(void *);
static VuduTimeout original_vudu_timeout;
static RunnerGroupId runner_group_id;
static RunnerTerminate runner_terminate;
static SharedCtor shared_ctor;
static SharedInitialize shared_initialize;
static SharedClose shared_close;
static SharedDtor shared_dtor;

static int command_has(const char *buffer, size_t length, const char *wanted)
{
    if(!length || buffer[length-1])return 0;
    size_t at=0, size=strlen(wanted);
    while(at<length){
        size_t end=at;
        while(end<length && buffer[end])end++;
        if(end==length)return 0; /* Truncated argv is not an identity proof. */
        if(end-at==size && !memcmp(buffer+at,wanted,size))return 1;
        at=end+1;
    }
    return 0;
}

static ssize_t read_proc(const char *path, char *buffer, size_t capacity)
{
    int fd=open(path,O_RDONLY|O_CLOEXEC);
    if(fd<0)return -1;
    ssize_t size=read(fd,buffer,capacity);
    close(fd);
    return size;
}

static int owned_vudu_child(int pid)
{
    if(pid<=1 || pid==(int)getpid())return 0;
    char path[64], command[4096], status[4096];
    snprintf(path,sizeof path,"/proc/%d/cmdline",pid);
    ssize_t size=read_proc(path,command,sizeof command);
    if(size<=0 || size==(ssize_t)sizeof command ||
       !command_has(command,(size_t)size,"/tvbin/vudu/bin/vudu"))return 0;
    snprintf(path,sizeof path,"/proc/%d/status",pid);
    size=read_proc(path,status,sizeof status-1);
    if(size<=0 || size==(ssize_t)sizeof status-1)return 0;
    status[size]=0;
    const char *parent=strstr(status,"\nPPid:\t");
    if(!parent)return 0;
    char *end=NULL;
    long value=strtol(parent+7,&end,10);
    return end!=parent+7 && (*end=='\n' || *end=='\r') && value==(long)getpid();
}

static int vudu_graphics_client(int pid)
{
    char path[64], environment[8192];
    snprintf(path,sizeof path,"/proc/%d/environ",pid);
    ssize_t size=read_proc(path,environment,sizeof environment);
    if(size<0 || size==(ssize_t)sizeof environment || (size && environment[size-1]))return 0;
    const char key[]="DFB_GRAPHICS_CLIENT=";
    for(size_t at=0;at<(size_t)size;){
        size_t length=strlen(environment+at);
        if(length>=sizeof key-1 && !memcmp(environment+at,key,sizeof key-1)){
            const char *value=environment+at+sizeof key-1;
            char *end=NULL;
            long client=strtol(value,&end,10);
            return end!=value && !*end && client==0x200f;
        }
        at+=length+1;
    }
    /* Original TvGfxProxy_Create defaults an absent override to0x200f. */
    return 1;
}

static int compositor_daemon_alive(void)
{
    char own_namespace[128];
    ssize_t own_size=readlink("/proc/self/ns/pid",own_namespace,sizeof own_namespace);
    if(own_size<=0 || own_size==(ssize_t)sizeof own_namespace)return 0;
    DIR *directory=opendir("/proc");
    if(!directory)return 0;
    int found=0;
    struct dirent *entry;
    while(!found && (entry=readdir(directory))){
        char *end=NULL;
        long pid=strtol(entry->d_name,&end,10);
        if(!pid || !end || *end || pid<0 || pid>0x7fffffffL)continue;
        char path[64], command[4096];
        snprintf(path,sizeof path,"/proc/%ld/cmdline",pid);
        ssize_t size=read_proc(path,command,sizeof command);
        found=size>0 && size<(ssize_t)sizeof command &&
              command_has(command,(size_t)size,"/tvbin/TvGraphicsCompositorDaemon");
        if(found){
            char candidate[128];
            snprintf(path,sizeof path,"/proc/%ld/ns/pid",pid);
            ssize_t length=readlink(path,candidate,sizeof candidate);
            found=length==own_size && !memcmp(candidate,own_namespace,(size_t)own_size);
        }
    }
    closedir(directory);
    return found;
}

static int observe_child_death(int descriptor)
{
    struct timespec now;
    if(clock_gettime(CLOCK_MONOTONIC,&now))return 0;
    int64_t deadline=(int64_t)now.tv_sec*1000000000LL+now.tv_nsec+2000000000LL;
    for(;;){
        if(clock_gettime(CLOCK_MONOTONIC,&now))return 0;
        int64_t remaining=deadline-((int64_t)now.tv_sec*1000000000LL+now.tv_nsec);
        int timeout=remaining<=0?0:(int)((remaining+999999)/1000000);
        struct pollfd waiting={descriptor,POLLIN,0};
        int result=poll(&waiting,1,timeout);
        if(result>0)return (waiting.revents&POLLIN)!=0;
        if(!result || errno!=EINTR || !timeout)return 0;
        /* SIGCHLD commonly interrupts exactly this poll. Retry with the
         * original monotonic deadline, including a final nonblocking check. */
    }
}

static int close_dead_vudu_graphics(void)
{
    /* This creates only a typed handle to the existing queue/semaphores.
     * NEVER OpenSession: close the departed client's existing session.
     * The original daemon frees that session's surface and clears its
     * exclusive lease only when that same session owns it. */
    uint32_t state[8]={0};
    shared_ctor(state);
    int ready=shared_initialize(state,0x200f);
    int closed=ready?shared_close(state):0; /* Original APIs return BOOL. */
    shared_dtor(state);
    return closed!=0;
}

static int vudu_exit_timeout(void *self)
{
    int result=original_vudu_timeout(self);
    int saved=errno;
    uintptr_t *app=self;
    void *host=(void *)app[3], *runner=(void *)app[4];
    if(app[0]==0x2db8470u && host && runner &&
       *(uintptr_t *)host==0x2db8510u &&
       ((void **)host)[27]==self && ((void **)host)[7]==self){
        int pid=runner_group_id(runner);
        if(owned_vudu_child(pid) && runner_group_id(runner)==pid &&
           runner_terminate && shared_ctor && shared_initialize && shared_close && shared_dtor && compositor_daemon_alive()){
            /* Pin the process before checking its identity again. A pidfd
             * cannot target a later process if the numeric PID is reused. */
            int descriptor=(int)syscall(SYS_pidfd_open,pid,0);
            int terminated=0, forced=0, dead=0, graphics_closed=0;
            if(descriptor>=0){
                if(owned_vudu_child(pid) && runner_group_id(runner)==pid && vudu_graphics_client(pid)){
                    /* Restore libtmk's original SIGTERM/Abort opportunity
                     * before forcing a client that still refuses to exit.
                     * This lets its native HPK cleanup run. */
                    terminated=runner_terminate(runner)==0;
                }
                if(terminated){
                    dead=observe_child_death(descriptor);
                    if(!dead && owned_vudu_child(pid) && runner_group_id(runner)==pid &&
                       vudu_graphics_client(pid) && compositor_daemon_alive()){
                        forced=syscall(SYS_pidfd_send_signal,descriptor,SIGKILL,NULL,0)==0;
                        if(forced)dead=observe_child_death(descriptor);
                    }
                }
                if(dead && compositor_daemon_alive())graphics_closed=close_dead_vudu_graphics();
                close(descriptor);
            }
            fprintf(stderr,"OPENTE3_VUDU_EXIT_TIMEOUT owned_child=1 pinned=%d terminated=%d forced=%d dead=%d graphics_closed=%d\n",descriptor>=0,terminated,forced,dead,graphics_closed);
        }
    }
    errno=saved;
    return result;
}

static void *abi_symbol(const char *module,const char *name,uintptr_t offset,const uint32_t words[4],uintptr_t *base)
{
    void *symbol=dlsym(RTLD_DEFAULT,name);
    Dl_info info;
    if(!symbol || !dladdr(symbol,&info) || !info.dli_fbase || !info.dli_fname ||
       strcmp(info.dli_fname,module) ||
       (uintptr_t)symbol!=(uintptr_t)info.dli_fbase+offset ||
       (*base && *base!=(uintptr_t)info.dli_fbase) || memcmp(symbol,words,16))return NULL;
    *base=(uintptr_t)info.dli_fbase;
    return symbol;
}

static int resolve_graphics_cleanup(void)
{
    static const uint32_t ctor_words[]={0xac80001c,0xac800008,0xac80000c,0xac800010};
    static const uint32_t init_words[]={0x3c1c0005,0x279cfe64,0x0399e021,0x27bdffb8};
    static const uint32_t close_words[]={0x3c1c0005,0x279cebfc,0x0399e021,0x27bdffa8};
    static const uint32_t dtor_words[]={0x3c1c0005,0x279c06dc,0x0399e021,0x27bdffd8};
    uintptr_t base=0;
    SharedCtor ctor=(SharedCtor)abi_symbol("/lib/libgfxcompositor.so","_ZN31TvGraphicsCompositorSharedStateC1Ev",0x18a2c,ctor_words,&base);
    SharedInitialize initialize=(SharedInitialize)abi_symbol("/lib/libgfxcompositor.so","_ZN31TvGraphicsCompositorSharedState10InitializeEj",0x193dc,init_words,&base);
    SharedClose close_session=(SharedClose)abi_symbol("/lib/libgfxcompositor.so","_ZN31TvGraphicsCompositorSharedState12CloseSessionEv",0x1a644,close_words,&base);
    SharedDtor dtor=(SharedDtor)abi_symbol("/lib/libgfxcompositor.so","_ZN31TvGraphicsCompositorSharedStateD1Ev",0x18b64,dtor_words,&base);
    if(!ctor || !initialize || !close_session || !dtor)return 0;
    shared_ctor=ctor;shared_initialize=initialize;shared_close=close_session;shared_dtor=dtor;
    return 1;
}

static int resolve_runner_termination(void)
{
    static const uint32_t words[]={0x3c1c0007,0x279cdbbc,0x0399e021,0x8f998fc4};
    uintptr_t base=0;
    runner_terminate=(RunnerTerminate)abi_symbol("/lib/libtmk.so",
        "_ZN20TmkThreadGroupRunner9TerminateEv",0x90cf4,words,&base);
    return runner_terminate!=NULL;
}

__attribute__((constructor)) static void install_vudu_lifecycle(void)
{
    if(!getenv("OPENTE3_LINUX_USER") || getenv("OPENTIVO_LIVE_INSTALLER"))return;
    char command[4096];
    ssize_t size=read_proc("/proc/self/cmdline",command,sizeof command);
    if(size<=0 || size==(ssize_t)sizeof command ||
       !command_has(command,(size_t)size,"/tvbin/VuduHost"))return;
    void *timeout=dlsym(RTLD_DEFAULT,"_ZN9TvVuduApp13OnExitTimeoutEv");
    void *app_vtable=dlsym(RTLD_DEFAULT,"_ZTV9TvVuduApp");
    void *host_vtable=dlsym(RTLD_DEFAULT,"_ZTV10TvVuduHost");
    void *exit_fn=dlsym(RTLD_DEFAULT,"_ZN10TvVuduHost20ProcessNavigatorExitEP18TvNavigatorExitTmk");
    RunnerGroupId group=(RunnerGroupId)dlsym(RTLD_DEFAULT,"_ZN20TmkThreadGroupRunner12GetOsGroupIdEv");
    uintptr_t *slot=(uintptr_t *)0x2db84d4u; /* App vtable+100. */
    if((uintptr_t)timeout!=0x1932f38u || (uintptr_t)app_vtable!=0x2db8468u ||
       (uintptr_t)host_vtable!=0x2db8508u || (uintptr_t)exit_fn!=0x1934fe4u ||
       !group || *slot!=(uintptr_t)timeout || !resolve_graphics_cleanup() || !resolve_runner_termination())return;
    long page=sysconf(_SC_PAGESIZE);
    if(page<=0 || mprotect((void *)((uintptr_t)slot&~((uintptr_t)page-1)),
                          (size_t)page,PROT_READ|PROT_WRITE))return;
    original_vudu_timeout=(VuduTimeout)timeout;
    runner_group_id=group;
    *slot=(uintptr_t)vudu_exit_timeout;
    fputs("OPENTE3_VUDU_LIFECYCLE timeout_hook=1\n",stderr);
}
