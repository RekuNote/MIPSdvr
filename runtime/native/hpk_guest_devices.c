#define _GNU_SOURCE
/* Advertise the devices provided by the offline Malta guest to HPK. */
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static void patch_input_band_mapping(void);
#include <unistd.h>
/* Tmk-spawned daemons (compositor, podapp) do not inherit the session
   environment; /dev/nim0 is bound only when native tuners are enabled. */
static int native_tuners_enabled(void)
{
    const char *tuners = getenv("OPENTE3_NATIVE_TUNERS");
    return (tuners && !strcmp(tuners, "1")) || !access("/dev/nim0", F_OK);
}

enum {
    hpk_invalid_argument = 0x230004,
    hpk_no_interface = 0x23000b,
    hpk_end_of_iteration = 0x230012,
    hpk_not_supported = 0x230014,
};

static int is_offline_malta(void)
{
    const char *guest = getenv("OPENTE3_OFFLINE_MALTA");
    const char *translated = getenv("OPENTE3_LINUX_USER");
    return (guest && strcmp(guest, "1") == 0) || (translated && strcmp(translated, "1") == 0);
}

int opente3_can_use_remote_tuner(void)
    __asm__("_ZN7TvHwCap18FCanUseRemoteTunerEv");
int opente3_can_use_remote_tuner(void)
{
    /* IDA libhwcap 0xe488 tests GetNumInputs()==0. Our absent physical
       frontends therefore misclassified this Premiere as a remote-tuner
       client. TvVideoUtils::GetNewBusSession (0x164639c) then sent Guide
       queries to an unset TiVo host instead of its original local service.
       This virtual board deliberately uses local NPK/Guide services with
       a Jellyfin transport; it is not attached to a remote TiVo tuner. */
    if (is_offline_malta()) {
        static int announced;
        if (!announced) {
            fputs("OPENTE3_LOCAL_TUNER_BACKEND\n",stderr);
            announced=1;
        }
        return 0;
    }
    typedef int (*CanUseRemoteTuner)(void);
    CanUseRemoteTuner original=(CanUseRemoteTuner)dlsym(RTLD_NEXT,
        "_ZN7TvHwCap18FCanUseRemoteTunerEv");
    return original ? original() : 0;
}

/* Native tuner DVR: the earliest HPK entry each process makes; patch the
 * input/parser band mapping here, before the compositor or podapp map inputs.
 * libhpkwrhl's own export is called directly (no name lookup recursion). */
int HPK_PlatformGetPlatformInit_1v9(void *a, void *b, void *c, void *d)
{
    typedef int (*Init)(void *, void *, void *, void *);
    if (native_tuners_enabled()) {
        dlopen("/platform/lib/libhpkhl.so", RTLD_LAZY | RTLD_GLOBAL);
        patch_input_band_mapping();
    }
    void *library = dlopen("/lib/libhpkwrhl.so", RTLD_LAZY);
    Init original = library ? (Init)dlsym(library, "HPK_PlatformGetPlatformInit_1v9") : NULL;
    return original ? original(a, b, c, d) : hpk_not_supported;
}

/* transportapp maps inputs inside HPK_GetPlatform (libhpkwrll), before any
 * other hooked entry: patch first, then pass straight through (no proxy). */
int HPK_GetPlatform_1v9(void *a, void *b, void *c, void *d)
{
    typedef int (*Get)(void *, void *, void *, void *);
    if (native_tuners_enabled()) {
        dlopen("/platform/lib/libhpkhl.so", RTLD_LAZY | RTLD_GLOBAL);
        patch_input_band_mapping();
    }
    static Get original;
    if (!original) {
        void *library = dlopen("/lib/libhpkwrll.so", RTLD_LAZY);
        original = library ? (Get)dlsym(library, "HPK_GetPlatform_1v9") : NULL;
        if (original == HPK_GetPlatform_1v9)
            original = NULL;
    }
    return original ? original(a, b, c, d) : hpk_not_supported;
}

