/* Diagnostic forwarding hooks for the unmodified Premiere bodyConfigSearch.
 * Listener layouts and proxy offsets were traced with IDA 9.1 in the firmware
 * libtmk/libtvbustmk and tivoapp. No request, response, or state is changed.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static unsigned int entries;

static void *original(const char *name)
{
    const char *path = (strstr(name, "TvBusSessionTmk") || strstr(name, "TvIdlStructTmk"))
        ? "/lib/libtvbustmk.so" : "/lib/libtmk.so";
    void *library = dlopen(path, RTLD_LAZY);
    void *result = library ? dlsym(library, name) : NULL;
    if (!result) {
        fprintf(stderr, "OPENTE3_BODY_TRACE_UNRESOLVED %s\n", name);
        abort();
    }
    return result;
}

static void flags(const char *label, void *owner, unsigned int type)
{
    if (__atomic_fetch_add(&entries, 1, __ATOMIC_RELAXED) >= 256)
        return;
    const unsigned char *bytes = owner;
    fprintf(stderr, "OPENTE3_BODY_CALLBACK %s owner=%p type=%#x flags="
            "%u%u%u%u%u%u%u%u%u\n", label, owner, type,
            bytes[0xa0], bytes[0xa1], bytes[0xa2], bytes[0xa3],
            bytes[0xa4], bytes[0xa5], bytes[0xa6], bytes[0xa7], bytes[0xa8]);
}

void trace_dispatch(void *listener, void *event)
    __asm__("_ZN21TmkOneListenerGeneric8DispatchEP8TmkEvent");
void trace_dispatch(void *listener, void *event)
{
    typedef void (*Dispatch)(void *, void *);
    static Dispatch function;
    Dispatch next = __atomic_load_n(&function, __ATOMIC_ACQUIRE);
    if (!next) {
        next = (Dispatch)original("_ZN21TmkOneListenerGeneric8DispatchEP8TmkEvent");
        if (next == trace_dispatch)
            abort();
        fprintf(stderr, "OPENTE3_BODY_DISPATCH_ORIGINAL %p\n", (void *)next);
        __atomic_store_n(&function, next, __ATOMIC_RELEASE);
    }
    {
        void *proxy = ((void **)listener)[1];
        if (proxy) {
            const uintptr_t callback = *(uintptr_t *)proxy;
            unsigned int offset = 0;
            const char *label = NULL;
            switch (callback) {
            case 0x0130c9d0: offset = 0x70; label = "npk-status"; break;
            case 0x0130d18c: offset = 0x68; label = "network-availability"; break;
            case 0x0130b628: offset = 0x80; label = "call-me"; break;
            case 0x01309fe4: offset = 0x74; label = "task-manager"; break;
            case 0x01312d4c: offset = 0x78; label = "timer"; break;
            }
            if (offset && *(uintptr_t *)((char *)proxy - offset) == 0x02d9b060) {
                unsigned int type = 0;
                if (offset == 0x70 || offset == 0x68) {
                    typedef unsigned int (*Type)(const void *);
                    void *message = ((void **)event)[5];
                    if (message) {
                        Type get_type = (Type)original("_ZNK14TvIdlStructTmk11IdlStructIdEv");
                        type = get_type(message);
                    }
                }
                flags(label, (char *)proxy - offset, type);
            }
        }
    }
    next(listener, event);
}

unsigned long trace_send(void *session, const void *message)
    __asm__("_ZN15TvBusSessionTmk4SendEPK14TvIdlStructTmk");
unsigned long trace_send(void *session, const void *message)
{
    typedef unsigned long (*Send)(void *, const void *);
    static Send function;
    Send next = __atomic_load_n(&function, __ATOMIC_ACQUIRE);
    if (!next) {
        next = (Send)original("_ZN15TvBusSessionTmk4SendEPK14TvIdlStructTmk");
        __atomic_store_n(&function, next, __ATOMIC_RELEASE);
    }
    const uintptr_t caller = (uintptr_t)__builtin_return_address(0);
    const int trace = caller >= 0x01309800 && caller < 0x01313440;
    if (trace) {
        typedef unsigned int (*Type)(const void *);
        Type get_type = (Type)original("_ZNK14TvIdlStructTmk11IdlStructIdEv");
        fprintf(stderr, "OPENTE3_BODY_SEND session=%p protocol=%#x type=%#x caller=%#x\n",
                session, ((uint32_t *)session)[11], message ? get_type(message) : 0,
                (unsigned int)caller);
    }
    const unsigned long result = next(session, message);
    if (trace)
        fprintf(stderr, "OPENTE3_BODY_SEND_RESULT session=%p status=%#lx\n", session, result);
    return result;
}
