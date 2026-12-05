/* Namespace-local MIPS executable dispatch. No host binfmt registration. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/capability.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

static void fail(const char *what) { perror(what);exit(125); }

static void initialize(void)
{
    if(mount("binfmt_misc","/.opente3/binfmt","binfmt_misc",MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL))fail("private binfmt mount");
    /* Match big-endian ELF32, MIPS, ET_EXEC or ET_DYN. Ignore OSABI/padding. */
    const char rule[] = ":opente3-mips:M::"
        "\\x7fELF\\x01\\x02\\x01\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x02\\x00\\x08:"
        "\\xff\\xff\\xff\\xff\\xff\\xff\\xff\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\xff\\xfe\\xff\\xff:"
        "/.opente3/dispatch:P";
    int fd=open("/.opente3/binfmt/register",O_WRONLY|O_CLOEXEC);if(fd<0)fail("private register");
    if(write(fd,rule,sizeof(rule)-1)!=(ssize_t)(sizeof(rule)-1))fail("register MIPS dispatch");
    close(fd);
    struct __user_cap_header_struct header={_LINUX_CAPABILITY_VERSION_3,0};
    struct __user_cap_data_struct caps[2]={{0},{0}};
    if(getenv("OPENTE3_PRIVATE_NETWORK")){
        /* These capabilities apply only to this new network namespace. */
        caps[0].effective=caps[0].permitted=(1u<<CAP_NET_ADMIN)|(1u<<CAP_NET_RAW);
        struct timespec pause={0,10000000};int ready=0;
        for(int i=0;i<3000;i++){
            if(!access("/run/opente3-network-ready",F_OK)){ready=1;break;}
            nanosleep(&pause,NULL);
        }
        if(!ready){fputs("Private network setup timed out\n",stderr);exit(125);}
    }
    if(syscall(SYS_capset,&header,caps))fail("drop namespace capabilities");
    if(prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0))fail("no new privileges");
}

int main(int argc,char **argv)
{
    if(argc>=3 && !strcmp(argv[1],"--init")){
        initialize();execv(argv[2],argv+2);fail("execute firmware tool");
    }
    /* binfmt's P flag supplies executable path then the original argv[0]. */
    if(argc<3){fputs("MIPSdvr dispatch requires a firmware executable\n",stderr);return 125;}
    char **translated=calloc((size_t)argc+16,sizeof(char*));if(!translated)fail("dispatch argv");
    int n=0;translated[n++]="/.opente3/qemu-mips";
    translated[n++]="-L";translated[n++]="/";
    translated[n++]="-0";translated[n++]=argv[2];
    translated[n++]="-E";translated[n++]="LD_LIBRARY_PATH=/lib:/platform/lib";
    if(getenv("OPENTE3_LINUX_ADAPTER")){
        const char *libraries=getenv("OPENTE3_PRELOAD");
        char *preload=NULL;
        if(asprintf(&preload,"LD_PRELOAD=%s",libraries?libraries:"/.opente3/clock.so")<0)fail("preload argv");
        translated[n++]="-E";translated[n++]=preload;
    }
    if(getenv("OPENTE3_TRACE"))translated[n++]="-strace";
    translated[n++]=argv[1];
    for(int i=3;i<argc;i++)translated[n++]=argv[i];
    execv(translated[0],translated);fail("execute MIPS translator");
}
