/* Capture completed DirectFB draws and original Silicon graphics updates.
 * Observe the producer's Update even when the surface mapping is unchanged.
 * Do not query HPK or allocate surfaces from a compositor callback.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <arpa/inet.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
#include <pthread.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <errno.h>
#include "nexus_heap.h"
#include "nexus_present_diag.h"

extern uint32_t NEXUS_AddrToOffset(void *);
extern void *NEXUS_OffsetToCachedAddr(uint32_t);

/* Diagnostics do not alter the publication policy. Counters are always kept;
 * the guest marker enables at most 512 log lines per enable epoch. Check it
 * at most once a second across all compositor threads, without HPK calls.
 */
static uint32_t diagnostic_counts[OTV_PRESENT_EVENT_COUNT];
static uint32_t diagnostic_second, diagnostic_enabled, diagnostic_used, diagnostic_epoch;
void opente3_present_diagnostic(unsigned int event, uint32_t a, uint32_t b,
                                uint32_t c, uint32_t d)
{
    static const char *const names[OTV_PRESENT_EVENT_COUNT] = {
        "wrapper-enter", "wrapper-return", "compositor-enter", "mode-skip",
        "canvas-skip", "commit-eligible", "commit-lock-drop", "work-lock-drop",
        "commit-retry-skip", "work-retry-skip", "invalid", "socket-fail",
        "connect-fail", "guard-fail", "send-fail", "recv-fail", "ack-mismatch",
        "commit-ack", "work-ack"
    };
    if(event>=OTV_PRESENT_EVENT_COUNT)return;
    const int observed_errno=errno;
    uint32_t count=__atomic_add_fetch(&diagnostic_counts[event],1,__ATOMIC_RELAXED);
    struct timespec now;
    if(clock_gettime(CLOCK_MONOTONIC,&now))goto done;
    uint32_t second=(uint32_t)now.tv_sec, previous=__atomic_load_n(&diagnostic_second,__ATOMIC_RELAXED);
    int enabled_now=0;
    if(second!=previous && __atomic_compare_exchange_n(&diagnostic_second,&previous,second,0,
                                                      __ATOMIC_RELAXED,__ATOMIC_RELAXED)) {
        uint32_t enabled=access("/etc/opente3-present-diagnostic",F_OK)==0;
        if(enabled && !__atomic_load_n(&diagnostic_enabled,__ATOMIC_ACQUIRE)) {
            __atomic_store_n(&diagnostic_used,0,__ATOMIC_RELAXED);
            __atomic_add_fetch(&diagnostic_epoch,1,__ATOMIC_RELAXED);
            enabled_now=1;
        }
        __atomic_store_n(&diagnostic_enabled,enabled,__ATOMIC_RELEASE);
    }
    if(!__atomic_load_n(&diagnostic_enabled,__ATOMIC_ACQUIRE))goto done;
    /* The adjacent eligibility/ACK row includes wrapper counters. Thin only
       routine rows; every refusal/error and every completed ACK is recorded. */
    if(!enabled_now && (event==OTV_PRESENT_WRAPPER_ENTER || event==OTV_PRESENT_WRAPPER_RETURN ||
                       event==OTV_PRESENT_COMPOSITOR_ENTER || event==OTV_PRESENT_WORK_ACK) &&
       (count&63)!=1)goto done;
    uint32_t used=__atomic_fetch_add(&diagnostic_used,1,__ATOMIC_RELAXED);
    if(used>=512)goto done;
    char line[768];
    int length=snprintf(line,sizeof(line),
            "OPENTE3_PRESENT_DIAG pid=%u epoch=%u event=%s a=%u b=%u c=%u d=%u counts=",
            (unsigned)getpid(),__atomic_load_n(&diagnostic_epoch,__ATOMIC_RELAXED),names[event],a,b,c,d);
    if(length<0 || (unsigned)length>=sizeof(line)-1)goto done;
    for(unsigned int i=0;i<OTV_PRESENT_EVENT_COUNT;i++) {
        int added=snprintf(line+length,sizeof(line)-(unsigned)length,"%s%u",i?",":"",
                          __atomic_load_n(&diagnostic_counts[i],__ATOMIC_RELAXED));
        if(added<0 || (unsigned)added>=sizeof(line)-(unsigned)length-1)goto done;
        length+=added;
    }
    line[length++]='\n';
    fwrite(line,1,(unsigned)length,stderr);
done:
    errno=observed_errno;
}