int HPK_PlatformGetCrypto_1v9(const void *platform, void *crypto)
{
    if (is_offline_malta()) {
        // The virtual board has no TiVo serial crypto processor. This is the
        // unsupported result already handled by the original open_cryptov.
        return hpk_not_supported;
    }

    typedef int (*GetCrypto)(const void *, void *);
    const GetCrypto original = (GetCrypto)dlsym(RTLD_NEXT, "HPK_PlatformGetCrypto_1v9");
    return original ? original(platform, crypto) : hpk_not_supported;
}

/* HPK interface handles are pairs of object and method-table pointers. */
struct HpkHandle {
    void *object;
    const void *ops;
};

/* Original TsOutput decoder creation boundary; preserve every method and
 * record the exact failed allocation without bypassing HPK validation. */
static const uintptr_t *output_ops,*ts_output_ops;
static uintptr_t traced_output_ops[16],traced_ts_output_ops[24];
static int trace_output_configure(void *object,void *settings,void *callback,void *context,unsigned output,void *decoder)
{
    typedef int (*Configure)(void*,void*,void*,void*,unsigned,void*);
    uint32_t *wrapper=object,*native=wrapper?(uint32_t*)(uintptr_t)wrapper[12]:NULL;
    uint32_t *node=native?(uint32_t*)(uintptr_t)native[4]:NULL;
    if(node)fprintf(stderr,"OPENTE3_HPK_DECODER_LEASE requested=%u active=%#x owner=%u\n",output,node[2],node[3]);
    /* IDA libhpkhl 0x3429c: zero requests an anonymous exclusive output;
       a positive lease ID reuses that same physical decoder with native
       reference counting. Classic MyWorld and its IP provider target our
       one main output, so give it a stable identity instead of allocating
       a second exclusive decoder while the classic preview owns the first. */
    if(getenv("OPENTE3_LINUX_USER") && !output)output=UINT32_C(0x4f540001);
    int result=((Configure)ts_output_ops[1])(object,settings,callback,context,output,decoder);
    fprintf(stderr,"OPENTE3_HPK_DECODER_CONFIG output=%u status=%#x\n",output,result);return result;
}
static int trace_output_query(void *object,uint32_t interface,void **methods)
{
    typedef int (*QueryOutput)(void*,uint32_t,void**);
    int result=((QueryOutput)output_ops[0])(object,interface,methods);
    uint32_t *ts_id=dlsym(RTLD_DEFAULT,"HPK_INTERFACE_ID__HPK_TsOutput");
    if(!result && methods && ts_id && interface==*ts_id){
        ts_output_ops=*methods;memcpy(traced_ts_output_ops,ts_output_ops,sizeof(traced_ts_output_ops));
        traced_ts_output_ops[1]=(uintptr_t)trace_output_configure;*methods=traced_ts_output_ops;
    }
    fprintf(stderr,"OPENTE3_HPK_OUTPUT_QUERY interface=%#x status=%#x\n",interface,result);return result;
}
int HPK_PlatformGetOutput_1v9(const void *platform,struct HpkHandle *output)
{
    typedef int (*GetOutput)(const void*,struct HpkHandle*);
    /* Native tuner DVR: load libhpkhl and patch its input/parser band mapping
     * before the output section (the compositor maps inputs during it). */
    if(native_tuners_enabled()){dlopen("/platform/lib/libhpkhl.so",RTLD_LAZY|RTLD_GLOBAL);patch_input_band_mapping();}
    void *library=dlopen("/lib/libhpkwrhl.so",RTLD_LAZY);
    GetOutput original=library?(GetOutput)dlsym(library,"HPK_PlatformGetOutput_1v9"):NULL;
    int result=original?original(platform,output):hpk_not_supported;
    fprintf(stderr,"OPENTE3_HPK_GET_OUTPUT status=%#x\n",result);
    patch_input_band_mapping();
    if(!result && output && output->ops){
        output_ops=output->ops;memcpy(traced_output_ops,output_ops,sizeof(traced_output_ops));
        traced_output_ops[0]=(uintptr_t)trace_output_query;output->ops=traced_output_ops;
    }
    return result;
}

