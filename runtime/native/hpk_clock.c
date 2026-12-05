/*
 * Premiere HPK CPU clock adapter for a standard MIPS Linux guest.
 * The firmware counter executes the TiVo kernel's TEQ 0x143. Keep the
 * firmware's other CPU operations and supply Linux monotonic time.
 */
#include <stdint.h>

struct HpkCpuOps {
    int (*query)(void *object, unsigned int interface_id, const void **ops);
    int (*model)(void *object, const char **name);
    int (*width)(void *object, unsigned int *bits);
    int (*frequency)(void *object, uint64_t *hertz);
    int (*counter)(void *object, uint64_t *ticks);
};

struct HpkCpu {
    void *object;
    const struct HpkCpuOps *ops;
};

struct GuestTimespec {
    long seconds;
    long nanoseconds;
};

extern void *dlopen(const char *file, int flags);
extern int dlclose(void *handle);
extern void *dlsym(void *handle, const char *name);
extern int clock_gettime(int id, struct GuestTimespec *time);
extern int *__errno_location(void);

#ifdef OPENTE3_TRACE_CLOCK
extern long write(int fd, const void *buffer, unsigned long size);
static unsigned int logged_clock_read;
#define trace_clock(message) ((void)write(2, message, sizeof(message) - 1))
#else
#define trace_clock(message) ((void)0)
#endif

enum {
    clock_monotonic = 1,
    rtld_lazy = 1,
    ticks_per_second = 1000000,
    hpk_not_supported = 0x230014,
};

static const struct HpkCpuOps *firmware_ops;
static void *firmware_library;
static const struct HpkCpuOps shim_ops;

static int query(void *object, unsigned int interface_id, const void **ops)
{
    const struct HpkCpuOps *original = __atomic_load_n(&firmware_ops, __ATOMIC_ACQUIRE);
    int status = original->query(object, interface_id, ops);
    if (status == 0 && ops && *ops == original)
        *ops = &shim_ops;
    return status;
}

static int model(void *object, const char **name)
{
    return __atomic_load_n(&firmware_ops, __ATOMIC_ACQUIRE)->model(object, name);
}

static int width(void *object, unsigned int *bits)
{
    return __atomic_load_n(&firmware_ops, __ATOMIC_ACQUIRE)->width(object, bits);
}

static int frequency(void *object, uint64_t *hertz)
{
    (void)object;
    *hertz = ticks_per_second;
    return 0;
}

static int counter(void *object, uint64_t *ticks)
{
    (void)object;
    struct GuestTimespec now;
    const int saved_errno = *__errno_location();
    const int result = clock_gettime(clock_monotonic, &now);
    *__errno_location() = saved_errno;
    if (result != 0)
        return hpk_not_supported;
    *ticks = (uint64_t)now.seconds * ticks_per_second + (unsigned long)now.nanoseconds / 1000UL;
#ifdef OPENTE3_TRACE_CLOCK
    if (!__atomic_exchange_n(&logged_clock_read, 1, __ATOMIC_RELAXED))
        trace_clock("OPENTE3_HPK_FIRST_TICK\n");
#endif
    return 0;
}

static const struct HpkCpuOps shim_ops = {
    query, model, width, frequency, counter,
};

int HPK_GetCpu_1v9(struct HpkCpu *cpu)
{
    typedef int (*GetCpu)(struct HpkCpu *);
    // libhpkll supplies HPK_GetCpu behind the original versioned wrapper.
    // Resolve that symbol by name in its own library.
    void *library = __atomic_load_n(&firmware_library, __ATOMIC_ACQUIRE);
    if (!library) {
        void *opened = dlopen("/platform/lib/libhpkll.so", rtld_lazy);
        if (opened && !__atomic_compare_exchange_n(&firmware_library, &library, opened, 0,
                                                    __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
            dlclose(opened);
        else
            library = opened;
    }
    if (!library)
        return hpk_not_supported;
    const GetCpu original = (GetCpu)dlsym(library, "HPK_GetCpu");
    const int status = original ? original(cpu) : hpk_not_supported;
    if (status != 0)
        return status;

    const struct HpkCpuOps *expected = 0;
    if (!__atomic_compare_exchange_n(&firmware_ops, &expected, cpu->ops, 0,
                                     __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE) && expected != cpu->ops)
        return hpk_not_supported;
    cpu->ops = &shim_ops;
    trace_clock("OPENTE3_HPK_CPU_READY\n");
    return 0;
}