static void *driver_symbol(const char *name)
{
    void *symbol = dlsym(RTLD_NEXT, name);
    if (!symbol) {
        void *driver = dlopen("/lib/directfb-1.4-5-pure/systems/libdirectfb_tivogfx.so", RTLD_LAZY | RTLD_NOLOAD);
        if (driver) symbol = dlsym(driver, name);
    }
    return symbol;
}
static void publish_pixels(uint32_t offset, uint32_t pitch, uint32_t width, uint32_t height, uint32_t boundary)
{
    const int observed_errno=errno;
    static int connection = -1;
    static uint32_t sequence;
    static time_t retry_after;
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    /* A failed intermediate cache flush must not suppress a later original
       completed draw: a static page may never request another repaint. */
    if (!boundary && now.tv_sec < retry_after) {
        opente3_present_diagnostic(OTV_PRESENT_WORK_RETRY_SKIP,
                                  boundary,(uint32_t)now.tv_sec,(uint32_t)retry_after,sequence);
        goto done;
    }
    if (!offset || (uint64_t)offset + (uint64_t)pitch * height > OPENTE3_NEXUS_HEAP_SIZE) {
        opente3_present_diagnostic(OTV_PRESENT_INVALID,boundary,offset,pitch,height);
        goto done;
    }
    if (connection < 0) {
        connection = socket(AF_INET, SOCK_DGRAM, 0);
        if (connection < 0) {
            opente3_present_diagnostic(OTV_PRESENT_SOCKET_FAIL,boundary,(uint32_t)errno,sequence,0);
            goto done;
        }
        /* A busy two-core host can need several hundred milliseconds. */
        struct timeval timeout = {0, 500000};
        setsockopt(connection, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
        setsockopt(connection, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout));
        struct sockaddr_in host = {.sin_family=AF_INET, .sin_port=htons(11404)};
        inet_pton(AF_INET, "10.0.2.2", &host.sin_addr);
        if (connect(connection, (struct sockaddr *)&host, sizeof(host))) {
            opente3_present_diagnostic(OTV_PRESENT_CONNECT_FAIL,boundary,(uint32_t)errno,sequence,0);
            close(connection); connection = -1; retry_after = now.tv_sec + 1;
            goto done;
        }
    }
    uint32_t packet[] = {UINT32_C(0x4f544650), ++sequence, offset, pitch, width, height, (uint32_t)getpid(), boundary};
    /* The host checks this guard before and after its RAM read. If the
       network times out and drawing resumes, it must discard that read. */
    uint32_t *guard = NEXUS_OffsetToCachedAddr(86356);
    if (!guard) {
        opente3_present_diagnostic(OTV_PRESENT_GUARD_FAIL,boundary,sequence,0,0);
        goto done;
    }
    guard[0] = UINT32_C(0x4f545048);
    for (unsigned int i = 1; i < 7; ++i) guard[i] = packet[i];
    __atomic_store_n(&guard[7], 1, __ATOMIC_RELEASE);
    for (unsigned int i = 0; i < sizeof(packet) / 4; ++i) packet[i] = htonl(packet[i]);
    uint32_t ack[2]={0,0};
    struct timespec wire_started;
    clock_gettime(CLOCK_MONOTONIC,&wire_started);
    ssize_t sent=send(connection,packet,sizeof(packet),0);
    int send_error=errno;
    ssize_t received=sent==(ssize_t)sizeof(packet)?recv(connection,ack,sizeof(ack),0):-1;
    int receive_error=errno;
    const int accepted = sent == (ssize_t)sizeof(packet) && received == (ssize_t)sizeof(ack) &&
        ntohl(ack[0]) == UINT32_C(0x4f54414b) && ntohl(ack[1]) == sequence;
    __atomic_store_n(&guard[7], 0, __ATOMIC_RELEASE);
    struct timespec ended;
    clock_gettime(CLOCK_MONOTONIC,&ended);
    uint32_t elapsed_us=(uint32_t)((ended.tv_sec-wire_started.tv_sec)*1000000+
                                  (ended.tv_nsec-wire_started.tv_nsec)/1000);
    if(sent!=(ssize_t)sizeof(packet))
        opente3_present_diagnostic(OTV_PRESENT_SEND_FAIL,boundary,sequence,elapsed_us,(uint32_t)send_error);
    else if(received!=(ssize_t)sizeof(ack))
        opente3_present_diagnostic(OTV_PRESENT_RECV_FAIL,boundary,sequence,elapsed_us,(uint32_t)receive_error);
    else if(!accepted)
        opente3_present_diagnostic(OTV_PRESENT_ACK_MISMATCH,boundary,sequence,ntohl(ack[0]),ntohl(ack[1]));
    else
        opente3_present_diagnostic(boundary?OTV_PRESENT_COMMIT_ACK:OTV_PRESENT_WORK_ACK,
                                  boundary,sequence,elapsed_us,0);
    if (accepted)
        goto done;
    close(connection); connection = -1;
    retry_after = now.tv_sec + 1;
done:
    errno=observed_errno;
}

