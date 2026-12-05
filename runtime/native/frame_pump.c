/* Export unchanged original framebuffer scanlines over a persistent local link.
 * This is a transport, not a renderer. No TiVo pixels are generated here.
 */
#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <netinet/tcp.h>
#include <unistd.h>

enum { width=1280, height=720, stride=width*4, bytes=stride*height, heap_size=48*1024*1024 };
static uint32_t word(const unsigned char *p) { uint32_t v; memcpy(&v,p,4); return ntohl(v); }
static uint16_t half(const unsigned char *p) { uint16_t v; memcpy(&v,p,2); return ntohs(v); }
static int write_all(int fd,const void *data,size_t size) {
    const unsigned char *p=data;
    while(size) {
        ssize_t n=send(fd,p,size,MSG_NOSIGNAL);
        if(n<0 && errno==EINTR) continue;
        if(n<=0) return -1;
        p+=n; size-=(size_t)n;
    }
    return 0;
}
static const unsigned char *frame(const unsigned char *heap,uint32_t *pitch) {
    const unsigned char *chosen=NULL;
    for(unsigned i=0;i<1024;i++) {
        const unsigned char *s=heap+24588+i*60;
        uint32_t format=word(s),offset=word(s+44),step=word(s+52);
        if(s[56] && !s[57] && (format==10 || format==11) && half(s+8)==width && half(s+10)==height
           && offset && step>=stride && offset+(uint64_t)step*height<=heap_size) {
            chosen=heap+offset; *pitch=step;
        }
    }
    return chosen;
}
int main(void) {
    int fd;
    while((fd=open("/run/opente3-nexus-heap",O_RDONLY))<0) sleep(1);
    const unsigned char *heap=mmap(NULL,heap_size,PROT_READ,MAP_SHARED,fd,0);
    close(fd);
    if(heap==MAP_FAILED) return 1;
    unsigned char *previous=calloc(1,bytes),*current=malloc(bytes),*packet=malloc(bytes+height*4+20);
    if(!previous || !current || !packet) return 2;
    struct sockaddr_in address={.sin_family=AF_INET,.sin_port=htons(11403)};
    inet_pton(AF_INET,"10.0.2.2",&address.sin_addr);
    for(;;) {
        int connection=socket(AF_INET,SOCK_STREAM,0);
        if(connection<0) return 3;
        int immediate=1;
        setsockopt(connection,IPPROTO_TCP,TCP_NODELAY,&immediate,sizeof(immediate));
        if(connect(connection,(struct sockaddr *)&address,sizeof(address))<0) {
            close(connection); sleep(1); continue;
        }
        int first=1;
        uint32_t observed=0;
        unsigned char request;
        while(recv(connection,&request,1,MSG_WAITALL)==1 && request=='F') {
            uint32_t pitch=0,sequence=word(heap+8);
            const unsigned char *pixels=frame(heap,&pitch);
            unsigned count=0;
            if(pixels && (first || sequence!=observed)) {
                for(unsigned row=0;row<height;row++) memcpy(current+row*stride,pixels+row*pitch,stride);
                for(unsigned row=0;row<height;row++)
                    if(first || memcmp(current+row*stride,previous+row*stride,stride)) count++;
            }
            uint32_t header[]={htonl(0x4f544631),htonl(width),htonl(height),htonl(count),htonl(sequence)};
            memcpy(packet,header,sizeof(header));
            size_t length=sizeof(header);
            if(count) for(unsigned row=0;row<height;row++) {
                if(!first && !memcmp(current+row*stride,previous+row*stride,stride)) continue;
                uint32_t index=htonl(row);
                memcpy(packet+length,&index,4);
                memcpy(packet+length+4,current+row*stride,stride);
                length+=4+stride;
            }
            // One contiguous write avoids thousands of tiny PCnet packets.
            if(write_all(connection,packet,length)) break;
            if(count) { memcpy(previous,current,bytes); first=0; }
            observed=sequence;
        }
        close(connection);
    }
}
