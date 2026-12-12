/* Offline socket transport used by the firmware's original libtvbus. */
#define _GNU_SOURCE
#include <errno.h>
#include <poll.h>
#include <sched.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>
#include "tvbus_sessions.h"
#include "tvbus_guide_policy.h"
#include "tvbus_fragment.h"

enum {
    max_clients = 64,
    max_services = 256,
    header_size = 24,
    greeting_size = 52,
    payload_limit = 64 * 1024,
    message_close = 1,
    message_register = 2,
    message_unregister = 3,
};

static const uint32_t service_session = UINT32_C(0x80000000);

struct Client {
    uint32_t serial;
    int guide_ui;
    uint32_t services[max_services];
    size_t length;
    uint8_t input[header_size + payload_limit];
};

static struct pollfd sockets[max_clients + 2];
static struct Client clients[max_clients + 1];
static uint32_t next_serial = 1;
static struct BusSessions sessions;
static struct GuidePolicy guide_policy;
static struct GuideLease guide_leases[max_clients+1];
static unsigned int registered_service(uint32_t serial, uint32_t protocol);
static void send_record(unsigned int slot, const void *data, size_t length);
#include "tvbus_guide_bridge.h"

static uint32_t read_word(const uint8_t *address)
{
    uint32_t value;
    memcpy(&value, address, sizeof(value));
    return value;
}

static void disconnect(unsigned int slot)
{
    const uint32_t serial = clients[slot].serial;
    close(sockets[slot].fd);
    sockets[slot].fd = -1;
    clients[slot] = (struct Client){0};
    guide_leases[slot] = (struct GuideLease){0};
    if (!serial)
        return;
    for (size_t i = 0; i < bus_session_limit; ++i) {
        struct BusSession *entry = &sessions.entries[i];
        if (!entry->protocol || (entry->client != serial && entry->server != serial))
            continue;
        const struct BusSession ended = *entry;
        *entry = (struct BusSession){0};
        const uint32_t peer = bus_session_peer(&ended, serial);
        const unsigned int target = registered_service(peer, 0);
        if (target) {
            const uint32_t remote_session = ended.number |
                (serial == ended.client ? service_session : 0);
            const uint32_t closed[14] = {ended.client, remote_session, 0, 32, 0, 0, message_close};
            send_record(target, closed, sizeof(closed));
        }
    }
}

static int send_raw(unsigned int slot, const void *data, size_t length)
{
    const uint8_t *bytes = data;
    while (length) {
        ssize_t sent = send(sockets[slot].fd, bytes, length, MSG_NOSIGNAL);
        if (sent < 0 && errno == EINTR)
            continue;
        if (sent <= 0) {
            disconnect(slot);
            return 0;
        }
        bytes += sent;
        length -= sent;
    }
    return 1;
}

static int send_fragment(void *context,const uint8_t *data,size_t length)
{
    return send_raw((unsigned int)(uintptr_t)context,data,length);
}

static void send_record(unsigned int slot, const void *data, size_t length)
{
    if(!tvbus_emit_records(data,length,send_fragment,(void*)(uintptr_t)slot) && sockets[slot].fd>=0)
        disconnect(slot);
}

static unsigned int registered_service(uint32_t serial, uint32_t protocol)
{
    for (unsigned int i = 1; i <= max_clients; ++i) {
        const struct Client *client = &clients[i];
        if (serial && client->serial == serial)
            return i;
    }
    if (protocol) {
        for (unsigned int i = 1; i <= max_clients; ++i) {
            for (unsigned int j = 0; j < max_services && clients[i].services[j]; ++j) {
                if (clients[i].services[j] == protocol)
                    return i;
            }
        }
    }
    return 0;
}

static void update_registration(struct Client *client, uint32_t type, uint32_t protocol)
{
    if (!protocol)
        return;
    for (unsigned int i = 0; i < max_services; ++i) {
        uint32_t *entry = &client->services[i];
        if (type == message_register && !*entry) {
            *entry = protocol;
            return;
        }
        if (*entry == protocol) {
            if (type == message_unregister) {
                memmove(entry, entry + 1, (max_services - i - 1) * sizeof(*entry));
                client->services[max_services - 1] = 0;
            }
            return;
        }
    }
    if (type == message_register)
        fprintf(stderr, "OPENTE3_TVBUS_REGISTRATION_FULL serial=%u protocol=%#x\n",
                client->serial, protocol);
}

