/* Virtual CableCARD endpoint: the machine has one empty card slot.
 * IDA: NetAppControllerPodappHandler::HandleFdEvent (0x22662e8)
 * reads a 12-byte big-endian header, followed by header[8:12] bytes.
 * HandlePodappMessage dispatches type 0x1001 to HandlePodStatusReport.
 * Its three payload bytes are module status, detail and copy protection.
 * Status zero is absent; DefinitivePodInsertionState returns definitive
 * absence (2) when every slot has that status. No encrypted services exist.
 */
#include <arpa/inet.h>
#include <errno.h>
#include <stdint.h>
#include <poll.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

static int receive_all(int fd, void *data, size_t size)
{
    unsigned char *next = data;
    while (size) {
        ssize_t got = recv(fd, next, size, 0);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0) return 0;
        next += got;
        size -= got;
    }
    return 1;
}

static int send_all(int fd, const void *data, size_t size)
{
    const unsigned char *next = data;
    while (size) {
        ssize_t sent = send(fd, next, size, MSG_NOSIGNAL);
        if (sent < 0 && errno == EINTR) continue;
        if (sent <= 0) return 0;
        next += sent;
        size -= sent;
    }
    return 1;
}

static int report_empty_slot(int fd)
{
    const unsigned char status[] = {0x10,1, 0,0, 0,0,0,0, 0,0,0,3, 0,0,0};
    /* IDA 0x2251a04 reads seven bytes from SDV_STATUS_REPORT (0x2001).
       Zero connection/error fields report the absent tuning adapter. */
    const unsigned char resolver[] = {0x20,1, 0,0, 0,0,0,0, 0,0,0,7, 0,0,0,0,0,0,0};
    return send_all(fd, status, sizeof(status)) && send_all(fd, resolver, sizeof(resolver));
}

int main(int argc, char **argv)
{
    struct sockaddr_un address = {.sun_family = AF_UNIX, .sun_path = "/var/tmp/.podapp"};
    if (argc == 2) {
        if (strlen(argv[1]) >= sizeof(address.sun_path)) return 2;
        strcpy(address.sun_path, argv[1]);
    } else if (argc != 1) return 2;
    int listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (listener < 0 || bind(listener, (const struct sockaddr *)&address, sizeof(address)) < 0 ||
        listen(listener, 2) < 0) {
        perror("Offline CableCARD socket");
        return 1;
    }
    puts("OPENTE3_POD_SOCKET_READY");
    fflush(stdout);
    for (;;) {
        int connection = accept(listener, NULL, NULL);
        if (connection < 0) {
            if (errno == EINTR)
                continue;
            perror("Offline CableCARD accept");
            return 1;
        }
        /* Status reports are asynchronous, including the initial report. */
        if (report_empty_slot(connection)) {
            unsigned char header[12], data[1024];
            int initialized = 0;
            for (;;) {
                struct pollfd pending = {.fd=connection, .events=POLLIN};
                int ready = poll(&pending, 1, 5000);
                if (ready < 0 && errno == EINTR) continue;
                if (ready < 0) break;
                if (!ready) {
                    if (!initialized && !report_empty_slot(connection)) break;
                    continue;
                }
                if (!receive_all(connection, header, sizeof(header))) break;
                uint32_t length;
                memcpy(&length, header + 8, sizeof(length));
                length = ntohl(length);
                if (length > 1024 * 1024) break;
                while (length) {
                    size_t take = length < sizeof(data) ? length : sizeof(data);
                    if (!receive_all(connection, data, take)) goto disconnected;
                    length -= take;
                }
                /* Retain framing even for unsupported hardware requests. */
                printf("OPENTE3_POD_REQUEST type=%u slot=%u\n",
                       header[0] * 256u + header[1], header[2] * 256u + header[3]);
                fflush(stdout);
                if (header[0] == 0 && header[1] == 0) {
                    /* The controller's type-0 reset expects type-1 complete.
                       Preserve its slot and transaction fields. */
                    header[1] = 1;
                    memset(header + 8, 0, 4);
                    if (!send_all(connection, header, sizeof(header)) ||
                        !report_empty_slot(connection)) break;
                    initialized = 1;
                }
                if (header[0] == 0x20 && header[1] == 0 &&
                    !report_empty_slot(connection)) break;
            }
        }
disconnected:
        close(connection);
    }
}
