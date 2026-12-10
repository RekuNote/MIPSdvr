/* Real first-run HTTP headers must fit before the small native kind output.
 * Run against an isolated FirstRun HTTP server; no firmware or mounts needed. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <assert.h>
#include <sys/socket.h>
#include <stdlib.h>
#include <string.h>
static unsigned fixture_port;
static int fixture_connect(int fd,const struct sockaddr *address,socklen_t size){
    struct sockaddr_in local=*(const struct sockaddr_in*)address;
    local.sin_addr.s_addr=htonl(INADDR_LOOPBACK);local.sin_port=htons(fixture_port);
    return connect(fd,(const struct sockaddr*)&local,size);
}
#define connect fixture_connect
#include "../native/first_run.c"
#undef connect
int main(int argc,char **argv){
    assert(argc==3);fixture_port=(unsigned)strtoul(argv[1],NULL,10);assert(fixture_port>0 && fixture_port<65536);
    setenv("OPENTE3_FIRST_RUN_NATIVE","1",1);unsetenv("OPENTIVO_LIVE_INSTALLER");
    char kind[8]={0};assert(wizard_screen(kind,sizeof kind));assert(!strcmp(kind,argv[2]));
    char too_small[3]={0};assert(!wizard_screen(too_small,sizeof too_small));
    unsetenv("OPENTE3_FIRST_RUN_NATIVE");assert(!wizard_screen(kind,sizeof kind));
    setenv("OPENTE3_FIRST_RUN_NATIVE","1",1);setenv("OPENTIVO_LIVE_INSTALLER","1",1);
    assert(!wizard_screen(kind,sizeof kind));return 0;
}