typedef int (*Query)(void *, uint32_t, const void **);
typedef int (*Enumerate)(void *, struct HpkHandle *);

struct ReleaseOps {
    Query query;
    void (*release)(void *);
};

struct IteratorOps {
    Query query;
    int (*next)(void *, struct HpkHandle *);
    int (*reset)(void *);
};

struct InputOps {
    Query query;
    Enumerate inputs;
    Enumerate cable_cards;
    Enumerate out_of_band_inputs;
    Enumerate smart_cards;
};

extern uint32_t HPK_INTERFACE_ID__HPK_Polymorphic;
extern uint32_t HPK_INTERFACE_ID__HPK_Releasable;
extern uint32_t HPK_INTERFACE_ID__HPK_Iterator;
extern uint32_t HPK_INTERFACE_ID__HPK_InputSection;

static const struct IteratorOps empty_iterator_ops;
static const struct InputOps empty_input_ops;
static const struct ReleaseOps empty_iterator_release;
static const struct ReleaseOps empty_input_release;
static unsigned char empty_iterator;
static unsigned char empty_input;

static int query_empty_iterator(void *object, uint32_t id, const void **ops)
{
    (void)object;
    if (id == HPK_INTERFACE_ID__HPK_Iterator || id == HPK_INTERFACE_ID__HPK_Polymorphic) {
        if (ops)
            *ops = &empty_iterator_ops;
        return 0;
    }
    if (id == HPK_INTERFACE_ID__HPK_Releasable) {
        if (ops)
            *ops = &empty_iterator_release;
        return 0;
    }
    return hpk_no_interface;
}

static int query_empty_input(void *object, uint32_t id, const void **ops)
{
    (void)object;
    if (id == HPK_INTERFACE_ID__HPK_InputSection || id == HPK_INTERFACE_ID__HPK_Polymorphic) {
        if (ops)
            *ops = &empty_input_ops;
        return 0;
    }
    if (id == HPK_INTERFACE_ID__HPK_Releasable) {
        if (ops)
            *ops = &empty_input_release;
        return 0;
    }
    return hpk_no_interface;
}

static int empty_next(void *object, struct HpkHandle *result)
{
    (void)object;
    (void)result;
    return hpk_end_of_iteration;
}

static int empty_reset(void *object)
{
    (void)object;
    return 0;
}

static void empty_release(void *object)
{
    (void)object;
}

static int enumerate_empty(void *object, struct HpkHandle *iterator)
{
    (void)object;
    if (!iterator)
        return hpk_invalid_argument;
    *iterator = (struct HpkHandle){&empty_iterator, &empty_iterator_ops};
    return 0;
}

static const struct IteratorOps empty_iterator_ops = {
    query_empty_iterator, empty_next, empty_reset,
};

static const struct ReleaseOps empty_iterator_release = {query_empty_iterator, empty_release};
static const struct ReleaseOps empty_input_release = {query_empty_input, empty_release};

static const struct InputOps empty_input_ops = {
    query_empty_input, enumerate_empty, enumerate_empty, enumerate_empty, enumerate_empty,
};

/* Native tuner DVR (experimental, OPENTE3_NATIVE_TUNERS=1): give the
 * original input section a platform ID whose table (IDA libhpkhl 0x371a4,
 * type 29 -> 4 TS inputs) uses HPK's own virtual NIM frontend (0x1af74).
 * Only GetId (ops[1], read by initInputSection 0x3760c) is changed. */