static void present_pixels(uint32_t offset, uint32_t pitch, uint32_t width, uint32_t height, uint32_t boundary)
{
    const int observed_errno=errno;
    static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
    static uint32_t pending_commits;
    if (boundary) {
        /* Completed original draws take priority over best-effort cache work.
           The lock holder's send/receive waits are bounded above. */
        __atomic_add_fetch(&pending_commits,1,__ATOMIC_ACQ_REL);
        int result=pthread_mutex_lock(&lock);
        __atomic_sub_fetch(&pending_commits,1,__ATOMIC_ACQ_REL);
        if(result) {
            opente3_present_diagnostic(OTV_PRESENT_COMMIT_LOCK_DROP,boundary,offset,pitch,(uint32_t)result);
            goto done;
        }
    } else if (__atomic_load_n(&pending_commits,__ATOMIC_ACQUIRE) || pthread_mutex_trylock(&lock)) {
        opente3_present_diagnostic(OTV_PRESENT_WORK_LOCK_DROP,boundary,offset,pitch,(width<<16)|height);
        goto done;
    }
    publish_pixels(offset, pitch, width, height, boundary);
    pthread_mutex_unlock(&lock);
done:
    errno=observed_errno;
}

void opente3_present_pixels(uint32_t offset, uint32_t pitch, uint32_t width, uint32_t height)
{
    present_pixels(offset,pitch,width,height,0);
}

void opente3_present_commit_pixels(uint32_t offset, uint32_t pitch, uint32_t width, uint32_t height)
{
    present_pixels(offset,pitch,width,height,1);
}

void opente3_present_classic_commit_pixels(uint32_t offset, uint32_t pitch, uint32_t width, uint32_t height)
{
    present_pixels(offset,pitch,width,height,2);
}

/* Original classic SD Display does not pass through SiHpkGraphicsV2::Update.
 * Observe its completion and read the canonical Nexus canvas already selected
 * by the original compositor's software blits. OsdPixmapHpk::surfaceS can be
 * a different backbuffer; querying/locking it here both selects stale pixels
 * and changes the original pixmap lifetime. No HPK calls belong in this
 * observer, and it never changes the compositor's chosen root.
 */
static int (*original_classic_display)(void *);
extern int opente3_present_classic_canvas(void);
static int classic_display_complete(void *self)
{
    int result=original_classic_display(self);
    const int native_errno=errno;
    int submitted=opente3_present_classic_canvas();
    static unsigned traced;
    if(traced++<8)fprintf(stderr,"OPENTE3_CLASSIC_DISPLAY_COMPLETE canonical=%d\n",submitted);
    errno=native_errno;
    return result;
}

__attribute__((constructor)) static void observe_classic_display(void)
{
    const int observed_errno=errno;
    if(!getenv("OPENTE3_LINUX_USER"))goto done;
    void *display=dlsym(RTLD_DEFAULT,"_ZN11MwOsdScreen7DisplayEv");
    void *surface=dlsym(RTLD_DEFAULT,"_ZN12OsdPixmapHpk8surfaceSE");
    if((uintptr_t)display!=0x1a3e11c || (uintptr_t)surface!=0x486d3e4)goto done;
    uintptr_t slots[]={0x2e7faf4,0x2f02058};
    for(unsigned i=0;i<2;i++)if(*(uintptr_t *)slots[i]!=(uintptr_t)display)goto done;
    original_classic_display=display;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    unsigned patched=0;
    for(unsigned i=0;i<2;i++)
        if(!mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE)) {
            *(uintptr_t *)slots[i]=(uintptr_t)classic_display_complete;patched++;
        }
    fprintf(stderr,"OPENTE3_CLASSIC_DISPLAY_BOUNDARY_READY slots=%u\n",patched);
done:
    errno=observed_errno;
}

static void (*original_silicon_update)(void*,const void*);
static void silicon_update(void *self,const void *point)
{
    const int incoming_errno=errno;
    opente3_present_diagnostic(OTV_PRESENT_WRAPPER_ENTER,(uint32_t)(uintptr_t)self,0,0,0);
    errno=incoming_errno;
    original_silicon_update(self,point);
    const int native_errno=errno;
    opente3_present_diagnostic(OTV_PRESENT_WRAPPER_RETURN,(uint32_t)(uintptr_t)self,0,0,0);
    extern void opente3_present_compositor_commit(void);
    opente3_present_compositor_commit();
    errno=native_errno;
}

