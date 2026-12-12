/*
 * Software Nexus display backend for the Premiere 20.7.4d.RC15 guest.
 * The original HPK and TvGraphicsCompositor still own the rendering pipeline.
 * ABI layouts here are from libhpkhl callers and libnexus proxy marshalling.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <errno.h>
#include <linux/futex.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#include "nexus_blend.h"
#include "nexus_yuyv.h"
#include "nexus_copy.h"
#include "nexus_heap.h"
#include "nexus_present_diag.h"
#include "nexus_canvas_policy.h"

enum {
    nexus_success = 0,
    nexus_invalid_parameter = 2,
    nexus_os_error = 6,
    arena_size = OPENTE3_NEXUS_HEAP_SIZE,
    block_size = 64,
    max_blocks = 2048,
    max_surfaces = 1024,
    display_count = 2,
    composite_output = 0x600,
    svideo_output = 0x601,
    disconnected_spdif = 0x602,
    surface_format_argb8888 = 10,
    surface_format_xrgb8888 = 11,
    surface_format_index8 = 15,
    surface_format_alpha8 = 20,
    surface_format_yuyv = 21,
};

struct SurfaceSettings {
    uint32_t format;
    uint32_t palette_format;
    uint16_t width;
    uint16_t height;
    uint32_t alignment;
    uint32_t palette_entries;
    void *pixels;
    void *palette;
    uintptr_t heap;
    uint32_t reserved;
};

struct SurfaceMemory {
    void *pixels;
    uint32_t pitch;
    void *palette;
    uint32_t palette_pitch;
};

struct Surface {
    struct SurfaceSettings settings;
    uint32_t runtime_settings[2];
    uint32_t pixels;
    uint32_t palette;
    uint32_t pitch;
    uint8_t used;
    uint8_t owns_pixels;
};

struct Block {
    uint32_t offset;
    uint32_t length;
    unsigned int free;
};

struct Display {
    uint8_t settings[0x30];
    uint8_t graphics[0x40];
    uint8_t vbi[0x24];
    uintptr_t surface;
    unsigned int outputs;
    unsigned int macrovision;
    unsigned int cgms;
};

struct Arena {
    unsigned int initialized;
    unsigned int blocks;
    unsigned int checkpoint_sequence;
    struct Block block[max_blocks];
    struct Surface surface[max_surfaces];
    struct Display display[display_count];
};

_Static_assert(sizeof(struct SurfaceSettings) == 0x24, "Nexus surface settings ABI");
_Static_assert(sizeof(struct SurfaceMemory) == 0x10, "Nexus surface memory ABI");
_Static_assert(sizeof(struct Arena) == 86356, "Nexus presentation guard uses the arena alignment padding");

static struct Arena *arena;
static int arena_fd = -1;
/* flock serializes independent processes, but it is owned by the open file
 * description: threads sharing arena_fd can all acquire it simultaneously.
 * Keep allocator metadata and surface handles exclusive within this process
 * as well, including the initial mapping/descriptor publication. */
static pthread_mutex_t arena_lock = PTHREAD_MUTEX_INITIALIZER;
static int lock_arena(void)
{
    pthread_mutex_lock(&arena_lock);
    if (flock(arena_fd, LOCK_EX) == 0)
        return 0;
    pthread_mutex_unlock(&arena_lock);
    return -1;
}
static void unlock_arena(void)
{
    flock(arena_fd, LOCK_UN);
    pthread_mutex_unlock(&arena_lock);
}
static uint8_t graphics_settings[0x18];
static unsigned int display_update_mode;
static pthread_mutex_t checkpoint_lock = PTHREAD_MUTEX_INITIALIZER;
static void (*checkpoint_callback)(void *);
static void *checkpoint_context;
static pthread_t checkpoint_thread;
static int checkpoint_worker_started;
static int checkpoint_worker_stopping;
static void present_native_surface_flush(const struct Surface *surface);
static unsigned int pixel_bits(unsigned int format)
{
    if (format == surface_format_yuyv)
        return 16;
    if ((format >= 1 && format <= 8) || format == 14 || format == 16)
        return 16;
    if (format == 9)
        return 24;
    if ((format >= 10 && format <= 13) || format >= 21)
        return 32;
    if (format == 17)
        return 1;
    if (format == 18 || format == 35)
        return 2;
    if (format == 19 || format == 36)
        return 4;
    if (format == surface_format_index8 || format == surface_format_alpha8)
        return 8;
    return 0;
}

