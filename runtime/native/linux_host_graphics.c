/* Native CPU implementation of the Nexus adapter's raster operations.
 * No screen layouts, fonts, assets or navigation are implemented here. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>
#include "nexus_blend.h"
#include "nexus_copy.h"
#include "nexus_yuyv.h"
#include "nexus_heap.h"
#define HEAP_SIZE OPENTE3_NEXUS_HEAP_SIZE
static uint8_t *heap;static const char *heap_path;
static pthread_mutex_t draw_lock=PTHREAD_MUTEX_INITIALIZER;
static uint32_t be32(const void *p){uint32_t v;memcpy(&v,p,4);return ntohl(v);}
static uint16_t be16(const void *p){uint16_t v;memcpy(&v,p,2);return ntohs(v);}
static void put32(void *p,uint32_t v){v=htonl(v);memcpy(p,&v,4);}
struct Surface{uint32_t format,pixels,palette,pitch,width,height,palette_entries;};
struct Rect{int x,y,width,height;};
static int surface(uint32_t id,struct Surface *s){
    if(!id || id>1024)return 0;
    const uint8_t *p=heap+24588+(id-1)*60;
    if(!p[56])return 0;
    *s=(struct Surface){be32(p),be32(p+44),be32(p+48),be32(p+52),be16(p+8),be16(p+10),be32(p+16)};
    unsigned bytes=s->format==21?2:(s->format==15 || s->format==20)?1:4;
    if(!s->width || !s->height || !s->pitch || s->pixels<86400 ||
       s->pitch<s->width*bytes || (s->format==21 && (s->width&1)) ||
       (uint64_t)s->pixels+(uint64_t)s->pitch*s->height>HEAP_SIZE)return 0;
    return s->format==10 || s->format==11 || s->format==15 || s->format==20 || s->format==21;
}
static struct Rect rectangle(const uint8_t *p,const struct Surface *s){
    struct Rect r={(int16_t)be16(p),(int16_t)be16(p+2),be16(p+4),be16(p+6)};
    return r.width && r.height ? r : (struct Rect){0,0,s->width,s->height};
}
static uint32_t read_pixel(const struct Surface *s,int x,int y){
    const uint8_t *p=heap+s->pixels+y*s->pitch;
    switch(s->format){
    case 10:return be32(p+x*4);
    case 11:return be32(p+x*4)|0xff000000;
    case 20:return ((uint32_t)p[x]<<24)|0xffffff;
    case 15:return s->palette && p[x]<s->palette_entries && (uint64_t)s->palette+p[x]*4+4<=HEAP_SIZE ? be32(heap+s->palette+p[x]*4) : 0;
    case 21:return nexus_yuyv_pixel(p+(x&~1)*2,x&1);
    default:return 0;
    }
}
static void write_pixel(const struct Surface *s,int x,int y,uint32_t color){
    uint8_t *p=heap+s->pixels+y*s->pitch;
    switch(s->format){
    case 10:case 11:put32(p+x*4,color);break;
    case 20:p[x]=color>>24;break;
    case 15:p[x]=color;break;
    case 21:nexus_yuyv_write(p+(x&~1)*2,x&1,color);break;
    }
}
static uint32_t over(uint32_t source,uint32_t background){
    unsigned alpha=source>>24;if(!alpha || alpha==255)return alpha?source:background;
    unsigned inv=255-alpha;uint32_t color=(alpha+((background>>24)*inv+127)/255)<<24;
    for(unsigned shift=0;shift<=16;shift+=8)
        color|=((((source>>shift)&255)*alpha+((background>>shift)&255)*inv+127)/255)<<shift;
    return color;
}
static int minimum(int a,int b){return a<b?a:b;}
static int maximum(int a,int b){return a>b?a:b;}
static unsigned draw(uint32_t operation,const uint8_t *p){
    struct Surface src={0},back={0},dst;
    if(operation==1){
        if(!surface(be32(p),&dst))return 99;
        struct Rect r=rectangle(p+8,&dst);uint32_t color=be32(p+4);int replace=be32(p+16)==1;
        for(int y=maximum(r.y,0);y<minimum(r.y+r.height,dst.height);y++)
            for(int x=maximum(r.x,0);x<minimum(r.x+r.width,dst.width);x++)
                write_pixel(&dst,x,y,replace?color:over(color,read_pixel(&dst,x,y)));
        return 0;
    }
    if(operation!=2 || !surface(be32(p),&src) || !surface(be32(p+24),&dst))return 99;
    int background=be32(p+12)!=0;if(background && !surface(be32(p+12),&back))return 99;
    struct Rect from=rectangle(p+4,&src),to=rectangle(p+28,&dst),b={0};
    if(background)b=rectangle(p+16,&back);
    uint32_t words[94];for(unsigned i=0;i<94;i++)words[i]=be32(p+i*4);
    if(!words[9] && !words[10] && src.format==10 && dst.format==10 && !p[0x90] &&
       from.width==to.width && from.height==to.height){
        nexus_copy_argb(heap+dst.pixels,dst.pitch,dst.width,dst.height,heap+src.pixels,src.pitch,src.width,src.height,
            to.x,to.y,from.x,from.y,to.width,to.height);return 0;
    }
    unsigned mode=nexus_over_mode(words);
    for(int y=maximum(to.y,0);y<minimum(to.y+to.height,dst.height);y++){
        int sy=from.y+(y-to.y)*from.height/to.height;if(sy<0 || sy>=(int)src.height)continue;
        for(int x=maximum(to.x,0);x<minimum(to.x+to.width,dst.width);x++){
            int sx=from.x+(x-to.x)*from.width/to.width;if(sx<0 || sx>=(int)src.width)continue;
            uint32_t behind=0;
            if(background){int bx=b.x+(x-to.x)*b.width/to.width,by=b.y+(y-to.y)*b.height/to.height;
                if(bx>=0 && by>=0 && bx<(int)back.width && by<(int)back.height)behind=read_pixel(&back,bx,by);}
            uint32_t color=read_pixel(&src,sx,sy);
            write_pixel(&dst,x,y,mode?nexus_over_pixel(color,behind,mode):nexus_blend_pixel(words,color,behind));
        }
    }
    return 0;
}
static int receive(int fd,void *buffer,size_t size){
    size_t at=0;while(at<size){ssize_t count=read(fd,(char*)buffer+at,size-at);if(count<=0)return 0;at+=count;}return 1;
}
static void *client(void *argument){
    int fd=(int)(intptr_t)argument;uint32_t header[3];uint8_t settings[376];
    while(receive(fd,header,sizeof(header))){
        unsigned op=ntohl(header[1]),size=ntohl(header[2]);
        if(ntohl(header[0])!=0x4f544758 || (op==1?size!=24:op!=2 || size!=376) || !receive(fd,settings,size))break;
        pthread_mutex_lock(&draw_lock);
        if(!heap){int file=open(heap_path,O_RDWR);struct stat st;
            if(file>=0 && !fstat(file,&st) && st.st_size==HEAP_SIZE){
                heap=mmap(NULL,HEAP_SIZE,PROT_READ|PROT_WRITE,MAP_SHARED,file,0);if(heap==MAP_FAILED)heap=NULL;}
            if(file>=0)close(file);}
        unsigned status=heap?draw(op,settings):6;
        pthread_mutex_unlock(&draw_lock);status=htonl(status);
        if(send(fd,&status,4,MSG_NOSIGNAL)!=4)break;
    }
    close(fd);return NULL;
}
int main(int argc,char **argv){
    if(argc!=3){fputs("usage: opente3-graphics HEAP SOCKET\n",stderr);return 2;}heap_path=argv[1];
    int fd=socket(AF_UNIX,SOCK_STREAM,0);struct sockaddr_un address={.sun_family=AF_UNIX};
    if(strlen(argv[2])>=sizeof(address.sun_path))return 2;strcpy(address.sun_path,argv[2]);
    if(bind(fd,(struct sockaddr*)&address,sizeof(address)) || listen(fd,8)){perror("graphics socket");return 1;}
    puts("OPENTE3_NATIVE_GRAPHICS_READY");fflush(stdout);
    for(;;){int connection=accept(fd,NULL,NULL);if(connection<0)break;pthread_t thread;
        if(pthread_create(&thread,NULL,client,(void*)(intptr_t)connection))close(connection);else pthread_detach(thread);}
    close(fd);return 0;
}
