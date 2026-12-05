/*
 * Attach the Premiere's SysV memory pools at their configured addresses on
 * a 4 KiB-page MIPS guest with stricter SysV attach alignment.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdint.h>
#include <sys/mman.h>
#include <sys/shm.h>
#include <unistd.h>

#define ATTACH_FAILED ((void *)-1)
#define TMK_POOL_MASK UINT32_C(0xff0000ff)
#define TMK_POOL_KEY  UINT32_C(0x530000ff)

void *shmat(int id, const void *address, int flags)
{
    typedef void *(*Attach)(int, const void *, int);
    typedef int (*Control)(int, int, struct shmid_ds *);
    void *library = dlopen("libc.so.6", RTLD_LAZY);
    if (!library) {
        errno = ENOSYS;
        return ATTACH_FAILED;
    }
    const Attach attach = (Attach)dlsym(library, "shmat");
    if (!attach || attach == shmat) {
        dlclose(library);
        errno = ENOSYS;
        return ATTACH_FAILED;
    }

    void *result = attach(id, address, flags);
    const int failure = errno;
    const uintptr_t target = (uintptr_t)address;
    const long page = sysconf(_SC_PAGESIZE);
    if (result != ATTACH_FAILED || failure != EINVAL || flags != 0 ||
        !address || page != 4096 || (target % (uintptr_t)page) != 0 ||
        (target % SHMLBA) == 0) {
        dlclose(library);
        errno = failure;
        return result;
    }

    struct shmid_ds segment;
    const Control control = (Control)dlvsym(library, "shmctl", "GLIBC_2.2");
    if (!control || control(id, IPC_STAT, &segment) != 0 || segment.shm_segsz == 0 ||
        ((uint32_t)segment.shm_perm.__key & TMK_POOL_MASK) != TMK_POOL_KEY) {
        dlclose(library);
        errno = failure;
        return ATTACH_FAILED;
    }

    const size_t length = segment.shm_segsz;
    void *reservation = mmap((void *)address, length, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (reservation != address) {
        if (reservation != MAP_FAILED)
            munmap(reservation, length);
        dlclose(library);
        errno = failure;
        return ATTACH_FAILED;
    }

    void *temporary = attach(id, 0, 0);
    if (temporary != ATTACH_FAILED) {
        result = mremap(temporary, length, length, MREMAP_MAYMOVE | MREMAP_FIXED, reservation);
        if (result == MAP_FAILED)
            shmdt(temporary);
    }
    if (result == MAP_FAILED) {
        munmap(reservation, length);
        dlclose(library);
        errno = failure;
        return ATTACH_FAILED;
    }

    dlclose(library);
    return result;
}