static int open_arena(void)
{
    pthread_mutex_lock(&arena_lock);
    if (arena) {
        pthread_mutex_unlock(&arena_lock);
        return nexus_success;
    }
    int fd = open("/run/opente3-nexus-heap", O_RDWR | O_CREAT | O_CLOEXEC, 0600);
    if (fd < 0) {
        pthread_mutex_unlock(&arena_lock);
        return nexus_os_error;
    }
    if (ftruncate(fd, arena_size) < 0 || flock(fd, LOCK_EX) < 0) {
        close(fd);
        pthread_mutex_unlock(&arena_lock);
        return nexus_os_error;
    }
    struct Arena *memory = mmap(NULL, arena_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (memory == MAP_FAILED) {
        close(fd);
        pthread_mutex_unlock(&arena_lock);
        return nexus_os_error;
    }
    if (!memory->initialized) {
        const uint32_t start = (sizeof(*memory) + block_size - 1) & ~(block_size - 1);
        memory->block[0] = (struct Block){start, arena_size - start, 1};
        memory->blocks = 1;
        memory->initialized = 1;
        static const char ready[] = "OPENTE3_NEXUS_HEAP_READY\n";
        write(STDERR_FILENO, ready, sizeof(ready) - 1);
    }
    flock(fd, LOCK_UN);
    arena_fd = fd;
    arena = memory;
    pthread_mutex_unlock(&arena_lock);
    return nexus_success;
}

static uint32_t address_offset(const void *address)
{
    uintptr_t difference = (uintptr_t)address - (uintptr_t)arena;
    return difference < arena_size ? (uint32_t)difference : 0;
}

static void *offset_address(uint32_t offset)
{
    return arena && offset && offset < arena_size ? (uint8_t *)arena + offset : NULL;
}

static uint32_t allocate(uint32_t length)
{
    if (!length || length > arena_size)
        return 0;
    length = (length + block_size - 1) & ~(block_size - 1);
    for (unsigned int i = 0; i < arena->blocks; ++i) {
        struct Block *block = &arena->block[i];
        if (!block->free || block->length < length)
            continue;
        if (block->length > length && arena->blocks < max_blocks) {
            memmove(block + 2, block + 1, (arena->blocks - i - 1) * sizeof(*block));
            block[1] = (struct Block){block->offset + length, block->length - length, 1};
            block->length = length;
            ++arena->blocks;
        }
        block->free = 0;
        memset(offset_address(block->offset), 0, length);
        return block->offset;
    }
    return 0;
}

static void release(uint32_t offset)
{
    for (unsigned int i = 0; i < arena->blocks; ++i) {
        struct Block *block = &arena->block[i];
        if (block->offset != offset || block->free)
            continue;
        block->free = 1;
        if (i && block[-1].free) {
            block[-1].length += block->length;
            memmove(block, block + 1, (--arena->blocks - i) * sizeof(*block));
            --i;
            --block;
        }
        if (i + 1 < arena->blocks && block[1].free) {
            block->length += block[1].length;
            memmove(block + 1, block + 2, (--arena->blocks - i - 1) * sizeof(*block));
        }
        return;
    }
}

void NEXUS_Platform_GetDefaultSettings(void *settings)
{
    // HPK passes a native settings record. The tagged init's fourth argument
    // is the firmware ABI tag, not the size of that record.
    memset(settings, 0, 0x174);
}

int NEXUS_Platform_Init_tagged(const void *settings, unsigned int version,
                              unsigned int chipset, unsigned int size)
{
    (void)settings;
    if (version != 0x17c7d || chipset != 0x705 || size != 0x1b0)
        return nexus_invalid_parameter;
    return open_arena();
}

int NEXUS_Platform_Join(void)
{
    return open_arena();
}

void NEXUS_Platform_Uninit(void)
{
    if (checkpoint_worker_started) {
        __atomic_store_n(&checkpoint_worker_stopping, 1, __ATOMIC_RELEASE);
        __atomic_add_fetch(&arena->checkpoint_sequence, 1, __ATOMIC_RELEASE);
        syscall(SYS_futex, &arena->checkpoint_sequence, FUTEX_WAKE, 1, NULL, NULL, 0);
        pthread_join(checkpoint_thread, NULL);
        checkpoint_worker_started = 0;
        checkpoint_worker_stopping = 0;
        checkpoint_callback = NULL;
        checkpoint_context = NULL;
    }
    if (arena)
        munmap(arena, arena_size);
    if (arena_fd >= 0)
        close(arena_fd);
    arena = NULL;
    arena_fd = -1;
}

void NEXUS_Platform_GetConfiguration(uint32_t *configuration)
{
    // The HPK consumer uses this prefix for physical outputs and two heaps.
    memset(configuration, 0, 0x3c);
    configuration[0x10 / 4] = disconnected_spdif;
    configuration[0x2c / 4] = 1;
    configuration[0x30 / 4] = 1;
    static const char configured[] = "OPENTE3_NEXUS_CONFIGURATION\n";
    write(STDERR_FILENO, configured, sizeof(configured) - 1);
}

int NEXUS_VideoFormat_GetInfo(unsigned int mode, uint32_t *info)
{
    if (mode >= 256 || !info)
        return nexus_invalid_parameter;
    const int fd = open("/etc/opente3-video-timings", O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return nexus_os_error;
    const ssize_t got = pread(fd, info, 0x34, mode * 0x34);
    close(fd);
    if (got != 0x34 || !info[1] || !info[2])
        return nexus_invalid_parameter;
    return nexus_success;
}

void NEXUS_Memory_GetDefaultAllocationSettings(void *settings)
{
    memset(settings, 0, 0x10);
}

int NEXUS_Memory_Allocate(uint32_t length, const void *settings, void **memory)
{
    (void)settings;
    if (!memory || open_arena())
        return nexus_invalid_parameter;
    if (lock_arena() < 0)
        return nexus_os_error;
    *memory = offset_address(allocate(length));
    unlock_arena();
    return *memory ? nexus_success : nexus_os_error;
}

void NEXUS_Memory_Free(void *memory)
{
    if (!arena || !memory || lock_arena() < 0)
        return;
    release(address_offset(memory));
    unlock_arena();
}

uint32_t NEXUS_AddrToOffset(void *address)
{
    return address_offset(address);
}

void *NEXUS_OffsetToCachedAddr(uint32_t offset)
{
    return offset_address(offset);
}

void NEXUS_Surface_GetDefaultCreateSettings(struct SurfaceSettings *settings)
{
    *settings = (struct SurfaceSettings){
        .format = surface_format_argb8888, .palette_format = surface_format_argb8888,
        .width = 720, .height = 480, .alignment = 16,
    };
}

static struct Surface *get_surface(uintptr_t handle)
{
    if (!arena || !handle || handle > max_surfaces)
        return NULL;
    struct Surface *surface = &arena->surface[handle - 1];
    return surface->used ? surface : NULL;
}

uintptr_t NEXUS_Surface_Create(const struct SurfaceSettings *settings)
{
    if (!settings || !settings->width || !settings->height ||
        open_arena() || lock_arena() < 0) {
        if (settings)
            fprintf(stderr, "OPENTE3_NEXUS_SURFACE_INVALID %u %ux%u %p\n",
                    settings->format, settings->width, settings->height, settings->pixels);
        return 0;
    }
    uintptr_t handle = 0;
    for (unsigned int i = 0; i < max_surfaces; ++i) {
        struct Surface *surface = &arena->surface[i];
        if (surface->used)
            continue;
        struct SurfaceSettings resolved = *settings;
        const unsigned int bits = pixel_bits(resolved.format);
        if (!bits)
            break;
        const uint32_t row = (resolved.width * bits + 7) / 8;
        const uint32_t pitch = (row + 15) & ~UINT32_C(15);
        if (pitch > arena_size / resolved.height)
            break;
        const uint32_t bytes = pitch * resolved.height;
        const uint32_t offset = resolved.pixels ? address_offset(resolved.pixels) : allocate(bytes);
        if (!offset || bytes > arena_size - offset) {
            fprintf(stderr, "OPENTE3_NEXUS_SURFACE_MEMORY %u %ux%u %p %u\n",
                    resolved.format, resolved.width, resolved.height, resolved.pixels, bytes);
            break;
        }
        *surface = (struct Surface){
            .settings = resolved, .pixels = offset, .palette = address_offset(resolved.palette),
            .pitch = pitch, .used = 1, .owns_pixels = !resolved.pixels,
        };
        surface->settings.pixels = NULL;
        surface->settings.palette = NULL;
        handle = i + 1;
        break;
    }
    unlock_arena();
    if (handle)
        fprintf(stderr, "OPENTE3_NEXUS_SURFACE %lu %u %ux%u\n", (unsigned long)handle,
                settings->format, settings->width, settings->height);
    else
        fprintf(stderr, "OPENTE3_NEXUS_SURFACE_FAILED %u %ux%u\n",
                settings->format, settings->width, settings->height);
    return handle;
}

int NEXUS_Surface_GetCreateSettings(uintptr_t handle, struct SurfaceSettings *settings)
{
    const struct Surface *surface = get_surface(handle);
    if (!surface || !settings)
        return nexus_invalid_parameter;
    *settings = surface->settings;
    settings->pixels = offset_address(surface->pixels);
    settings->palette = offset_address(surface->palette);
    return nexus_success;
}

int NEXUS_Surface_GetMemory(uintptr_t handle, struct SurfaceMemory *memory)
{
    const struct Surface *surface = get_surface(handle);
    if (!surface || !memory)
        return nexus_invalid_parameter;
    *memory = (struct SurfaceMemory){
        offset_address(surface->pixels), surface->pitch, offset_address(surface->palette),
        surface->settings.palette_entries * sizeof(uint32_t),
    };
    return nexus_success;
}

void NEXUS_Surface_GetSettings(uintptr_t handle, uint32_t *settings)
{
    const struct Surface *surface = get_surface(handle);
    if (surface && settings)
        memcpy(settings, surface->runtime_settings, sizeof(surface->runtime_settings));
}

int NEXUS_Surface_SetSettings(uintptr_t handle, const uint32_t *settings)
{
    struct Surface *surface = get_surface(handle);
    if (!surface || !settings)
        return nexus_invalid_parameter;
    memcpy(surface->runtime_settings, settings, sizeof(surface->runtime_settings));
    return nexus_success;
}

void NEXUS_Surface_Destroy(uintptr_t handle)
{
    if (!arena || lock_arena() < 0)
        return;
    struct Surface *surface = get_surface(handle);
    if (surface) {
        if (surface->owns_pixels)
            release(surface->pixels);
        *surface = (struct Surface){0};
    }
    unlock_arena();
}

int NEXUS_Surface_Flush(uintptr_t handle)
{
    const struct Surface *surface=get_surface(handle);
    if (!surface)return nexus_invalid_parameter;
    present_native_surface_flush(surface);
    return nexus_success;
}

void NEXUS_Display_GetDefaultSettings(void *settings)
{
    memset(settings, 0, sizeof(arena->display[0].settings));
    ((uint32_t *)settings)[1] = UINT32_MAX;
    ((uint32_t *)settings)[2] = 1;
}

static struct Display *get_display(uintptr_t handle)
{
    return arena && handle && handle <= display_count ? &arena->display[handle - 1] : NULL;
}

uintptr_t NEXUS_CompositeOutput_GetConnector(uintptr_t connector)
{
    (void)connector;
    return composite_output;
}

uintptr_t NEXUS_SvideoOutput_GetConnector(uintptr_t connector)
{
    (void)connector;
    return svideo_output;
}

int NEXUS_Display_AddOutput(uintptr_t handle, uintptr_t output)
{
    struct Display *display = get_display(handle);
    if (!display || output < composite_output || output > svideo_output)
        return nexus_invalid_parameter;
    display->outputs |= 1U << (output - composite_output);
    return nexus_success;
}

int NEXUS_Display_SetMacrovision(uintptr_t handle, unsigned int mode, const void *settings)
{
    struct Display *display = get_display(handle);
    (void)settings;
    if (!display)
        return nexus_invalid_parameter;
    display->macrovision = mode;
    return nexus_success;
}

int NEXUS_Display_SetCgms(uintptr_t handle, unsigned int mode)
{
    struct Display *display = get_display(handle);
    if (!display)
        return nexus_invalid_parameter;
    display->cgms = mode;
    return nexus_success;
}

int NEXUS_DisplayModule_SetUpdateMode(unsigned int mode)
{
    display_update_mode = mode;
    return nexus_success;
}

uintptr_t NEXUS_Display_Open(unsigned int index, const void *settings)
{
    if (index >= display_count || open_arena())
        return 0;
    if (settings)
        memcpy(arena->display[index].settings, settings, sizeof(arena->display[index].settings));
    static const char opened[] = "OPENTE3_NEXUS_DISPLAY_OPEN\n";
    write(STDERR_FILENO, opened, sizeof(opened) - 1);
    return index + 1;
}

int NEXUS_Display_SetSettings(uintptr_t handle, const void *settings)
{
    struct Display *display = get_display(handle);
    if (!display || !settings)
        return nexus_invalid_parameter;
    memcpy(display->settings, settings, sizeof(display->settings));
    return nexus_success;
}

int NEXUS_Display_GetSettings(uintptr_t handle, void *settings)
{
    const struct Display *display = get_display(handle);
    if (!display || !settings)
        return nexus_invalid_parameter;
    memcpy(settings, display->settings, sizeof(display->settings));
    return nexus_success;
}

int NEXUS_Display_SetGraphicsSettings(uintptr_t handle, const void *settings)
{
    struct Display *display = get_display(handle);
    if (!display || !settings)
        return nexus_invalid_parameter;
    memcpy(display->graphics, settings, sizeof(display->graphics));
    return nexus_success;
}

int NEXUS_Display_GetGraphicsSettings(uintptr_t handle, void *settings)
{
    const struct Display *display = get_display(handle);
    if (!display || !settings)
        return nexus_invalid_parameter;
    memcpy(settings, display->graphics, sizeof(display->graphics));
    return nexus_success;
}

int NEXUS_Display_SetGraphicsFramebuffer(uintptr_t handle, uintptr_t surface)
{
    struct Display *display = get_display(handle);
    if (!display || (surface && !get_surface(surface)))
        return nexus_invalid_parameter;
    display->surface = surface;
    return nexus_success;
}

int NEXUS_Display_GetVbiSettings(uintptr_t handle, void *settings)
{
    const struct Display *display = get_display(handle);
    if (!display || !settings)
        return nexus_invalid_parameter;
    memcpy(settings, display->vbi, sizeof(display->vbi));
    return nexus_success;
}

int NEXUS_Display_SetVbiSettings(uintptr_t handle, const void *settings)
{
    struct Display *display = get_display(handle);
    if (!display || !settings)
        return nexus_invalid_parameter;
    memcpy(display->vbi, settings, sizeof(display->vbi));
    return nexus_success;
}

uintptr_t NEXUS_Graphics2D_Open(unsigned int index, const void *settings)
{
    (void)settings;
    return index == 0 && !open_arena() ? 1 : 0;
}

int NEXUS_Graphics2D_GetSettings(uintptr_t handle, void *settings)
{
    if (handle != 1 || !settings)
        return nexus_invalid_parameter;
    memcpy(settings, graphics_settings, sizeof(graphics_settings));
    return nexus_success;
}

static void *checkpoint_worker(void *unused)
{
    (void)unused;
    unsigned int observed = 0;
    for (;;) {
        unsigned int current = __atomic_load_n(&arena->checkpoint_sequence, __ATOMIC_ACQUIRE);
        if (__atomic_load_n(&checkpoint_worker_stopping, __ATOMIC_ACQUIRE))
            return NULL;
        if (current == observed) {
            syscall(SYS_futex, &arena->checkpoint_sequence, FUTEX_WAIT, observed, NULL, NULL, 0);
            continue;
        }
        observed = current;
        pthread_mutex_lock(&checkpoint_lock);
        void (*callback)(void *) = checkpoint_callback;
        void *context = checkpoint_context;
        pthread_mutex_unlock(&checkpoint_lock);
        if (callback)
            callback(context);
    }
}

static int owns_checkpoint_callback(int registering)
{
    /* User-mode QEMU loads separate processes at identical guest addresses.
     * A matching dladdr result alone cannot identify the callback's owner.
     * The original compositor registers first; only its process may execute
     * that process-local semaphore context. Other clients just signal work.
     */
    if (!getenv("OPENTE3_LINUX_USER")) return 1;
    int fd=open("/run/opente3-nexus-callback-owner",O_RDWR|O_CREAT|O_CLOEXEC,0600);
    if(fd<0 || flock(fd,LOCK_EX)<0){if(fd>=0)close(fd);return 0;}
    uint32_t owner=0;ssize_t count=read(fd,&owner,sizeof(owner));
    if(count!=sizeof(owner))owner=0;
    uint32_t current=(uint32_t)getpid();
    if(!owner && registering){
        owner=current;lseek(fd,0,SEEK_SET);
        if(write(fd,&owner,sizeof(owner))!=sizeof(owner))owner=0;
        else fprintf(stderr,"OPENTE3_NEXUS_CALLBACK_OWNER %u\n",owner);
    }
    int accepted=owner==current;
    flock(fd,LOCK_UN);close(fd);return accepted;
}

int NEXUS_Graphics2D_SetSettings(uintptr_t handle, const void *settings)
{
    if (handle != 1 || !settings)
        return nexus_invalid_parameter;
    memcpy(graphics_settings, settings, sizeof(graphics_settings));
    void (*callback)(void *);
    void *context;
    memcpy(&callback, graphics_settings + 0x0c, sizeof(callback));
    memcpy(&context, graphics_settings + 0x10, sizeof(context));
    Dl_info owner;
    // HPK caches the settings in shared memory. Only the process owning the
    // loaded callback can run it. Other clients issue checkpoints via the arena.
    if ((!callback || (dladdr((void *)callback, &owner) &&
                      strcmp(owner.dli_fname, "/platform/lib/libhpkhl.so") == 0 &&
                      (uintptr_t)callback - (uintptr_t)owner.dli_fbase == 0x8e174)) &&
        owns_checkpoint_callback(callback!=NULL)) {
        pthread_mutex_lock(&checkpoint_lock);
        checkpoint_callback = callback;
        checkpoint_context = context;
        if (callback && !checkpoint_worker_started) {
            if (pthread_create(&checkpoint_thread, NULL, checkpoint_worker, NULL) != 0) {
                pthread_mutex_unlock(&checkpoint_lock);
                return nexus_os_error;
            }
            checkpoint_worker_started = 1;
        }
        pthread_mutex_unlock(&checkpoint_lock);
    }
    return nexus_success;
}

int NEXUS_Heap_GetStatus(uintptr_t heap, uint32_t *status)
{
    if (!arena || heap != 1 || !status || lock_arena() < 0)
        return nexus_invalid_parameter;
    memset(status, 0, 0x24);
    for (unsigned int i = 0; i < arena->blocks; ++i) {
        const struct Block *block = &arena->block[i];
        status[4] += block->length;
        if (block->free) {
            if (status[3] < block->length)
                status[3] = block->length;
            status[5] += block->length;
        }
    }
    status[6] = block_size;
    status[8] = status[5];
    unlock_arena();
    return nexus_success;
}

struct Rectangle {
    int16_t x, y;
    uint16_t width, height;
};

struct FillSettings {
    uintptr_t destination;
    uint32_t color;
    struct Rectangle rectangle;
    uint32_t color_operation;
    uint32_t alpha_operation;
};

struct BlitSettings {
    uintptr_t source;
    struct Rectangle source_rectangle;
    uintptr_t background;
    struct Rectangle background_rectangle;
    uintptr_t destination;
    struct Rectangle destination_rectangle;
    uint32_t color_operation;
    uint32_t alpha_operation;
    uint32_t transform[83];
};

_Static_assert(sizeof(struct FillSettings) == 0x18, "Nexus fill settings ABI");
_Static_assert(sizeof(struct BlitSettings) == 0x178, "Nexus blit settings ABI");
#include "nexus_host_graphics.h"

void NEXUS_Graphics2D_GetDefaultFillSettings(struct FillSettings *settings)
{
    *settings = (struct FillSettings){.color_operation = 1, .alpha_operation = 1};
}

void NEXUS_Graphics2D_GetDefaultBlitSettings(struct BlitSettings *settings)
{
    memset(settings, 0, sizeof(*settings));
    ((uint32_t *)settings)[0x140 / 4] = 2;
    ((uint32_t *)settings)[0x144 / 4] = 2;
}

static uint32_t read_pixel(const struct Surface *surface, unsigned int x, unsigned int y)
{
    const uint8_t *row = (const uint8_t *)arena + surface->pixels + y * surface->pitch;
    switch (surface->settings.format) {
    case surface_format_argb8888:
        return ((const uint32_t *)row)[x];
    case surface_format_xrgb8888:
        return ((const uint32_t *)row)[x] | UINT32_C(0xff000000);
    case surface_format_alpha8:
        return (uint32_t)row[x] << 24 | UINT32_C(0x00ffffff);
    case surface_format_index8:
        if (surface->palette && row[x] < surface->settings.palette_entries)
            return ((const uint32_t *)offset_address(surface->palette))[row[x]];
        return 0;
    case surface_format_yuyv:
        return nexus_yuyv_pixel(row + (x & ~1u) * 2, x & 1);
    default:
        return 0;
    }
}

static void write_pixel(const struct Surface *surface, unsigned int x, unsigned int y, uint32_t color)
{
    uint8_t *row = (uint8_t *)arena + surface->pixels + y * surface->pitch;
    if (surface->settings.format == surface_format_argb8888 ||
        surface->settings.format == surface_format_xrgb8888)
        ((uint32_t *)row)[x] = color;
    else if (surface->settings.format == surface_format_alpha8)
        row[x] = color >> 24;
    else if (surface->settings.format == surface_format_index8)
        row[x] = color;
    else if (surface->settings.format == surface_format_yuyv)
        nexus_yuyv_write(row + (x & ~1u) * 2, x & 1, color);
}

static uint32_t source_over(uint32_t source, uint32_t destination)
{
    const unsigned int alpha = source >> 24;
    if (!alpha || alpha == 255)
        return alpha ? source : destination;
    const unsigned int inverse = 255 - alpha;
    uint32_t color = (alpha + ((destination >> 24) * inverse + 127) / 255) << 24;
    for (unsigned int shift = 0; shift <= 16; shift += 8) {
        unsigned int src = (source >> shift) & 255;
        unsigned int dst = (destination >> shift) & 255;
        color |= ((src * alpha + dst * inverse + 127) / 255) << shift;
    }
    return color;
}

static struct Rectangle full_if_empty(const struct Surface *surface, struct Rectangle rectangle)
{
    return rectangle.width && rectangle.height ? rectangle
        : (struct Rectangle){0, 0, surface->settings.width, surface->settings.height};
}

static int minimum(int first, int second)
{
    return first < second ? first : second;
}

static int maximum(int first, int second)
{
    return first > second ? first : second;
}

static void present_native_primary(const struct Surface *source, const struct Surface *destination,
                                   struct Rectangle from, struct Rectangle to)
{
    const int observed_errno=errno;
#ifdef OPENTE3_HOST_PRESENT
    /* The primary backing buffer is taller than the visible viewport. Learn
     * that viewport from a full canvas copy, then capture the updated primary
     * after subsequent dirty-region copies too. Requiring a full source copy
     * on every draw froze later Guide text/highlight updates. Secondary
     * checkpoints and texture uploads are not primary display commits.
     * Encore retains its own DirectFB Render boundary.
     */
    uint32_t *mode = (uint32_t *)((uint8_t *)arena + 86388);
    uint32_t *visible = (uint32_t *)((uint8_t *)arena + 86392);
    if (__atomic_load_n(mode, __ATOMIC_ACQUIRE) == 1 ||
        destination != get_surface(arena->display[0].surface) ||
        (destination->settings.format != surface_format_yuyv &&
         destination->settings.format != surface_format_argb8888))
        goto done;
    const int whole_source = source->settings.format == surface_format_argb8888 &&
        !from.x && !from.y && !to.x && !to.y &&
        from.width == source->settings.width && from.height == source->settings.height &&
        ((from.width == 1280 && from.height == 720) || (from.width == 720 && from.height == 480));
    /* A 1080i output gives the primary a 1280x1080 surface, and the original
     * compositor then scales its whole 1280x720 canvas onto all of it. Treat
     * that as the same full-canvas commit; otherwise no HD canvas is
     * selected and Guide/miniguide/Settings fall back to the 720x480 copy. */
    const int scaled = whole_source && (to.width != from.width || to.height != from.height) &&
        to.width == destination->settings.width && to.height == destination->settings.height;
    const int full_canvas = whole_source && (scaled || (to.width == from.width && to.height == from.height));
    const uint32_t incoming_width = source->settings.width;
    const uint32_t incoming_height = source->settings.height;
    uint32_t incoming_root = 0;
    uint32_t selected_root = 0;
    int commit_canvas = full_canvas;
    if (source >= arena->surface && source < arena->surface + max_surfaces)
        incoming_root = (uint32_t)(source - arena->surface) + 1;
    static struct otv_canvas_handover handover;
    static pthread_mutex_t handover_lock = PTHREAD_MUTEX_INITIALIZER;
    static uint32_t handover_pending_hint;
    int accepted = 1;
    if (incoming_root && (full_canvas || __atomic_load_n(&handover_pending_hint, __ATOMIC_ACQUIRE))) {
        pthread_mutex_lock(&handover_lock);
        uint32_t current_width = __atomic_load_n(&visible[0], __ATOMIC_ACQUIRE);
        uint32_t current_height = __atomic_load_n(&visible[1], __ATOMIC_ACQUIRE);
        if (full_canvas) {
            struct timespec now;
            if (clock_gettime(CLOCK_MONOTONIC, &now)) accepted = 0;
            else {
                const uint64_t now_ns = (uint64_t)now.tv_sec * UINT64_C(1000000000) + (uint64_t)now.tv_nsec;
                accepted = otv_canvas_accept(current_width, current_height, incoming_width, incoming_height,
                                              incoming_root, now_ns, &handover);
            }
            if (accepted) { commit_canvas = 1; selected_root = incoming_root; }
        } else if (handover.pending_root && current_width == 1280 && current_height == 720) {
            struct timespec now;
            const uint32_t pending_root = handover.pending_root;
            if (incoming_width == 1280 && incoming_height == 720) {
                /* HD drawing resumed while the SD-sized surface was pending. */
                handover.pending_root = 0;
                handover.pending_since_ns = 0;
            } else if (clock_gettime(CLOCK_MONOTONIC, &now)) accepted = 0;
            else {
                const uint64_t now_ns = (uint64_t)now.tv_sec * UINT64_C(1000000000) + (uint64_t)now.tv_nsec;
                accepted = otv_canvas_accept(current_width, current_height, 720, 480,
                                              pending_root, now_ns, &handover);
                if (accepted) { commit_canvas = 1; selected_root = pending_root; }
            }
        }
        __atomic_store_n(&handover_pending_hint, handover.pending_root, __ATOMIC_RELEASE);
        pthread_mutex_unlock(&handover_lock);
        if (!accepted) goto done;
    }
    if (commit_canvas) {
        __atomic_store_n(&visible[0], incoming_width, __ATOMIC_RELEASE);
        __atomic_store_n(&visible[1], incoming_height, __ATOMIC_RELEASE);
    }
    uint32_t width=__atomic_load_n(&visible[0], __ATOMIC_ACQUIRE);
    uint32_t height=__atomic_load_n(&visible[1], __ATOMIC_ACQUIRE);
    /* Dirty-region copies are in destination coordinates, which are scaled
     * when the primary is larger than the visible canvas. */
    const int primary_scaled = width < destination->settings.width || height < destination->settings.height;
    const uint32_t limit_x = primary_scaled ? destination->settings.width : width;
    const uint32_t limit_y = primary_scaled ? destination->settings.height : height;
    if (!((width == 1280 && height == 720) || (width == 720 && height == 480)) ||
        width > destination->settings.width || height > destination->settings.height ||
        to.x < 0 || to.y < 0 || to.x >= (int)limit_x || to.y >= (int)limit_y)
        goto done;
    uint32_t pixels=destination->pixels,pitch=destination->pitch;
    if (destination->settings.format == surface_format_yuyv) {
        if (!full_canvas || from.width != to.width || from.height != to.height)goto done;
        pixels=source->pixels;pitch=source->pitch;
    }
    /* Keep the committed OSD canvas as well as the physical scanout. SiHost
     * also draws directly through GetMemory and flushes that canvas; those
     * CPU updates do not need another full primary-output copy. Aliases can
     * have distinct handles, so Flush matches their shared pixel storage.
     */
    uint32_t root=__atomic_load_n(mode,__ATOMIC_ACQUIRE)>>8;
    if(commit_canvas)root=selected_root ? selected_root : incoming_root;
    __atomic_store_n(mode, (root<<8)|2, __ATOMIC_RELEASE);
    const struct Surface *canvas=get_surface(root);
    if(canvas && canvas->settings.format==surface_format_argb8888 &&
       ((canvas->settings.width==1280 && canvas->settings.height==720) ||
        (canvas->settings.width==720 && canvas->settings.height==480))) {
        pixels=canvas->pixels;pitch=canvas->pitch;
        width=canvas->settings.width;height=canvas->settings.height;
    }
    static uint32_t announced_width,announced_height;
    if (announced_width != width || announced_height != height) {
        fprintf(stderr,"OPENTE3_NATIVE_PRIMARY_PRESENT %ux%u\n",width,height);
        announced_width=width;announced_height=height;
    }
    extern void opente3_present_pixels(uint32_t, uint32_t, uint32_t, uint32_t);
    opente3_present_pixels(pixels, pitch, width, height);
done:
#else
    (void)source; (void)destination; (void)from; (void)to;
#endif
    errno=observed_errno;
}

static void present_native_surface_flush(const struct Surface *surface)
{
    const int observed_errno=errno;
#ifdef OPENTE3_HOST_PRESENT
    if(!arena || !surface)goto done;
    uint32_t mode=__atomic_load_n((uint32_t *)((uint8_t *)arena+86388),__ATOMIC_ACQUIRE);
    if((mode&255)!=2)goto done;
    const struct Surface *canvas=get_surface(mode>>8);
    if(!canvas || canvas->pixels!=surface->pixels ||
       canvas->settings.format!=surface_format_argb8888 ||
       !((canvas->settings.width==1280 && canvas->settings.height==720) ||
         (canvas->settings.width==720 && canvas->settings.height==480)))goto done;
    /* Original HPK CPU-cache flush wrapper: libhpkhl 0x8f0d8 -> 0x8f0c0
       -> NEXUS_Surface_Flush. Hold its producer at this commit boundary. */
    static int announced;
    if(!announced) {
        fprintf(stderr,"OPENTE3_NATIVE_CPU_FLUSH_PRESENT pid=%d root=%u\n",getpid(),mode>>8);
        announced=1;
    }
    extern void opente3_present_pixels(uint32_t,uint32_t,uint32_t,uint32_t);
    opente3_present_pixels(canvas->pixels,canvas->pitch,canvas->settings.width,canvas->settings.height);
done:
#else
    (void)surface;
#endif
    errno=observed_errno;
}

/* Read the original compositor's selected canvas only after classic Display
 * completes. SurfaceS can refer to another backbuffer. Never select a root
 * here, query HPK, or search for a visually plausible cache surface. */
int opente3_present_classic_canvas(void)
{
    const int observed_errno=errno;
    int published=0;
#ifdef OPENTE3_HOST_PRESENT
    if(!arena)goto done;
    uint32_t *mode=(uint32_t *)((uint8_t *)arena+86388);
    const uint32_t selected=__atomic_load_n(mode,__ATOMIC_ACQUIRE),root=selected>>8;
    if((selected&255)!=2 || !root || root>max_surfaces)goto done;
    const struct Surface *surface=arena->surface+root-1;
    if(!surface->used || surface->settings.format!=surface_format_argb8888 ||
       surface->settings.width!=720 || surface->settings.height!=480)goto done;
    const uint32_t offset=surface->pixels,pitch=surface->pitch;
    if(pitch<720*4 || pitch>8192 || pitch%4 || offset<86400 ||
       (uint64_t)offset+(uint64_t)pitch*480>arena_size)goto done;
    if(__atomic_load_n(mode,__ATOMIC_ACQUIRE)!=selected)goto done;
    extern void opente3_present_classic_commit_pixels(uint32_t,uint32_t,uint32_t,uint32_t);
    opente3_present_classic_commit_pixels(offset,pitch,720,480);
    published=1;
done:
#else
#endif
    errno=observed_errno;
    return published;
}

void opente3_present_compositor_commit(void)
{
    const int observed_errno=errno;
#ifdef OPENTE3_HOST_PRESENT
    if(!arena)goto done;
    const uint32_t mode=__atomic_load_n((uint32_t*)((uint8_t*)arena+86388),__ATOMIC_ACQUIRE);
    opente3_present_diagnostic(OTV_PRESENT_COMPOSITOR_ENTER,mode,mode>>8,0,0);
    static unsigned trace_count;
    if(trace_count++<6)fprintf(stderr,"OPENTE3_SILICON_UPDATE_COMPLETE mode=%#x\n",mode);
    if((mode&255)!=2) {
        opente3_present_diagnostic(OTV_PRESENT_MODE_SKIP,mode,mode>>8,0,0);
        goto done; /* Encore has its own original Render boundary. */
    }
    const struct Surface *canvas=get_surface(mode>>8);
    if(!canvas || canvas->settings.format!=surface_format_argb8888 ||
       !((canvas->settings.width==1280 && canvas->settings.height==720) ||
         (canvas->settings.width==720 && canvas->settings.height==480))) {
        opente3_present_diagnostic(OTV_PRESENT_CANVAS_SKIP,mode,canvas?canvas->settings.format:UINT32_MAX,
                                  canvas?canvas->settings.width:0,canvas?canvas->settings.height:0);
        goto done;
    }
    opente3_present_diagnostic(OTV_PRESENT_COMMIT_ELIGIBLE,mode,canvas->pixels,canvas->pitch,
                              (canvas->settings.width<<16)|canvas->settings.height);
    /* No HPK calls, allocation, or arena lock in this observer. Called only
       after the original Silicon graphics Update(Point) returns. */
    extern void opente3_present_commit_pixels(uint32_t,uint32_t,uint32_t,uint32_t);
    opente3_present_commit_pixels(canvas->pixels,canvas->pitch,canvas->settings.width,canvas->settings.height);
done:
#endif
    errno=observed_errno;
}

int NEXUS_Graphics2D_Fill(uintptr_t graphics, const struct FillSettings *settings)
{
    if (graphics != 1 || !settings)
        return nexus_invalid_parameter;
    const struct Surface *surface = get_surface(settings->destination);
    if (!surface)
        return nexus_invalid_parameter;
    const struct Rectangle r = full_if_empty(surface, settings->rectangle);
    if ((uint64_t)r.width*r.height>=64) {
        int status=host_graphics(1,settings,sizeof(*settings));if(status>=0)return status;
    }
    const int right = minimum(r.x + r.width, surface->settings.width);
    const int bottom = minimum(r.y + r.height, surface->settings.height);
    for (int y = maximum(r.y, 0); y < bottom; ++y) {
        for (int x = maximum(r.x, 0); x < right; ++x) {
            uint32_t color = settings->color;
            if (settings->color_operation != 1)
                color = source_over(color, read_pixel(surface, x, y));
            write_pixel(surface, x, y, color);
        }
    }
    return nexus_success;
}

int NEXUS_Graphics2D_Blit(uintptr_t graphics, const struct BlitSettings *settings)
{
    if (graphics != 1 || !settings)
        return nexus_invalid_parameter;
    const struct Surface *source = get_surface(settings->source);
    const struct Surface *background = get_surface(settings->background);
    const struct Surface *destination = get_surface(settings->destination);
    if (!source || !destination)
        return nexus_invalid_parameter;
    /* Log each observed rule shape once per process for ABI/visual checks. */
    static unsigned char observed[256];
    const uint32_t *words = (const uint32_t *)settings;
    const unsigned int rule = (settings->color_operation * 29 + settings->alpha_operation * 7 +
        source->settings.format + (background ? 64 : 0) +
        (((const unsigned char *)settings)[0x90] ? 128 : 0)) & 255;
    if (!observed[rule]) {
        observed[rule] = 1;
        fprintf(stderr, "OPENTE3_GFX_RULE ops=%u,%u format=%u background=%u color=%u,%u,%u,%u alpha=%u,%u,%u,%u matrix=%u\n",
            settings->color_operation, settings->alpha_operation, source->settings.format,
            settings->background != 0, words[0x2c/4], words[0x30/4], words[0x38/4], words[0x3c/4],
            words[0x48/4], words[0x4c/4], words[0x54/4], words[0x58/4],
            ((const unsigned char *)settings)[0x90]);
    }
    const struct Rectangle from = full_if_empty(source, settings->source_rectangle);
    const struct Rectangle back = background ? full_if_empty(background, settings->background_rectangle)
        : (struct Rectangle){0};
    const struct Rectangle to = full_if_empty(destination, settings->destination_rectangle);
    /* Font glyphs and menu decorations are commonly below 4096 pixels.
     * Their blend loops cost far more in MIPS translation than this local
     * native-device call, especially during scrolling and fades. */
    if ((uint64_t)to.width*to.height>=64) {
        int status=host_graphics(2,settings,sizeof(*settings));
        if(status>=0){if(!status)present_native_primary(source,destination,from,to);return status;}
    }
    if (settings->color_operation == 0 && settings->alpha_operation == 0 &&
        source->settings.format == surface_format_argb8888 &&
        destination->settings.format == surface_format_yuyv &&
        !((const uint8_t *)settings)[0x90] && !(from.width & 1) &&
        !from.x && !from.y && !to.x && !to.y &&
        from.width == source->settings.width && from.height == source->settings.height &&
        to.width == destination->settings.width && to.height == destination->settings.height &&
        from.width == to.width && from.height == to.height &&
        (source->pixels + source->pitch * from.height <= destination->pixels ||
         destination->pixels + destination->pitch * to.height <= source->pixels)) {
        nexus_argb_to_yuyv(offset_address(destination->pixels), destination->pitch,
            offset_address(source->pixels), source->pitch, from.width, from.height);
        present_native_primary(source, destination, from, to);
        return nexus_success;
    }
    if (settings->color_operation == 0 && settings->alpha_operation == 0 &&
        source->settings.format == surface_format_argb8888 &&
        destination->settings.format == surface_format_argb8888 &&
        !((const uint8_t *)settings)[0x90] && from.width == to.width && from.height == to.height) {
        nexus_copy_argb(offset_address(destination->pixels), destination->pitch,
            destination->settings.width, destination->settings.height,
            offset_address(source->pixels), source->pitch, source->settings.width, source->settings.height,
            to.x, to.y, from.x, from.y, to.width, to.height);
        present_native_primary(source, destination, from, to);
        return nexus_success;
    }
    const int right = minimum(to.x + to.width, destination->settings.width);
    const int bottom = minimum(to.y + to.height, destination->settings.height);
    const unsigned int over_mode = nexus_over_mode(words);
    for (int y = maximum(to.y, 0); y < bottom; ++y) {
        const int sy = from.y + (y - to.y) * from.height / to.height;
        if (sy < 0 || sy >= source->settings.height)
            continue;
        for (int x = maximum(to.x, 0); x < right; ++x) {
            const int sx = from.x + (x - to.x) * from.width / to.width;
            if (sx < 0 || sx >= source->settings.width)
                continue;
            uint32_t color = read_pixel(source, sx, sy);
            uint32_t behind = 0;
            if (background) {
                const int bx = back.x + (x - to.x) * back.width / to.width;
                const int by = back.y + (y - to.y) * back.height / to.height;
                if (bx >= 0 && by >= 0 && bx < background->settings.width && by < background->settings.height)
                    behind = read_pixel(background, bx, by);
            }
            color = over_mode ? nexus_over_pixel(color, behind, over_mode)
                              : nexus_blend_pixel(words, color, behind);
            write_pixel(destination, x, y, color);
        }
    }
    present_native_primary(source, destination, from, to);
    return nexus_success;
}

int NEXUS_Graphics2D_Checkpoint(uintptr_t graphics, unsigned int checkpoint)
{
    (void)checkpoint;
    if (graphics != 1 || !arena)
        return nexus_invalid_parameter;
#ifdef OPENTE3_HOST_PRESENT
    extern void opente3_present_pixels(uint32_t, uint32_t, uint32_t, uint32_t);
    const uint32_t *mode = (const uint32_t *)((const uint8_t *)arena + 86388);
    if (!__atomic_load_n(mode, __ATOMIC_ACQUIRE)) {
        const struct Surface *scanout = get_surface(arena->display[1].surface);
        if (scanout && (scanout->settings.format == 10 || scanout->settings.format == 11) &&
            scanout->settings.width == 720 && scanout->settings.height == 480)
            opente3_present_pixels(scanout->pixels, scanout->pitch, 720, 480);
    }
#endif
    __atomic_add_fetch(&arena->checkpoint_sequence, 1, __ATOMIC_RELEASE);
    syscall(SYS_futex, &arena->checkpoint_sequence, FUTEX_WAKE, 1, NULL, NULL, 0);
    return nexus_success;
}

