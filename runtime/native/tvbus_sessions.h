/* The switcher owns the client/session -> service binding until close.
 * A close record has protocol zero, so it cannot be routed by service ID.
 */
#ifndef OPENTE3_TVBUS_SESSIONS_H
#define OPENTE3_TVBUS_SESSIONS_H
#include <stdint.h>
#include <stddef.h>

enum { bus_session_limit = 4096 };
struct BusSession {
    uint32_t client, server, number, protocol, backend_service;
};
struct BusSessions { struct BusSession entries[bus_session_limit]; };

static struct BusSession *bus_session_find(struct BusSessions *table, uint32_t client, uint32_t number)
{
    for (size_t i = 0; i < bus_session_limit; ++i) {
        struct BusSession *entry = &table->entries[i];
        if (entry->client == client && entry->protocol && entry->number == number)
            return entry;
    }
    return NULL;
}

static struct BusSession *bus_session_bind(struct BusSessions *table, uint32_t client,
                                          uint32_t server, uint32_t number, uint32_t protocol)
{
    struct BusSession *entry = bus_session_find(table, client, number);
    if (entry)
        return entry;
    for (size_t i = 0; i < bus_session_limit; ++i) {
        entry = &table->entries[i];
        if (!entry->protocol) {
            *entry = (struct BusSession){client, server, number, protocol, 0};
            return entry;
        }
    }
    return NULL;
}

static uint32_t bus_session_peer(const struct BusSession *entry, uint32_t source)
{
    return source == entry->client ? entry->server
        : source == entry->server ? entry->client : 0;
}
#endif