static void route_record(unsigned int source, uint8_t *record, size_t length)
{
    struct Client *client = &clients[source];
    const uint32_t destination = read_word(record);
    const uint32_t session = read_word(record + 4);
    const uint32_t protocol = read_word(record + 8);
    const uint32_t type = length >= header_size + 4 ? read_word(record + header_size) : 0;
    const int closing = !protocol && type == message_close;
    if(closing && client->guide_ui && !(session & service_session))
        guide_bridge_cancel(client->serial,session);
    if (!protocol && !closing) {
        if (length >= header_size + 8 && (type == message_register || type == message_unregister))
            update_registration(client, type, read_word(record + header_size + 4));
        return;
    }

    struct BusSession *binding = bus_session_find(&sessions,
        session & service_session ? destination : client->serial, session & ~service_session);
    const uint32_t peer = binding ? bus_session_peer(binding, client->serial)
        : destination != client->serial ? destination : 0;
    unsigned int target = registered_service(peer, closing ? 0 : protocol);
    /* The checked local DVR owns only GUI scheduler sessions. Its private
       registration leaves the original scheduler available to other clients
       and to the DVR adapter's explicit passthrough connection. */
    if (!binding && client->guide_ui && !(session & service_session) &&
        protocol == UINT32_C(170781)) {
        unsigned int dvr = registered_service(0, UINT32_C(0x4f545244));
        if (dvr) target = dvr;
    }
    const uint32_t bound_protocol = binding ? binding->protocol : protocol;
    if(protocol==0x29f3a) {
        static unsigned int traced;
        if(traced++<32)fprintf(stderr,"OPENTE3_GRID_ROUTE source=%u target=%u ui=%d idl=%#x bytes=%zu\n",
            client->serial,target?clients[target].serial:0,client->guide_ui,
            length>=32?read_word(record+28):0,length);
    }
    if (!closing && !(session & service_session) && target && !binding) {
        binding = bus_session_bind(&sessions, client->serial, clients[target].serial,
                                   session, protocol);
        if (!binding) {
            fprintf(stderr, "OPENTE3_TVBUS_SESSIONS_FULL serial=%u\n", client->serial);
            disconnect(source);
            return;
        }
    }
    if (binding && protocol==0x16512 && !(session & service_session) &&
        length==42 && type==0x12340003 && read_word(record+28)==0x16514 &&
        read_word(record+32)==0x4b2790 && read_word(record+36)==2) {
        /* Native tuner DVR (experimental): the original scheduler also reads
           the local TIVOPVR controls (TvSchedulerSingleExplicitRequestHandler::
           DoSpigotCheck 0x1dd6458: 2501/2504-2506). */
        static int native_tuners=-1;
        if(native_tuners<0){const char *flag=getenv("OPENTE3_NATIVE_TUNERS");native_tuners=flag&&!strcmp(flag,"1");}
        binding->backend_service=(client->guide_ui||native_tuners) ? ((uint32_t)record[40]<<8)|record[41] : 0;
    }
    if(client->guide_ui && !(session & service_session))
        guide_bridge_query(client->serial,session,record,length);
    uint8_t local_reply[512];
    if (binding && binding->backend_service==3 && (session & service_session)) {
        struct timespec now;
        const uint32_t day=clock_gettime(CLOCK_REALTIME,&now)==0 && now.tv_sec>0
            ? (uint64_t)now.tv_sec/86400 : 0;
        const size_t adapted=guide_policy_reply(&guide_policy,day,record,length,local_reply,sizeof local_reply);
        if(adapted) {
            record=local_reply;length=adapted;
            fprintf(stderr,"OPENTE3_LOCAL_GUIDE_CAPABILITIES source=%u target=%u status=INSECURE\n",
                    client->serial,target?clients[target].serial:0);
        }
    }
    if (bound_protocol == UINT32_C(0x2c25))
    {
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        fprintf(stderr, "OPENTE3_SETTINGS_ROUTE us=%llu source=%u target=%u session=%#x type=%#x close=%d bytes=%zu\n",
                (unsigned long long)now.tv_sec * 1000000 + now.tv_nsec / 1000,
                client->serial, target ? clients[target].serial : 0, session, type, closing, length);
    }
    if (closing && binding)
        *binding = (struct BusSession){0};
    if (protocol == UINT32_C(0x14096) || protocol == UINT32_C(0x29b07)) {
        const uint32_t idl = type == UINT32_C(0x12340003) && length >= header_size + 8
            ? read_word(record + header_size + 4) : 0;
        fprintf(stderr, "OPENTE3_BODY_ROUTE source=%u target=%u protocol=%#x session=%#x idl=%#x bytes=%zu\n",
                client->serial, target ? clients[target].serial : 0, protocol, session, idl, length);
    }
    // IDA: ServiceConnectionStatusData::ProcessStatusBusEvent accepts this
    // original IDL status response. Trace delivery without changing its body.
    if (length >= header_size + 12 && type == UINT32_C(0x12340003) &&
        read_word(record + header_size + 4) == UINT32_C(0x298a0)) {
        fprintf(stderr, "OPENTE3_PHONEHOME_STATUS source=%u target=%u protocol=%#x session=%#x\n",
                client->serial, target ? clients[target].serial : 0, protocol, session);
    }
    if (target) {
        const uint32_t remote = session & service_session ? clients[target].serial : client->serial;
        const uint32_t remote_session = session ^ service_session;
        memcpy(record, &remote, sizeof(remote));
        memcpy(record + 4, &remote_session, sizeof(remote_session));
        if (record==local_reply && binding) {
            struct timespec now;clock_gettime(CLOCK_MONOTONIC,&now);
            struct GuideLease *lease=&guide_leases[target];
            *lease=(struct GuideLease){.client=clients[target].serial,
                .server=client->serial,.session=binding->number,.renew_at=now.tv_sec+300,.size=length};
            memcpy(lease->reply,record,length);
        }
        if(closing && guide_bridge_hold_close(clients[target].serial,session&~service_session,record,length))
            return;
        if(!clients[target].guide_ui || !(session & service_session) ||
           !guide_bridge_defer(target,clients[target].serial,session&~service_session,record,length))
            send_record(target, record, length);
    } else if (protocol && !(session & service_session)) {
        // Report an absent service via libtvbus's session close notification.
        const uint32_t closed[14] = {destination, session, 0, 32, 0, 0, message_close};
        send_record(source, closed, sizeof(closed));
    }
}

