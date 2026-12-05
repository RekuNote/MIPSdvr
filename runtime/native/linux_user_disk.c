/* Block-device metadata for the private FUSE-backed VHD partition files.
 * All data IO stays in the original HPK implementation and host filesystem.
 */
#define _GNU_SOURCE
#define _LARGEFILE64_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <linux/fs.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/uio.h>
#include <unistd.h>
#include "disk_writev_completion.h"

static void *symbol(const char *name)
{
    static void *library;
    if(!library)library=dlopen("/lib/libc.so.6",RTLD_LAZY);
    return library?dlsym(library,name):NULL;
}
static int disk_info(int fd,uint64_t *size,int *partition)
{
    if(!getenv("OPENTE3_VHD_STORAGE"))return 0;
    char proc[48],path[160];snprintf(proc,sizeof(proc),"/proc/self/fd/%d",fd);
    ssize_t length=readlink(proc,path,sizeof(path)-1);if(length<0)return 0;path[length]=0;
    if(strncmp(path,"/dev/sda",8))return 0;
    char *end;long part=path[8]?strtol(path+8,&end,10):0;
    if(path[8] && (*end || part<1 || part>14))return 0;
    int (*original)(int,int,struct stat64*)=symbol("__fxstat64");
    struct stat64 info;
    if(!original || original(1,fd,&info) || !S_ISREG(info.st_mode))return 0;
    *size=(uint64_t)info.st_size;*partition=(int)part;return 1;
}
/* Original HPK DiskIO64 holds its disk mutex, seeks once, and expects one
   writev to complete the whole vector. Our /dev/sda files are POSIX/FUSE files:
   short writes and EINTR require resuming only the unwritten suffix. Keep this
   adaptation at that exact original backend call, never stdout or sockets. */
static int hpk_disk_writev_caller(void *caller)
{
    if(access("/dev/nim0",F_OK))return 0;
    Dl_info location;
    if(!dladdr(caller,&location) || !location.dli_fname || !location.dli_fbase)return 0;
    const char *name=strrchr(location.dli_fname,'/');name=name?name+1:location.dli_fname;
    uintptr_t base=(uintptr_t)location.dli_fbase;
    if(strcmp(name,"libhpkhl.so") || (uintptr_t)caller-base!=0x2688c)return 0;
    const uint32_t *entry=(const uint32_t*)(base+0x267a8);
    return entry[0]==0x3c1c0014 && entry[1]==0x279cc498 &&
           *(const uint32_t*)(base+0x26884)==0x0320f809;
}
ssize_t writev(int fd,const struct iovec *iov,int count)
{
    const int incoming_errno=errno;
    typedef ssize_t (*Write)(int,const struct iovec*,int);
    Write once=(Write)symbol("writev");
    if(!once){errno=ENOSYS;return -1;}
    int partition;uint64_t size;
    if(!hpk_disk_writev_caller(__builtin_return_address(0)) || !disk_info(fd,&size,&partition)) {
        errno=incoming_errno;return once(fd,iov,count);
    }
    struct DiskWritevOutcome outcome;errno=incoming_errno;
    ssize_t result=disk_writev_complete(fd,iov,count,once,&outcome);
    const int result_errno=errno;
    static unsigned scope_observed;
    if(__atomic_fetch_add(&scope_observed,1,__ATOMIC_RELAXED)==0)
        fprintf(stderr,"OPENTE3_DISK_WRITEV_SCOPE backend=hpk2688c native_sda=1\n");
    if(outcome.calls && (outcome.first<0 || (size_t)outcome.first!=outcome.requested)) {
        static unsigned diagnostics;
        if(__atomic_fetch_add(&diagnostics,1,__ATOMIC_RELAXED)<32)
            fprintf(stderr,"OPENTE3_DISK_WRITEV partition=%d requested=%zu first=%zd first_errno=%d result=%zd errno=%d calls=%u shorts=%u interrupts=%u\n",
                partition,outcome.requested,outcome.first,outcome.first_errno,result,result_errno,
                outcome.calls,outcome.shorts,outcome.interrupts);
    }
    errno=result_errno;return result;
}
int __fxstat(int version,int fd,struct stat *info)
{
    int (*original)(int,int,struct stat*)=symbol("__fxstat");
    if(!original){errno=ENOSYS;return -1;}
    int result=original(version,fd,info),part;uint64_t size;
    if(!result && disk_info(fd,&size,&part)){
        info->st_mode=(info->st_mode&~S_IFMT)|S_IFBLK;info->st_rdev=makedev(8,part);info->st_size=0;
    }
    return result;
}
int fstat(int fd,struct stat *info){return __fxstat(1,fd,info);}
int __fxstat64(int version,int fd,struct stat64 *info)
{
    int (*original)(int,int,struct stat64*)=symbol("__fxstat64");
    if(!original){errno=ENOSYS;return -1;}
    int result=original(version,fd,info),part;uint64_t size;
    if(!result && disk_info(fd,&size,&part)){
        info->st_mode=(info->st_mode&~S_IFMT)|S_IFBLK;info->st_rdev=makedev(8,part);info->st_size=0;
    }
    return result;
}
int fstat64(int fd,struct stat64 *info){return __fxstat64(1,fd,info);}
/* Native tuner DVR: /dev/nimN are placeholder files bound by
 * tools/linux_translation.py. IDA libhpkhl 0x19ec4..0x1a3bc: requests 0/1
 * tune (four words: two parameters, modulation, one more), 2/3 signal/lock
 * booleans, 4/6 eight-byte and 5/7/8 four-byte status (the virtual NIM
 * reports 30 for 7/8). Tunes are published for the host stream feeder. */
