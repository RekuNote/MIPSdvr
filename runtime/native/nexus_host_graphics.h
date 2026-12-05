/* Run hardware raster operations on the Linux host, preserving the firmware
 * surface bytes and the same blend equations as the portable Nexus backend. */
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <errno.h>
static int host_graphics(uint32_t operation,const void *settings,uint32_t length)
{
    static int connection=-1;static pid_t owner;
    static pthread_mutex_t lock=PTHREAD_MUTEX_INITIALIZER;
    if(!getenv("OPENTE3_HOST_GRAPHICS"))return -1;
    pthread_mutex_lock(&lock);
    if(owner!=getpid()){if(connection>=0)close(connection);connection=-1;owner=getpid();}
    if(connection<0){
        connection=socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0);
        struct sockaddr_un address={.sun_family=AF_UNIX};
        strcpy(address.sun_path,"/run/opente3-host-graphics.sock");
        if(connection<0 || connect(connection,(struct sockaddr*)&address,sizeof(address))){
            if(connection>=0)close(connection);connection=-1;pthread_mutex_unlock(&lock);return -1;
        }
        struct timeval timeout={2,0};setsockopt(connection,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof(timeout));
    }
    const uint32_t header[]={UINT32_C(0x4f544758),operation,length};
    const void *parts[]={header,settings};const size_t sizes[]={sizeof(header),length};
    int failed=0;
    for(unsigned part=0;part<2 && !failed;part++){
        const char *at=parts[part];size_t remaining=sizes[part];
        while(remaining){ssize_t sent=send(connection,at,remaining,MSG_NOSIGNAL);
            if(sent<0 && errno==EINTR)continue;
            if(sent<=0){failed=1;break;}at+=sent;remaining-=sent;}
    }
    uint32_t response=6;size_t got=0;
    while(!failed && got<sizeof(response)){
        ssize_t count=recv(connection,(char*)&response+got,sizeof(response)-got,0);
        if(count<0 && errno==EINTR)continue;
        if(count<=0){failed=1;break;}got+=count;
    }
    if(failed){close(connection);connection=-1;response=6;}
    pthread_mutex_unlock(&lock);return response==99 ? -1 : (int)response;
}
