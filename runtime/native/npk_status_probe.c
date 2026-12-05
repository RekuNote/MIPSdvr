/* Read the original NPK status subscription over the local TvBus transport.
   This does not change status or channel readiness. */
#include <arpa/inet.h>
#include <errno.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

int main(int argc,char **argv) {
    if(argc!=2) return 2;
    struct sockaddr_un address={.sun_family=AF_UNIX};
    if(strlen(argv[1])>=sizeof(address.sun_path)) return 2;
    strcpy(address.sun_path,argv[1]);
    int fd=socket(AF_UNIX,SOCK_STREAM,0);
    if(fd<0 || connect(fd,(void*)&address,sizeof(address))) {perror("connect");return 3;}
    uint32_t greeting[13]={htonl(0x12340001)};
    if(write(fd,greeting,sizeof greeting)!=sizeof greeting) return 4;
    uint32_t reply[8];
    if(recv(fd,reply,sizeof reply,MSG_WAITALL)!=sizeof reply) return 5;
    printf("client=%u\n",ntohl(reply[0]));
    uint32_t message[]={0,1,0x29b07,28,0x10000,0x01184589,
                       0x12340003,0x29af5,0x01ad8399,12,1,6,0};
    for(unsigned i=0;i<sizeof(message)/4;i++) message[i]=htonl(message[i]);
    if(write(fd,message,sizeof message)!=sizeof message) return 6;
    uint8_t buffer[16384]; size_t used=0;
    struct pollfd p={.fd=fd,.events=POLLIN};
    for(unsigned n=0;n<16 && poll(&p,1,1500)>0;n++) {
        ssize_t got=read(fd,buffer+used,sizeof(buffer)-used);
        if(got<=0) break;
        used+=got;
        size_t at=0;
        while(used-at>=24) {
            uint32_t length;memcpy(&length,buffer+at+12,4);length=ntohl(length)+24;
            if(length>sizeof buffer) return 7;
            if(used-at<length) break;
            for(unsigned i=0;i<length;i++) printf("%02x",buffer[at+i]);
            puts("");at+=length;
        }
        memmove(buffer,buffer+at,used-at);used-=at;
    }
    close(fd);return 0;
}
