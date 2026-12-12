/* Record the first translated HD UI fault before the original firmware's
 * recursive reboot handler obscures its PC. Never alter the saved context,
 * signal mask, recovery policy or normal UI path. */
#define _GNU_SOURCE
#include <stdint.h>
#include <signal.h>
#include <unistd.h>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#ifdef __mips__
#include <ucontext.h>
static struct sigaction fault_previous;
static volatile sig_atomic_t fault_reported;
static char *fault_hex(char *out,uint32_t value)
{
    static const char digits[]="0123456789abcdef";
    *out++='0';*out++='x';
    for(int shift=28;shift>=0;shift-=4)*out++=digits[(value>>shift)&15];
    return out;
}
static void fault_handler(int number,siginfo_t *info,void *saved)
{
    if(!fault_reported && saved) {
        fault_reported=1;
        ucontext_t *context=saved;
        char text[1536],*out=text;
        const char *prefix="OPENTE3_TCDUI_FIRST_FAULT pc=";
        while(*prefix)*out++=*prefix++;
        out=fault_hex(out,(uint32_t)context->uc_mcontext.pc);
        prefix=" address=";while(*prefix)*out++=*prefix++;
        out=fault_hex(out,(uint32_t)(uintptr_t)(info?info->si_addr:NULL));
        for(unsigned reg=0;reg<32;reg++) {
            *out++=' ';*out++='r';*out++=(char)('0'+reg/10);*out++=(char)('0'+reg%10);*out++='=';
            out=fault_hex(out,(uint32_t)context->uc_mcontext.gregs[reg]);
        }
        /* For the original libc copy frame, preserve its caller before the
         * firmware fault handler overwrites the stack. Never print stack
         * strings or arbitrary data: only the one return slot and values
         * inside the original tcdui executable's code range. */
        uint32_t sp=(uint32_t)context->uc_mcontext.gregs[29];
        if(sp>=0x2b000000u && sp<0x2c000000u && !(sp&3u) && (sp&4095u)<4096u-128u) {
            const uint32_t *stack=(const uint32_t *)(uintptr_t)sp;
            prefix=" caller28=";while(*prefix)*out++=*prefix++;
            out=fault_hex(out,stack[10]);
            for(unsigned word=0;word<32;word++)if(stack[word]>=0x6a2550u && stack[word]<0x3443d30u) {
                *out++=' ';*out++='s';*out++=(char)('0'+word/10);*out++=(char)('0'+word%10);*out++='=';
                out=fault_hex(out,stack[word]);
            }
        }
        *out++='\n';
        /* Only async-signal-safe output; no allocation, stdio or symbol lookup. */
        (void)write(STDERR_FILENO,text,(size_t)(out-text));
    }
    if(fault_previous.sa_flags&SA_SIGINFO) {
        fault_previous.sa_sigaction(number,info,saved);return;
    }
    fault_previous.sa_handler(number);
}
static void *fault_monitor(void *unused)
{
    (void)unused;
    for(unsigned round=0;;round++) {
        if(round<400)usleep(5000);else sleep(10);
        struct sigaction current;
        if(sigaction(SIGSEGV,NULL,&current) || current.sa_handler==SIG_DFL ||
           current.sa_handler==SIG_IGN || current.sa_sigaction==fault_handler)continue;
        fault_previous=current;
        struct sigaction wrapped=current;
        wrapped.sa_sigaction=fault_handler;wrapped.sa_flags|=SA_SIGINFO;
        if(!sigaction(SIGSEGV,&wrapped,NULL))
            fprintf(stderr,"OPENTE3_TCDUI_FAULT_TRACE_READY\n");
    }
    return NULL;
}
__attribute__((constructor)) static void install_fault_trace(void)
{
    /* This shared adapter also loads in unrelated firmware processes. */
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core4trio14TrioObject_obj11deserializeE6Stringi")!=0x251ea50u ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6shared4util11MdoUtil_obj23getImageInfosFromImagesE5ArrayI7DynamicE")!=0x20f2014u)return;
    typedef int (*Create)(unsigned long *,const void *,void *(*)(void *),void *);
    Create create=(Create)dlsym(RTLD_DEFAULT,"pthread_create");unsigned long thread;
    if(create)create(&thread,NULL,fault_monitor,NULL);
}
#endif