enum { native_tuner_platform = 29 };
static uintptr_t proxy_platform_ops[64];
static const uintptr_t *real_platform_ops;
static int proxy_platform_id(void *object, uint8_t *identity)
{
    typedef int (*GetId)(void *, uint8_t *);
    int result = ((GetId)real_platform_ops[1])(object, identity);
    if (result)
        memset(identity, 0, 16);
    fprintf(stderr, "OPENTE3_NATIVE_TUNER_PLATFORM original=%#x type=%u\n",
            result, result ? 0u : *(uint32_t *)(identity + 12));
    *(uint32_t *)(identity + 12) = native_tuner_platform;
    return 0;
}

int HPK_PlatformGetInputSection_1v9(const void *platform, struct HpkHandle *input)
{
    if (native_tuners_enabled() && platform) {
        /* libhpkwrhl's _1v9 (0x2874) resolves the implementation by name
         * and calls it with the same arguments; that lookup lands back in
         * this interposer, so call libhpkhl's implementation directly. */
        typedef int (*GetInput)(const void *, struct HpkHandle *);
        static __thread int depth;
        void *library = dlopen("/platform/lib/libhpkhl.so", RTLD_LAZY);
        const GetInput original = library ? (GetInput)dlsym(library, "HPK_PlatformGetInputSection") : NULL;
        if (depth || !original)
            return hpk_not_supported;
        const struct HpkHandle *real = platform;
        struct HpkHandle proxy = *real;
        if (real->ops != (const void *)proxy_platform_ops) {
            real_platform_ops = real->ops;
            memcpy(proxy_platform_ops, real_platform_ops, sizeof(proxy_platform_ops));
            proxy_platform_ops[1] = (uintptr_t)proxy_platform_id;
            proxy.ops = proxy_platform_ops;
        }
        depth++;
        int result = original(&proxy, input);
        depth--;
        fprintf(stderr, "OPENTE3_NATIVE_TUNER_INPUTS status=%#x\n", result);
        patch_input_band_mapping();
        return result;
    }
    if (!is_offline_malta()) {
        typedef int (*GetInput)(const void *, struct HpkHandle *);
        const GetInput original = (GetInput)dlsym(RTLD_NEXT, "HPK_PlatformGetInputSection_1v9");
        return original ? original(platform, input) : hpk_not_supported;
    }
    if (!input)
        return hpk_invalid_argument;
    *input = (struct HpkHandle){&empty_input, &empty_input_ops};
    return 0;
}

/* Native tuner DVR: TvHpkMapInputAndParserBands (libhpkhl 0x1a828) takes the
 * platform type from shared HPK state, which is the board's own type 23 in
 * processes such as the compositor. Once the 4 live caches start, inputs 2-3
 * hit its type-23 assertions (lines 492/559). Make only this function use the
 * type-29 (4-input) mapping: 0x1a85c "move s3,a1" (0x00a09821) -> "addiu s3,zero,29".
 * Reporting type 29 process-wide instead crashes the compositor (signal 10). */
#include <link.h>
#include <sys/mman.h>
#include <unistd.h>
static int find_hpkhl(struct dl_phdr_info *info, size_t size, void *data)
{
    (void)size;
    if (info->dlpi_name && strstr(info->dlpi_name, "libhpkhl.so")) {
        *(uintptr_t *)data = (uintptr_t)info->dlpi_addr;
        return 1;
    }
    return 0;
}
/* Called once libhpkhl is loaded (it arrives through the wrapper, after the
 * preload constructors), from the HPK hooks below and at start-up. */
/* Native tuner DVR: podapp does PSIP acquisition (program lock) for
 * NetworkApp, but exits when TvCertCrypt_InitEncryption (0x44b3b4) finds no
 * per-box /var/keystore/blowfish.tcd. Make it report success (returns 1). */
