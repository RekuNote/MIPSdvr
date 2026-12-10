#define _GNU_SOURCE
#include <assert.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/types.h>
#include <unistd.h>
static void *fixture_dlopen(const char *,int);
/* Rename exported interposers so the sanitizer's own libc calls keep using
   libc. Tests below invoke the actual adapter ioctl/guard bodies explicitly.
   Only its firmware-specific libc pathname is mapped to this host's soname. */
#define dlopen fixture_dlopen
#define ioctl adapter_ioctl
#define writev adapter_writev
#define fstat adapter_fstat
#define fstat64 adapter_fstat64
#define __fxstat adapter_fxstat
#define __fxstat64 adapter_fxstat64
#ifndef OPENTE3_TEST_NATIVE_DISK_SOURCE
#define OPENTE3_TEST_NATIVE_DISK_SOURCE "linux_user_disk.c"
#endif
#include OPENTE3_TEST_NATIVE_DISK_SOURCE
#undef dlopen
#undef ioctl
#undef writev
#undef fstat
#undef fstat64
#undef __fxstat
#undef __fxstat64
static void *fixture_dlopen(const char *path,int flags)
{
    assert(!strcmp(path,"/lib/libc.so.6"));return dlopen("libc.so.6",flags);
}
static void file(const char *path)
{
    int fd=open(path,O_WRONLY|O_CREAT|O_EXCL,0666);assert(fd>=0);assert(!close(fd));
}
static void fail_ioctl(int fd,unsigned long request,void *argument,int expected)
{
    errno=0;assert(adapter_ioctl(fd,request,argument)==-1);assert(errno==expected);
}
int main(void)
{
    /* Isolate here as well as in the test runner: a direct invocation must
       never mount over the host's /dev or propagate mounts back to it. */
    assert(!unshare(CLONE_NEWNS));
    assert(!mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL));
    assert(!mount("tmpfs","/dev","tmpfs",MS_NOSUID,"mode=0755,size=1m"));
    file("/dev/pod0");file("/dev/pod1");file("/dev/nim0");
    char backing_folder[]="/tmp/opente3-pod-binding-XXXXXX";assert(mkdtemp(backing_folder));
    char backing[128];snprintf(backing,sizeof(backing),"%s/pod-route-device",backing_folder);file(backing);
    assert(!mount(backing,"/dev/pod0",NULL,MS_BIND,NULL));
    assert(!setenv("OPENTE3_NATIVE_TUNERS","1",1));
    int pod=open("/dev/pod0",O_RDWR),pod1=open("/dev/pod1",O_RDWR);assert(pod>=0 && pod1>=0);
    assert(virtual_clear_pod_fd(pod));assert(!virtual_clear_pod_fd(pod1));
    int32_t route[2];
    for(int input=0;input<4;++input){
        route[0]=input;route[1]=2;int32_t before[2];memcpy(before,route,sizeof(route));
        errno=EDOM;assert(adapter_ioctl(pod,0x22,route)==0);assert(errno==EDOM);
        assert(!memcmp(route,before,sizeof(route)));
    }
    const int stops[4]={0,1,3,4};
    for(int input=0;input<4;++input){route[0]=input;route[1]=stops[input];assert(!adapter_ioctl(pod,0x22,route));}
    route[0]=-1;route[1]=2;fail_ioctl(pod,0x22,route,EINVAL);
    route[0]=4;fail_ioctl(pod,0x22,route,EINVAL);
    route[0]=0;route[1]=4;fail_ioctl(pod,0x22,route,EINVAL);
    route[0]=1;route[1]=0;fail_ioctl(pod,0x22,route,EINVAL);
    route[0]=2;route[1]=5;fail_ioctl(pod,0x22,route,EINVAL);
    fail_ioctl(pod,0x22,NULL,EFAULT);fail_ioctl(pod,0x23,route,ENOTTY);
    route[0]=0;route[1]=2;fail_ioctl(pod1,0x22,route,ENOTTY);
    char folder[]="/tmp/opente3-pod-negative-XXXXXX";assert(mkdtemp(folder));
    char ordinary[128];snprintf(ordinary,sizeof(ordinary),"%s/pod0",folder);file(ordinary);
    int outside=open(ordinary,O_RDWR);assert(outside>=0);assert(!virtual_clear_pod_fd(outside));
    fail_ioctl(outside,0x22,route,ENOTTY);assert(!close(outside));assert(!unlink(ordinary));assert(!rmdir(folder));
    assert(!unlink("/dev/nim0"));assert(!setenv("OPENTE3_NATIVE_TUNERS","0",1));
    assert(!virtual_clear_pod_fd(pod));fail_ioctl(pod,0x22,route,ENOTTY);
    assert(!unsetenv("OPENTE3_NATIVE_TUNERS"));assert(!virtual_clear_pod_fd(pod));
    file("/dev/nim0");assert(virtual_clear_pod_fd(pod));assert(!adapter_ioctl(pod,0x22,route));
    assert(!umount2("/dev/pod0",MNT_DETACH));assert(!unlink(backing));
    assert(!unlink("/dev/pod0"));assert(!virtual_clear_pod_fd(pod));fail_ioctl(pod,0x22,route,ENOTTY);
    assert(!close(pod));assert(!close(pod1));
    assert(!rmdir(backing_folder));
    /* A real character node with the same pathname is never virtualized. */
    assert(!mknod("/dev/pod0",S_IFCHR|0600,makedev(1,3)));
    int physical=open("/dev/pod0",O_RDWR);assert(physical>=0);assert(!virtual_clear_pod_fd(physical));
    fail_ioctl(physical,0x22,route,ENOTTY);assert(!close(physical));
    puts("virtual clear POD: 13 groups PASS; real private fd paths, no firmware or device service");
    return 0;
}
