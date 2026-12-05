/* The original Vudu PosixThread ignores pthread_create errors. Its explicit
 * SCHED_RR request fails with EPERM in the unprivileged native namespace.
 * Retry only that verified original call, with its own attributes unchanged
 * except scheduling policy/priority. All UI, entry points and results remain
 * the original implementation's. This is not a global pthread interposer. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

_Static_assert(sizeof(pthread_attr_t)==36,"Original GLIBC_2.2 MIPS o32 attributes");
_Static_assert(sizeof(pthread_t)==4,"Original MIPS o32 pthread handle");
typedef int (*CreateThread)(pthread_t *,const pthread_attr_t *,void *(*)(void *),void *);
typedef int (*SetPolicy)(pthread_attr_t *,int);
typedef int (*SetParameter)(pthread_attr_t *,const struct sched_param *);
static CreateThread vudu_create_thread;
static SetPolicy vudu_set_policy;
static SetParameter vudu_set_parameter;
static uintptr_t vudu_thread_base;

static int retry_scope(uintptr_t caller,pthread_t *output,const pthread_attr_t *attributes,
                       void *(*entry)(void *),void *argument)
{
    if(!vudu_thread_base || caller!=vudu_thread_base+0x27fd3c || !attributes || !argument ||
       (uintptr_t)argument%4 || (uintptr_t)output!=(uintptr_t)argument+12 ||
       (uintptr_t)entry!=vudu_thread_base+0x27fe38)return 0;
    const uint32_t *thread=argument;
    if(thread[0]!=vudu_thread_base+0x606070 || !thread[12] ||
       ((const unsigned char *)argument)[16] || thread[5] || thread[11]>3)return 0;
    uint32_t attr[9];
    memcpy(attr,attributes,sizeof attr);
    /* These fields are proved by the original GLIBC_2.2 initializer/setters,
     * libvudu's version binding and its exact PosixThread::start caller. */
    return attr[0]==5-thread[11] && attr[1]==SCHED_RR && (attr[2]&3)==3 &&
           attr[3]==4096 && attr[5]>=16384;
}

static int create_with_policy_retry(uintptr_t caller,pthread_t *output,const pthread_attr_t *attributes,
                                    void *(*entry)(void *),void *argument)
{
    int result=vudu_create_thread(output,attributes,entry,argument);
    int saved=errno;
    if(result==EPERM && retry_scope(caller,output,attributes,entry,argument)){
        pthread_attr_t ordinary;
        memcpy(&ordinary,attributes,36);
        struct sched_param scheduling={.sched_priority=0};
        if(!vudu_set_policy(&ordinary,SCHED_OTHER) && !vudu_set_parameter(&ordinary,&scheduling)){
            result=vudu_create_thread(output,&ordinary,entry,argument);
            saved=errno;
            fprintf(stderr,"OPENTE3_VUDU_THREAD policy_retry=1 first_result=%d result=%d\n",EPERM,result);
        }
        /* Never destroy the shallow copy: an affinity pointer, if present,
         * remains owned by the caller's original attribute object. */
    }
    errno=saved;
    return result;
}

static int vudu_pthread_create(pthread_t *output,const pthread_attr_t *attributes,
                               void *(*entry)(void *),void *argument)
{
    return create_with_policy_retry((uintptr_t)__builtin_return_address(0),output,attributes,entry,argument);
}

static void *thread_abi_symbol(void *handle,const char *module,const char *name,uintptr_t offset,
                               const uint32_t words[4],uintptr_t *base)
{
    void *symbol=dlsym(handle,name);
    Dl_info info;
    if(!symbol || !dladdr(symbol,&info) || !info.dli_fbase || !info.dli_fname ||
       strcmp(info.dli_fname,module) || (uintptr_t)symbol!=(uintptr_t)info.dli_fbase+offset ||
       (*base && *base!=(uintptr_t)info.dli_fbase) || memcmp(symbol,words,16))return NULL;
    *base=(uintptr_t)info.dli_fbase;
    return symbol;
}

static int thread_got_target(uintptr_t value,uintptr_t resolved,uintptr_t base,
                             uintptr_t stub,const uint32_t words[4])
{
    return (resolved && value==resolved) ||
           (value==base+stub && !memcmp((void *)(base+stub),words,16));
}

static CreateThread thread_create_binding(uintptr_t value,uintptr_t compatibility,
                                           uintptr_t base,uintptr_t pthread_base)
{
    static const uint32_t modern_words[]={0x3c1c0006,0x279c8c30,0x0399e021,0x27bdffb0};
    static const uint32_t compat_words[]={0x3c1c0005,0x279c7fd8,0x0399e021,0x27bdffb0};
    static const uint32_t stub_words[]={0x8f998010,0x03e07821,0x0320f809,0x241826ce};
    if(!pthread_base || memcmp((void *)(pthread_base+0x5400),modern_words,16) ||
       memcmp((void *)(pthread_base+0x6058),compat_words,16))return NULL;
    if(value==pthread_base+0x5400 || value==pthread_base+0x6058)return (CreateThread)value;
    /* The original unversioned Vudu import resolves to GLIBC_2.0 on this
     * loader, as verified in the real client. Its exact unversioned import
     * metadata and the explicitly versioned compatibility symbol are also
     * authenticated before this selector is called.
     * Keep that compatibility wrapper: it intentionally converts only the
     * old scheduling fields and supplies its own default stack/guard.
     * An unresolved slot must never silently choose the newer 5400 ABI. */
    if(base && compatibility==pthread_base+0x6058 &&
       thread_got_target(value,0,base,0x3c4c00,stub_words))return (CreateThread)compatibility;
    return NULL;
}