__attribute__((constructor)) static void patch_podapp_cert_crypt(void)
{
    if (!native_tuners_enabled())
        return;
    char command[256] = {0};
    FILE *file = fopen("/proc/self/cmdline", "r");
    if (!file)
        return;
    size_t got = fread(command, 1, sizeof command - 1, file);
    fclose(file);
    int podapp = 0;
    for (size_t i = 0; i < got; i += strlen(command + i) + 1)
        if (strstr(command + i, "tvbin/podapp"))
            podapp = 1;
    if (!podapp)
        return;
    uint32_t *entry = (uint32_t *)UINT32_C(0x44b3b4);
    if (entry[0] != UINT32_C(0x3c1c0005) || entry[1] != UINT32_C(0x279c64bc)) {
        fprintf(stderr, "OPENTE3_PODAPP_CERT_CRYPT skipped %#x\n", (unsigned)entry[0]);
        return;
    }
    long page = sysconf(_SC_PAGESIZE);
    uintptr_t start = (uintptr_t)entry & ~((uintptr_t)page - 1);
    if (mprotect((void *)start, (size_t)page * 2, PROT_READ | PROT_WRITE | PROT_EXEC))
        return;
    entry[0] = UINT32_C(0x03e00008); /* jr ra */
    entry[1] = UINT32_C(0x24020001); /* li v0,1 */
    mprotect((void *)start, (size_t)page * 2, PROT_READ | PROT_EXEC);
    __builtin___clear_cache((char *)entry, (char *)(entry + 2));
    fprintf(stderr, "OPENTE3_PODAPP_CERT_CRYPT patched\n");
}

static void hook_nim_tune(uintptr_t base);
__attribute__((constructor)) static void patch_input_band_mapping(void)
{
    static int done;
    if (done)
        return;
    if (!native_tuners_enabled())
        return;
    uintptr_t base = 0;
    dl_iterate_phdr(find_hpkhl, &base);
    if (!base)
        return;
    uint32_t *word = (uint32_t *)(base + 0x1a85c);
    if (*word != UINT32_C(0x00a09821)) {
        static int reported;
        if (!reported++)
            fprintf(stderr, "OPENTE3_INPUT_BAND_MAPPING skipped base=%#lx word=%#x\n",
                    (unsigned long)base, (unsigned)*word);
        return;
    }
    long page = sysconf(_SC_PAGESIZE);
    uintptr_t start = (uintptr_t)word & ~((uintptr_t)page - 1);
    if (mprotect((void *)start, (size_t)page, PROT_READ | PROT_WRITE | PROT_EXEC))
        return;
    *word = UINT32_C(0x2413001d);
    mprotect((void *)start, (size_t)page, PROT_READ | PROT_EXEC);
    __builtin___clear_cache((char *)word, (char *)(word + 1));
    done = 1;
    fprintf(stderr, "OPENTE3_INPUT_BAND_MAPPING patched pid=%d\n", (int)getpid());
    hook_nim_tune(base);
}

/* libhpkhl 0x1a2dc tunes a NIM: (object, source, frequency, mode, extra).
 * With the virtual NIM (object+12 set, transportapp) it only fills HPK's
 * in-process "Gen07InputVirtualNimSystemState", so record the tune in
 * /run/opente3-nimN for tools/tuner_feeder.py (same format as the ioctl). */
