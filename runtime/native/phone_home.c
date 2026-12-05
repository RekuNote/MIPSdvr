/* Settings > Network > "Connect to the TiVo Service now": a real check.
 *
 * tivoapp 20.7.4d: PhoneHome::PerformCallLocked (0x185fc28) runs
 * CallService::RunCall (0x186a5dc), TiVo's service call, and treats 0 as
 * "Service Call Success" (last-call status Succeeded, next call scheduled) and
 * anything else as a failure. TiVo's servers no longer exist.
 *
 * RunCall is replaced (GOT entries only, checked against the original
 * address) by a call to the local gateway's /control/connection-check
 * (tools/jellyfin_media.py: internet reachable and Jellyfin answering). The
 * firmware's own progress steps are shown with CallStatusReporter::
 * UpdateSubphase, and its own success/failure handling reports the result.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <netinet/in.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#define RUN_CALL 0x186a5dcu
#define GOT_START 0x2e21000u
#define GOT_SIZE 0x110f94u
#define STATUS_NETWORK_UNAVAILABLE 0x00280002u  /* firmware's own code */

typedef void (*subphase_fn)(const void *);
static subphase_fn update_subphase;
static const void *sp_prepare, *sp_dial, *sp_auth, *sp_download, *sp_cleanup;

static void step(const void *subphase)
{
    if(update_subphase && subphase)update_subphase(subphase);
}

static int gateway_check(void)
{
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if(fd < 0)return 0;
    struct timeval timeout = {20, 0};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
    struct sockaddr_in host;
    memset(&host, 0, sizeof host);
    host.sin_family = AF_INET;
    host.sin_port = htons(11408);
    host.sin_addr.s_addr = htonl(0x0a000202);  /* 10.0.2.2, the laptop */
    int ok = 0;
    if(!connect(fd, (struct sockaddr *)&host, sizeof host)){
        static const char request[] = "POST /control/connection-check HTTP/1.0\r\nContent-Length: 0\r\n\r\n";
        if(send(fd, request, sizeof request - 1, 0) == (ssize_t)(sizeof request - 1)){
            char reply[64];
            ssize_t count = recv(fd, reply, sizeof reply - 1, 0);
            if(count > 12){reply[count] = 0;ok = !strncmp(reply + 9, "200", 3);}
        }
    }
    close(fd);
    return ok;
}

static unsigned long run_call(void *service)
{
    (void)service;
    step(sp_prepare);
    step(sp_dial);
    step(sp_auth);
    int ok = gateway_check();
    if(ok)step(sp_download);
    step(sp_cleanup);
    fprintf(stderr, "OPENTE3_SERVICE_CALL ok=%d\n", ok);
    return ok ? 0 : STATUS_NETWORK_UNAVAILABLE;
}

__attribute__((constructor)) static void install_phone_home(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    void *run = dlsym(RTLD_DEFAULT, "_ZN11CallService7RunCallEv");
    if((uintptr_t)run != RUN_CALL)return;  /* only this tivoapp */
    update_subphase = (subphase_fn)dlsym(RTLD_DEFAULT, "_ZN18CallStatusReporter14UpdateSubphaseERKNS_8SubphaseE");
    sp_prepare = dlsym(RTLD_DEFAULT, "_ZN18CallStatusReporter15SP_PREPARE_CALLE");
    sp_dial = dlsym(RTLD_DEFAULT, "_ZN18CallStatusReporter7SP_DIALE");
    sp_auth = dlsym(RTLD_DEFAULT, "_ZN18CallStatusReporter13SP_START_AUTHE");
    sp_download = dlsym(RTLD_DEFAULT, "_ZN18CallStatusReporter11SP_DOWNLOADE");
    sp_cleanup = dlsym(RTLD_DEFAULT, "_ZN18CallStatusReporter10SP_CLEANUPE");
    long size = sysconf(_SC_PAGESIZE);
    uintptr_t first = GOT_START & ~((uintptr_t)size - 1);
    if(mprotect((void *)first, (GOT_START + GOT_SIZE) - first, PROT_READ | PROT_WRITE))return;
    unsigned slots = 0;
    for(uintptr_t *slot = (uintptr_t *)GOT_START; slot < (uintptr_t *)(GOT_START + GOT_SIZE); slot++)
        if(*slot == (uintptr_t)run){*slot = (uintptr_t)run_call;slots++;}
    fprintf(stderr, "OPENTE3_SERVICE_CALL_HOOK slots=%u\n", slots);
}