static int original_vudu_command(void)
{
    char command[4096];
    int fd=open("/proc/self/cmdline",O_RDONLY|O_CLOEXEC);
    if(fd<0)return 0;
    ssize_t size=read(fd,command,sizeof command);
    close(fd);
    if(size<=0 || size==(ssize_t)sizeof command || command[size-1])return 0;
    const char wanted[]="/tvbin/vudu/bin/vudu";
    for(size_t at=0;at<(size_t)size;){
        size_t length=strlen(command+at);
        if(length==sizeof wanted-1 && !memcmp(command+at,wanted,length))return 1;
        at+=length+1;
    }
    return 0;
}

__attribute__((constructor)) static void install_vudu_thread_policy(void)
{
    if(!getenv("OPENTE3_LINUX_USER") || getenv("OPENTIVO_LIVE_INSTALLER") || !original_vudu_command())return;
    static const uint32_t start_words[]={0x3c1c0039,0x279c1954,0x0399e021,0x27bdffa0};
    static const uint32_t entry_words[]={0x3c1c0039,0x279c1728,0x0399e021,0x27bdffc0};
    static const uint32_t init_words[]={0x3c1c0005,0x279c6990,0x0399e021,0x27bdffe0};
    static const uint32_t policy_words[]={0x2ca20003,0x10400007,0x00000000,0x8c820008};
    static const uint32_t parameter_words[]={0x8c820008,0x8ca30000,0x34420020,0xac820008};
    static const uint32_t init_stub[]={0x8f998010,0x03e07821,0x0320f809,0x241812e1};
    static const uint32_t create_import_words[]={0x0004dbeb,0x003c4c00,0,0x12000000};
    static const uint32_t caller_words[]={0x8f990614,0x8f86d0e4,0x02002821,0x0320f809,0x2644000c,0x8fbc0010};
    const char *library="/tvbin/vudu/bin/libvudu.so";
    uintptr_t base=0,pthread_base=0;
    void *start=thread_abi_symbol(RTLD_DEFAULT,library,"_ZN4Vapi11PosixThread5startEv",0x27fc0c,start_words,&base);
    void *entry=thread_abi_symbol(RTLD_DEFAULT,library,"_ZN4Vapi11PosixThread5entryEPv",0x27fe38,entry_words,&base);
    if(!start || !entry)return;
    void *module=dlopen("/lib/libpthread.so.0",RTLD_LAZY|RTLD_NOLOAD);
    if(!module)return;
    SetPolicy policy=(SetPolicy)thread_abi_symbol(module,"/lib/libpthread.so.0","pthread_attr_setschedpolicy",0x7820,policy_words,&pthread_base);
    SetParameter parameter=(SetParameter)thread_abi_symbol(module,"/lib/libpthread.so.0","pthread_attr_setschedparam",0x77f0,parameter_words,&pthread_base);
    uintptr_t compatibility=(uintptr_t)dlvsym(module,"pthread_create","GLIBC_2.0");
    dlclose(module);
    if(!start || !entry || !policy || !parameter ||
       memcmp((void *)(base+0x27fd28),caller_words,sizeof caller_words) ||
       memcmp((void *)(base+0x39424),create_import_words,sizeof create_import_words) ||
       *(const uint16_t *)(base+0xc3100)!=0)return;
    /* The versioned initializer import is GLIBC_2.2/36 bytes. An unversioned
     * dlsym may select its older 20-byte compatibility symbol; authenticate
     * the initializer's real GOT binding instead. */
    void *initialize=(void *)(pthread_base+0x76a0);
    if(memcmp(initialize,init_words,16))return;
    uintptr_t *slot=(uintptr_t *)(base+0x611b74);
    uintptr_t initializer=*(uintptr_t *)(base+0x60cbc0);
    CreateThread create=thread_create_binding(*slot,compatibility,base,pthread_base);
    if(!create || !thread_got_target(initializer,(uintptr_t)initialize,base,0x3c5fe0,init_stub))return;
    long page=sysconf(_SC_PAGESIZE);
    if(page<=0 || mprotect((void *)((uintptr_t)slot&~((uintptr_t)page-1)),(size_t)page,PROT_READ|PROT_WRITE))return;
    vudu_create_thread=create;vudu_set_policy=policy;vudu_set_parameter=parameter;vudu_thread_base=base;
    *slot=(uintptr_t)vudu_pthread_create;
    fprintf(stderr,"OPENTE3_VUDU_THREAD scoped_hook=1 create_abi=%lx\n",(unsigned long)((uintptr_t)create-pthread_base));
}