typedef int (*NimTune)(int, int, int, int, int, int);
static NimTune nim_tune_original;
static int nim_tune(int object, int source, int frequency, int mode, int extra, int timeout)
{
    int index = *(int *)(object + 8);
    if (*(int *)(object + 12) && index >= 0 && index < 8) {
        char name[32];
        snprintf(name, sizeof name, "/run/opente3-nim%d", index);
        FILE *file = fopen(name, "w");
        if (file) {
            fprintf(file, "1 %d %d %d %d\n", source, frequency, mode, extra);
            fclose(file);
        }
        fprintf(stderr, "OPENTE3_VNIM_TUNE nim=%d %d %d %d %d\n", index, source, frequency, mode, extra);
    }
    return nim_tune_original(object, source, frequency, mode, extra, timeout);
}
struct hpkhl_segments { uintptr_t base; const ElfW(Phdr) *phdr; int count; };
static int find_hpkhl_segments(struct dl_phdr_info *info, size_t size, void *data)
{
    (void)size;
    struct hpkhl_segments *found = data;
    if (info->dlpi_name && strstr(info->dlpi_name, "libhpkhl.so")) {
        found->base = (uintptr_t)info->dlpi_addr;
        found->phdr = info->dlpi_phdr;
        found->count = info->dlpi_phnum;
        return 1;
    }
    return 0;
}
static void hook_nim_tune(uintptr_t base)
{
    struct hpkhl_segments found = {0};
    dl_iterate_phdr(find_hpkhl_segments, &found);
    if (found.base != base)
        return;
    const uint32_t target = (uint32_t)(base + 0x1a2dc);
    if (*(uint32_t *)target != UINT32_C(0x3c1c0015)) /* lui gp,... prologue check */
        fprintf(stderr, "OPENTE3_VNIM_HOOK prologue=%#x\n", (unsigned)*(uint32_t *)target);
    nim_tune_original = (NimTune)(uintptr_t)target;
    long page = sysconf(_SC_PAGESIZE);
    unsigned slots = 0;
    for (int i = 0; i < found.count; i++) {
        const ElfW(Phdr) *segment = &found.phdr[i];
        if (segment->p_type != PT_LOAD || !(segment->p_flags & PF_W))
            continue;
        uint32_t *word = (uint32_t *)(base + segment->p_vaddr);
        uint32_t *end = (uint32_t *)(base + segment->p_vaddr + segment->p_memsz);
        for (; word < end; word++) {
            if (*word != target)
                continue;
            uintptr_t start = (uintptr_t)word & ~((uintptr_t)page - 1);
            if (mprotect((void *)start, (size_t)page, PROT_READ | PROT_WRITE))
                continue;
            *word = (uint32_t)(uintptr_t)nim_tune;
            slots++;
        }
    }
    fprintf(stderr, "OPENTE3_VNIM_HOOK slots=%u pid=%d\n", slots, (int)getpid());
}

/* Unaligned access fix-up (native tuner DVR). The TiVo kernel emulates
 * unaligned MIPS loads/stores (do_ade); QEMU user mode raises SIGBUS instead,
 * e.g. FsLog::AppendRecord "sh zero,0(v0)" on an odd MFS log offset once
 * podapp PSIP reports are committed. Emulate lh/lhu/lw/sh/sw byte-wise and
 * chain anything else to the handler the firmware (Tmk) installed. */