static void renew_local_guide(void)
{
    struct timespec now,utc;
    if(clock_gettime(CLOCK_MONOTONIC,&now) || clock_gettime(CLOCK_REALTIME,&utc) || utc.tv_sec<=0)
        return;
    for(unsigned int i=1;i<=max_clients;++i) {
        struct GuideLease *lease=&guide_leases[i];
        if(!lease->size) continue;
        const struct BusSession *binding=bus_session_find(&sessions,lease->client,lease->session);
        if(clients[i].serial!=lease->client || !clients[i].guide_ui || !binding ||
           binding->server!=lease->server || binding->backend_service!=3) {
            *lease=(struct GuideLease){0};continue;
        }
        uint8_t renewal[52+sizeof lease->reply];
        size_t size=guide_policy_renew(&guide_policy,(uint64_t)utc.tv_sec/86400,
                                      lease,now.tv_sec,renewal,sizeof renewal);
        if(size) {
            send_record(i,renewal,size);
            if(lease->size) {
                lease->renew_at=now.tv_sec+300;
                fprintf(stderr,"OPENTE3_LOCAL_GUIDE_RENEW client=%u status=INSECURE\n",lease->client);
            }
        }
    }
}

static void reload_local_guide(void)
{
    static uint64_t checked;
    struct timespec now,utc;
    if(clock_gettime(CLOCK_MONOTONIC,&now) || clock_gettime(CLOCK_REALTIME,&utc) || utc.tv_sec<=0)
        return;
    if(checked && (uint64_t)now.tv_sec==checked)return;
    checked=now.tv_sec;
    struct GuidePolicy next={0};
    guide_policy_read(&next,"/etc/opente3-local-guide-policy.bin",utc.tv_sec);
    if(next.expires_day==guide_policy.expires_day && next.size==guide_policy.size &&
       !memcmp(next.controls,guide_policy.controls,next.size))return;
    const int was_available=guide_policy.size!=0;
    guide_policy=next;
    for(unsigned int i=1;i<=max_clients;++i) {
        struct GuideLease *lease=&guide_leases[i];
        if(!lease->size)continue;
        const struct BusSession *binding=bus_session_find(&sessions,lease->client,lease->session);
        if(clients[i].serial!=lease->client || !clients[i].guide_ui || !binding ||
           binding->server!=lease->server || binding->backend_service!=3)continue;
        if(next.size)guide_policy_update_lease(&next,lease);
        else if(was_available) {
            uint8_t unavailable[52];
            size_t size=guide_policy_unavailable(lease,unavailable,sizeof unavailable);
            if(size)send_record(i,unavailable,size);
        }
    }
    if(next.size && guide_bridge_fd<0) {
        guide_bridge_open();
        sockets[max_clients+1]=(struct pollfd){.fd=guide_bridge_fd,.events=POLLIN};
    }
    fprintf(stderr,"OPENTE3_LOCAL_GUIDE_POLICY_RELOAD available=%d status=%s\n",next.size!=0,
            next.size ? "INSECURE" : "NO_SERVICE");
}

