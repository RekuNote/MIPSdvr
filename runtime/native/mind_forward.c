/* Byte-transparent local RPC forwarding. Retry only before a connection
 * exists, without consuming stdin; never replay an application command. */
#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <signal.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

struct buffer { unsigned char data[65536];size_t at,end;int eof; };
static int retry_error(void){return errno==EAGAIN||errno==EWOULDBLOCK||errno==EINTR;}
static int nonblock(int fd){int flags=fcntl(fd,F_GETFL);return flags<0?-1:fcntl(fd,F_SETFL,flags|O_NONBLOCK);}
static int64_t now_ms(void){struct timespec t;if(clock_gettime(CLOCK_MONOTONIC,&t))return -1;return (int64_t)t.tv_sec*1000+t.tv_nsec/1000000;}
static int connect_initial(const struct sockaddr_in *address){
 int64_t first=now_ms();if(first<0)return -1;int64_t until=first+15000;
 do {
  int fd=socket(AF_INET,SOCK_STREAM,0);if(fd<0)return -1;
  if(nonblock(fd)){close(fd);return -1;}
  int status=connect(fd,(const struct sockaddr*)address,sizeof *address);
  if(!status)return fd;
  if(errno==EINPROGRESS){
   struct pollfd p={fd,POLLOUT,0};int ready=poll(&p,1,200),error=0;socklen_t size=sizeof error;
   if(ready>0&&!getsockopt(fd,SOL_SOCKET,SO_ERROR,&error,&size)&&!error)return fd;
  }
  close(fd);struct timespec pause={0,100000000};nanosleep(&pause,NULL);
 }while(now_ms()<until);
 return -1;
}
static int fill(int fd,struct buffer *b){
 if(b->at){memmove(b->data,b->data+b->at,b->end-b->at);b->end-=b->at;b->at=0;}
 ssize_t n=read(fd,b->data+b->end,sizeof b->data-b->end);
 if(n>0)b->end+=(size_t)n;
 else if(!n)b->eof=1;
 else if(!retry_error())return -1;
 return 0;
}
static int drain(int fd,struct buffer *b){
 ssize_t n=write(fd,b->data+b->at,b->end-b->at);
 if(n>0){b->at+=(size_t)n;if(b->at==b->end)b->at=b->end=0;}
 else if(n<0&&!retry_error())return -1;
 return 0;
}
int main(int argc,char **argv){
 struct sockaddr_in address;memset(&address,0,sizeof address);address.sin_family=AF_INET;
 if(argc!=3||inet_pton(AF_INET,argv[1],&address.sin_addr)!=1)return 64;
 char *end;long port=strtol(argv[2],&end,10);if(*end||port<1||port>65535)return 64;
 address.sin_port=htons((uint16_t)port);signal(SIGPIPE,SIG_IGN);
 int fd=connect_initial(&address);if(fd<0){fputs("Local RPC connection did not become ready\n",stderr);return 1;}
 if(nonblock(STDIN_FILENO)||nonblock(STDOUT_FILENO)){close(fd);return 2;}
 struct buffer out={0},in={0};int write_closed=0,status=0;
 while(!in.eof||in.end){
  if(out.eof&&!out.end&&!write_closed){shutdown(fd,SHUT_WR);write_closed=1;}
  struct pollfd p[3]={{!out.eof&&out.end<sizeof out.data?STDIN_FILENO:-1,POLLIN,0},
   {fd,(!in.eof&&in.end<sizeof in.data?POLLIN:0)|(out.end?POLLOUT:0),0},
   {STDOUT_FILENO,in.end?POLLOUT:0,0}};
  if(poll(p,3,-1)<0){if(errno==EINTR)continue;status=2;break;}
  if((p[0].revents&(POLLIN|POLLHUP))&&!out.eof&&out.end<sizeof out.data&&fill(STDIN_FILENO,&out)){status=2;break;}
  if((p[1].revents&(POLLIN|POLLHUP))&&!in.eof&&in.end<sizeof in.data&&fill(fd,&in)){status=2;break;}
  if((p[1].revents&POLLOUT)&&out.end&&drain(fd,&out)){status=2;break;}
  if((p[2].revents&POLLOUT)&&in.end&&drain(STDOUT_FILENO,&in)){status=2;break;}
  if((p[0].revents|p[1].revents|p[2].revents)&(POLLERR|POLLNVAL)){status=2;break;}
 }
 close(fd);return status;
}