#include <signal.h>
#include <ucontext.h>
static struct sigaction firmware_bus_action;
static int unaligned_fixup(ucontext_t *context)
{
    greg_t *regs = context->uc_mcontext.gregs;
    uint32_t pc = (uint32_t)context->uc_mcontext.pc;
    if (pc & 3)
        return 0;
    uint32_t instruction = *(const uint32_t *)(uintptr_t)pc;
    unsigned opcode = instruction >> 26, base = (instruction >> 21) & 31, rt = (instruction >> 16) & 31;
    uint8_t *address = (uint8_t *)(uintptr_t)(uint32_t)((int32_t)regs[base] + (int16_t)instruction);
    uint32_t value;
    switch (opcode) {
    case 0x21: /* lh */
        value = (uint32_t)(int32_t)(int16_t)((address[0] << 8) | address[1]);
        break;
    case 0x25: /* lhu */
        value = (uint32_t)((address[0] << 8) | address[1]);
        break;
    case 0x23: /* lw */
        value = ((uint32_t)address[0] << 24) | ((uint32_t)address[1] << 16) |
                ((uint32_t)address[2] << 8) | address[3];
        break;
    case 0x29: /* sh */
        value = (uint32_t)regs[rt];
        address[0] = (uint8_t)(value >> 8); address[1] = (uint8_t)value;
        context->uc_mcontext.pc += 4;
        return 1;
    case 0x2b: /* sw */
        value = (uint32_t)regs[rt];
        address[0] = (uint8_t)(value >> 24); address[1] = (uint8_t)(value >> 16);
        address[2] = (uint8_t)(value >> 8); address[3] = (uint8_t)value;
        context->uc_mcontext.pc += 4;
        return 1;
    default:
        return 0; /* includes branch delay slots: PC points at the branch */
    }
    if (rt)
        regs[rt] = (greg_t)(int32_t)value;
    context->uc_mcontext.pc += 4;
    return 1;
}
static void bus_handler(int signal_number, siginfo_t *info, void *context)
{
    static unsigned reported;
    if (unaligned_fixup(context)) {
        if (reported < 8) {
            reported++;
            fprintf(stderr, "OPENTE3_UNALIGNED_FIXUP pid=%d pc=%#x\n", (int)getpid(),
                    (unsigned)((ucontext_t *)context)->uc_mcontext.pc - 4);
        }
        return;
    }
    if (firmware_bus_action.sa_flags & SA_SIGINFO) {
        if (firmware_bus_action.sa_sigaction) {
            firmware_bus_action.sa_sigaction(signal_number, info, context);
            return;
        }
    } else if (firmware_bus_action.sa_handler != SIG_DFL && firmware_bus_action.sa_handler != SIG_IGN &&
               firmware_bus_action.sa_handler) {
        firmware_bus_action.sa_handler(signal_number);
        return;
    }
    signal(SIGBUS, SIG_DFL);
    raise(SIGBUS);
}
static int fixup_process(void)
{
    static int value = -1;
    if (value < 0) {
        value = 0;
        /* MFS users: an odd-aligned FsLog record must also replay in mfsd,
           with or without native tuners (the TiVo kernel always fixes up). */
        static const char *const users[] = {"tvbin/myworld", "tvbin/mfsd", "tvbin/tivosh",
                                            "tvbin/MfsTvBusService"};
        char command[256] = {0};
        FILE *file = fopen("/proc/self/cmdline", "r");
        if (file) {
            size_t got = fread(command, 1, sizeof command - 1, file);
            fclose(file);
            for (size_t i = 0; i < got; i += strlen(command + i) + 1)
                for (unsigned j = 0; j < sizeof users / sizeof *users; j++)
                    if (strstr(command + i, users[j]) ||
                        !strcmp(command + i, strrchr(users[j], '/') + 1))
                        value = 1;
        }
    }
    return value;
}
/* No sigaction interposer (exporting one broke the compositor): a thread in
 * myworld wraps whatever SIGBUS handler Tmk installed, re-checking it. */
static void *wrap_bus_handler(void *unused)
{
    (void)unused;
    /* Poll quickly at start-up: mfsd replays the MFS log within a second. */
    for (unsigned round = 0;; round++) {
        if (round < 400)
            usleep(5000);
        else
            sleep(10);
        struct sigaction current;
        if (sigaction(SIGBUS, NULL, &current))
            continue;
        if ((current.sa_flags & SA_SIGINFO) && current.sa_sigaction == bus_handler)
            continue;
        firmware_bus_action = current;
        struct sigaction ours = current;
        ours.sa_sigaction = bus_handler;
        ours.sa_flags |= SA_SIGINFO;
        if (!sigaction(SIGBUS, &ours, NULL))
            fprintf(stderr, "OPENTE3_UNALIGNED_FIXUP installed pid=%d\n", (int)getpid());
    }
    return NULL;
}
__attribute__((constructor)) static void install_unaligned_fixup(void)
{
    if (!fixup_process())
        return;
    typedef int (*Create)(unsigned long *, const void *, void *(*)(void *), void *);
    Create create = (Create)dlsym(RTLD_DEFAULT, "pthread_create");
    unsigned long thread;
    if (!create || create(&thread, NULL, wrap_bus_handler, NULL))
        fprintf(stderr, "OPENTE3_UNALIGNED_FIXUP no thread\n");
}