static int nim_index(int fd)
{
    /* Tmk daemons lack the env; /dev/nim0 exists only with native tuners. */
    static int enabled=-1;
    if(enabled<0)enabled=getenv("OPENTE3_NATIVE_TUNERS")||!access("/dev/nim0",F_OK);
    if(!enabled)return -1;
    char proc[48],path[64];snprintf(proc,sizeof(proc),"/proc/self/fd/%d",fd);
    ssize_t length=readlink(proc,path,sizeof(path)-1);if(length<0)return -1;path[length]=0;
    if(strncmp(path,"/dev/nim",8))return -1;
    char *end;long index=strtol(path+8,&end,10);
    return *end||index<0||index>99?-1:(int)index;
}
static int nim_ioctl(int index,unsigned long request,void *argument)
{
    if(!argument)return 0;
    switch(request){
    case 0:case 1:{
        /* Request 1 (digital) carries the frequency deeper in the struct
           than request 0 (analog); tuner_feeder.py uses the largest word. */
        const int32_t *tune=argument;char name[32],line[192];
        snprintf(name,sizeof(name),"/run/opente3-nim%d",index);
        int length=snprintf(line,sizeof(line),"%lu %d %d %d %d %d %d %d %d %d %d %d %d\n",request,
            tune[0],tune[1],tune[2],tune[3],tune[4],tune[5],tune[6],tune[7],tune[8],tune[9],tune[10],tune[11]);
        FILE *file=fopen(name,"w");if(file){fwrite(line,1,(size_t)length,file);fclose(file);}
        fprintf(stderr,"OPENTE3_NIM_TUNE nim=%d %s",index,line);return 0;}
    case 2:case 3:*(int32_t*)argument=1;return 0;
    case 4:case 6:memset(argument,0,8);return 0;
    case 5:*(int32_t*)argument=0;return 0;
    case 7:case 8:*(int32_t*)argument=30;return 0;
    }
    fprintf(stderr,"OPENTE3_NIM_IOCTL nim=%d request=%#lx\n",index,request);return 0;
}
/* Clear native transport has no CableCard hardware. The original HPK
 * stream still requests its POD input mux before starting the recpump:
 * libhpkhl C8150/C8370 opens pod0 and submits ioctl0x22 {inputId,2}.
 * Emulate only that route control on our namespace-bound regular placeholder.
 * This supplies no CableCard, keys, decryption, entitlement or protected data.
 */
static int virtual_clear_pod_fd(int fd)
{
    const char *flag=getenv("OPENTE3_NATIVE_TUNERS");
    if(!(flag && !strcmp(flag,"1")) && access("/dev/nim0",F_OK))return 0;
    char proc[48],path[80];snprintf(proc,sizeof(proc),"/proc/self/fd/%d",fd);
    ssize_t length=readlink(proc,path,sizeof(path)-1);
    if(length<0 || (size_t)length>=sizeof(path)-1)return 0;
    path[length]=0;
    if(strcmp(path,"/dev/pod0"))return 0;
    int (*original)(int,int,struct stat64*)=symbol("__fxstat64");
    struct stat64 info;
    return original && !original(1,fd,&info) && S_ISREG(info.st_mode);
}
static int virtual_clear_pod_ioctl(unsigned long request,const void *argument)
{
    if(request!=0x22){errno=ENOTTY;return -1;}
    if(!argument){errno=EFAULT;return -1;}
    int32_t route[2];memcpy(route,argument,sizeof(route));
    /* Start selects mux2. Original STOP restores input-specific mux0,1,3,4.
       libhpkhl C6FEC/C6EF4 maps input numbers0..3 to IDs0..3; platform28
       uses inputID1/mux1, already covered by this exact clear-route contract. */
    static const int32_t stopped[4]={0,1,3,4};
    if(route[0]<0 || route[0]>=4 || (route[1]!=2 && route[1]!=stopped[route[0]])){
        errno=EINVAL;return -1;
    }
    return 0;
}
int ioctl(int fd,unsigned long request,...)
{
    va_list args;va_start(args,request);void *argument=va_arg(args,void*);va_end(args);
    const int incoming_errno=errno;
    if(virtual_clear_pod_fd(fd)){
        int result=virtual_clear_pod_ioctl(request,argument);
        if(!result)errno=incoming_errno;
        return result;
    }
    errno=incoming_errno;
    int part;uint64_t size;
    int nim=nim_index(fd);
    if(nim>=0)return nim_ioctl(nim,request,argument);
    if(disk_info(fd,&size,&part)){
        if(request==BLKGETSIZE){*(unsigned long*)argument=(unsigned long)(size/512);return 0;}
        if(request==BLKGETSIZE64){*(uint64_t*)argument=size;return 0;}
        if(request==BLKSSZGET){*(int*)argument=512;return 0;}
        if(request==BLKROGET){*(int*)argument=0;return 0;}
    }
    int (*original)(int,unsigned long,...)=symbol("ioctl");
    if(!original){errno=ENOSYS;return -1;}
    return original(fd,request,argument);
}