static void read_client(unsigned int slot)
{
    struct Client *client = &clients[slot];
    ssize_t received = recv(sockets[slot].fd, client->input + client->length,
                            sizeof(client->input) - client->length, MSG_DONTWAIT);
    if (received <= 0) {
        if (!received || (errno != EINTR && errno != EAGAIN))
            disconnect(slot);
        return;
    }
    client->length += received;
    while (client->length >= (client->serial ? header_size : greeting_size)) {
        size_t consumed;
        if (!client->serial) {
            if (read_word(client->input) != UINT32_C(0x12340001)) {
                disconnect(slot);
                return;
            }
            client->serial = next_serial++;
            const uint32_t reply[8] = {client->serial};
            send_raw(slot, reply, sizeof(reply)); /* Initial handshake is not a bus record. */
            consumed = greeting_size;
        } else {
            const uint32_t payload = read_word(client->input + 12);
            if (payload > payload_limit) {
                fprintf(stderr, "OPENTE3_TVBUS_OVERSIZE serial=%u protocol=%#x length=%u\n",
                        client->serial, read_word(client->input + 8), payload);
                disconnect(slot);
                return;
            }
            consumed = header_size + payload;
            if (client->length < consumed)
                return;
            route_record(slot, client->input, consumed);
        }
        if (sockets[slot].fd < 0)
            return;
        client->length -= consumed;
        memmove(client->input, client->input + consumed, client->length);
    }
}

static void accept_client(int listener)
{
    int fd = accept(listener, NULL, NULL);
    if (fd < 0)
        return;
    for (unsigned int i = 1; i <= max_clients; ++i) {
        if (sockets[i].fd < 0) {
            const struct timeval timeout = {1, 0};
            if (!setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout))) {
                struct ucred credentials;
                socklen_t size=sizeof credentials;
                if(!getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&credentials,&size)) {
                    char path[80],command[4096]={0};
                    snprintf(path,sizeof path,"/proc/%d/cmdline",credentials.pid);
                    FILE *process=fopen(path,"rb");
                    if(process) {
                        size_t got=fread(command,1,sizeof command-1,process);fclose(process);
                        clients[i].guide_ui=got>0 && !strcmp(command,"/tvbin/SiHost");
                        /* In Linux user translation SO_PEERCRED identifies
                           qemu-mips. Inspect its exact guest executable arg;
                           argv[0] alone identifies the translator, not SiHost. */
                        if(getenv("OPENTE3_LINUX_USER") && got>0 &&
                           !strcmp(command,"/.opente3/qemu-mips")) {
                            for(size_t at=0;at<got;at+=strlen(command+at)+1)
                                if(!strcmp(command+at,"/tvbin/SiHost"))clients[i].guide_ui=1;
                        }
                    }
                }
                sockets[i].fd = fd;
                return;
            }
            break;
        }
    }
    close(fd);
}

int main(void)
{
    struct timespec utc;
    if(clock_gettime(CLOCK_REALTIME,&utc)==0 && utc.tv_sec>0)
        guide_policy_read(&guide_policy,"/etc/opente3-local-guide-policy.bin",utc.tv_sec);
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    snprintf(address.sun_path, sizeof(address.sun_path), "/var/tmp/S_EventSwitcherSocket%d", getpid());
    int listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (listener < 0 || bind(listener, (struct sockaddr *)&address, sizeof(address)) < 0 ||
        listen(listener, 32) < 0) {
        perror("TvBus switcher");
        return 1;
    }
    for (unsigned int i = 0; i <= max_clients; ++i)
        sockets[i] = (struct pollfd){.fd = -1, .events = POLLIN};
    sockets[0].fd = listener;
    if(guide_policy.size)guide_bridge_open();
    sockets[max_clients+1]=(struct pollfd){.fd=guide_bridge_fd,.events=POLLIN};
    /* The firmware's clients use SCHED_FIFO. This adapter stands in for its
     * kernel bus, so leaving it at SCHED_OTHER starves request/reply delivery
     * during HD rendering. It blocks in poll when there is no bus work.
     */
    const struct sched_param priority = {.sched_priority = 90};
    /* musl intentionally returns ENOSYS from sched_setscheduler; use the
     * Linux syscall in this single-threaded virtual device process. */
    if (syscall(SYS_sched_setscheduler, 0, SCHED_FIFO, &priority))
        perror("TvBus adapter real-time scheduling");
    puts("OPENTE3_TVBUS_READY");
    fflush(stdout);
    for (;;) {
        int timeout=guide_bridge_has_pending() ? 5 : 1000;
        if (poll(sockets, max_clients + 2, timeout) < 0) {
            if (errno == EINTR)
                continue;
            perror("TvBus poll");
            return 1;
        }
        if (sockets[0].revents & POLLIN)
            accept_client(listener);
        for (unsigned int i = 1; i <= max_clients; ++i) {
            if (sockets[i].fd >= 0 && sockets[i].revents)
                read_client(i);
        }
        reload_local_guide();
        if(guide_policy.size) renew_local_guide();
        guide_bridge_poll();
    }
}