__attribute__((constructor)) static void observe_silicon_update(void)
{
    const int observed_errno=errno;
    if(!getenv("OPENTE3_SILICON_PRESENT"))goto done;
    uintptr_t *table=dlsym(RTLD_DEFAULT,"_ZTV15SiHpkGraphicsV2");
    void *method=dlsym(RTLD_DEFAULT,"_ZN15SiHpkGraphicsV26UpdateERK5Point");
    /* IDA 9.1: original Update() 0x249e974 dispatches this method at
       vtable+96. Update(Point) 0x249e3a8 may skip SetSurfaceMappings for
       an unchanged mapping; the caller still completed its CPU draw. */
    if(!table || (uintptr_t)method!=0x249e3a8 || table[2+96/4]!=(uintptr_t)method)goto done;
    uintptr_t page=(uintptr_t)(table+2+96/4)&~((uintptr_t)sysconf(_SC_PAGESIZE)-1);
    if(mprotect((void*)page,sysconf(_SC_PAGESIZE),PROT_READ|PROT_WRITE))goto done;
    original_silicon_update=method;
    table[2+96/4]=(uintptr_t)silicon_update;
    fprintf(stderr,"OPENTE3_SILICON_UPDATE_BOUNDARY_READY pid=%d\n",getpid());
done:
    errno=observed_errno;
}

static int suspended;

static void set_mode(unsigned int hd)
{
    uint32_t *mode = NEXUS_OffsetToCachedAddr(86388);
    if (!mode) return;
    if (!hd) {
        /* Encore can suspend after SiHost has already selected its canvas.
         * Clearing that completed handover enables the 480-line checkpoint
         * fallback and hides the original HD Guide/miniguide. Only release
         * Encore's ownership; never erase a compositor's newer selection.
         */
        uint32_t previous=__atomic_load_n(mode,__ATOMIC_ACQUIRE);
        do {
            if ((previous&255)==2 && (previous>>8)) return;
        } while (!__atomic_compare_exchange_n(mode,&previous,0,0,
                                              __ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE));
        uint32_t *visible=NEXUS_OffsetToCachedAddr(86392);
        if (visible) {
            __atomic_store_n(&visible[0],0,__ATOMIC_RELEASE);
            __atomic_store_n(&visible[1],0,__ATOMIC_RELEASE);
        }
    } else __atomic_store_n(mode, hd, __ATOMIC_RELEASE);
}

static void publish_host(void *lock, const int32_t *region)
{
    const int observed_errno=errno;
    if (suspended || !lock || !region) goto done;
    const uint32_t *buffer = *(const uint32_t **)((const uint8_t *)lock + 36);
    if (!buffer || buffer[7] != 5120) goto done;
    const uint32_t offset = NEXUS_AddrToOffset((void *)(uintptr_t)buffer[9]);
    if (!offset) goto done;
    set_mode(1);
    opente3_present_pixels(offset, 5120, 1280, 720);
done:
    errno=observed_errno;
}

int TvGfxProxy_Suspend(void *proxy)
{
    const int incoming_errno=errno;
    typedef int (*Suspend)(void *);
    const Suspend original = (Suspend)driver_symbol("TvGfxProxy_Suspend");
    if (!original) {errno=incoming_errno;return 1;}
    errno=incoming_errno;
    const int result = original(proxy);
    const int native_errno=errno;
    suspended = 1;
    set_mode(0);
    errno=native_errno;
    return result;
}

int TvGfxProxy_Resume(void *proxy)
{
    const int incoming_errno=errno;
    typedef int (*Resume)(void *);
    const Resume original = (Resume)driver_symbol("TvGfxProxy_Resume");
    suspended = 0;
    set_mode(1);
    errno=incoming_errno;
    return original ? original(proxy) : 1;
}

int TvGfxProxy_Render(void *proxy, void *lock, const int32_t *region)
{
    const int incoming_errno=errno;
    typedef int (*Render)(void *, void *, const int32_t *);
    static Render original;
    if (!original) {
        original = (Render)driver_symbol("TvGfxProxy_Render");
        if (!original) {errno=incoming_errno;return 1;}
        fputs("OPENTE3_NATIVE_PRESENT_BOUNDARY_READY\n", stderr);
    }
    publish_host(lock, region);
    errno=incoming_errno;
    return original(proxy, lock, region);
}
