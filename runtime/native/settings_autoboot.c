/* Native Settings "Disable Autoboot" item (see tools/settings_autoboot.py).
 *
 * IDA 9.1, tivoapp: SiCommandFsmEvent::ProcessActionEvent (0x23dc810, and
 * its +12 thunk 0x23dc7f0 in the SiActionListener vtable) reads the menu
 * item's FSM event name from the TvModelString at +24 and dispatches it via
 * SiHostUtil::DispatchFsmEvent. Only the MIPSdvr event below is handled here;
 * every other menu action runs the original method unchanged. Data slots in
 * _ZTV17SiCommandFsmEvent are redirected; no code bytes are modified.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <netinet/in.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#define OPENTE3_AUTOBOOT_EVENT "TvSettings:DisableAutoboot"

static void (*original_action)(void*,void*);
static void (*original_action_thunk)(void*,void*);

static void *tmk_symbol(const char *name)
{
    void *handle=dlopen("/lib/libtmk.so",RTLD_LAZY);if(!handle)return NULL;
    void *symbol=dlsym(handle,name);dlclose(handle);return symbol;
}

/* POST a Settings > MIPSdvr action to the host (slirp 10.0.2.2 -> the local
 * media gateway, tools/jellyfin_media.py). Returns 1 only for HTTP 200. */
int opente3_control_request(const char *path)
{
    int fd=socket(AF_INET,SOCK_STREAM,0);if(fd<0)return 0;
    struct timeval timeout={5,0};
    setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof timeout);
    setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof timeout);
    struct sockaddr_in host;memset(&host,0,sizeof host);
    host.sin_family=AF_INET;host.sin_port=htons(11408);host.sin_addr.s_addr=htonl(0x0a000202);
    int ok=0;
    if(!connect(fd,(struct sockaddr*)&host,sizeof host)) {
        char request[160];
        int length=snprintf(request,sizeof request,"POST %s HTTP/1.0\r\nContent-Length: 0\r\n\r\n",path);
        if(length>0 && length<(int)sizeof request && send(fd,request,length,0)==length) {
            char reply[64];ssize_t count=recv(fd,reply,sizeof reply-1,0);
            if(count>12){reply[count]=0;ok=!strncmp(reply,"HTTP/1.0 200",12) || !strncmp(reply,"HTTP/1.1 200",12);}
        }
    }
    close(fd);return ok;
}

/* Settings > MIPSdvr events: request path, then the FSM event to dispatch
 * after an acknowledged request (NULL: none; the software restarts). */
static const struct { const char *event, *path, *then; } opente3_events[] = {
    {"TvSetupNetworkConnection:ConnectNow", "/control/opente3/check-connection", "global:back"},
    {"TvSetupNetworkConnection:TestConnection", "/control/opente3/check-connection", "global:back"},
    {"TvSettingsDisplayMenu:customizeDiscoveryBar", "/control/host/discovery", "opente3:reload"},
    {"TvSettingsDisplayMenu:lights", "/control/host/lights", "opente3:reload"},
    {"TvSettingsRemoteAndDevice:Storage", "/control/host/storage", "opente3:reload"},
    {"TvSettingsRemoteAndDevice:Remote", "/control/host/remote", "opente3:reload"},
    {"TvSettings:OpenTE3AudioOutput", "/control/host/audio", "opente3:reload"},
    {"TvSettings:OpenTE3ChannelNumbers", "/control/host/channel-numbers", "TvSettingsChannelMenu:channels"},
    {"TvSetupChannelSettings:OpenTE3ChannelNumbers", "/control/host/channel-numbers", "TvSetupChannelSettings:channels"},
    {"TvSettings:OpenTE3Torrents", "/control/host/torrents", "opente3:reload"},
    {"TvSettings:OpenTE3", "/control/opente3/open", "TvSettings:Recording"},
    {"TvSettings:OpenTE3HideUnavailable", "/control/opente3/hide-unavailable", "global:back"},
    {"TvSettings:OpenTE3Refresh", "/control/opente3/refresh", NULL},
    {"TvSettings:OpenTE3Restart", "/control/opente3/restart", NULL},
    {"TvSettings:OpenTE3Autoboot", "/control/opente3/desktop", "global:back"},
    {"TvSettings:OpenTE3Battery", "/control/opente3/battery", "global:back"},
    {"TvSettings:OpenTE3Autoplay", "/control/opente3/autoplay-next", "global:back"},
    {"TvSettings:OpenTE3Uhd", "/control/opente3/uhd", "global:back"},
    {"TvSettings:OpenTE3Appearance", "/control/opente3/appearance", "opente3:reload"},
    {"TvSettings:OpenTE3LocalChannels", "/control/opente3/local-channels", "opente3:reload"},
    {"TvSettings:OpenTE3DesktopPairing", "/control/opente3/desktop-pairing", "opente3:reload"},
    /* Jellyfin servers (tools/opente3_menu.py); each restarts the software. */
    /* Add: the gateway starts the setup controller, then the next SD screen
     * entry opens the original entry screen (native/first_run.c). */
    {"TvSettings:OpenTE3AddServer", "/control/opente3/add-server", "TvSettingsRecordingMenu:recordingQuality"},
    {"TvSettings:OpenTE3ProviderNames", "/control/opente3/name-providers", "TvSettingsRecordingMenu:recordingQuality"},
    {"TvSettings:OpenTE3ManageServers", "/control/opente3/manage-servers", "opente3:reload"},
    {"TvSettings:OpenTE3Menu0", "/control/opente3/menu/0", "opente3:reload"},
    {"TvSettings:OpenTE3Menu1", "/control/opente3/menu/1", "opente3:reload"},
    {"TvSettings:OpenTE3Menu2", "/control/opente3/menu/2", "opente3:reload"},
    {"TvSettings:OpenTE3Menu3", "/control/opente3/menu/3", "opente3:reload"},
    {"TvSettings:OpenTE3Menu4", "/control/opente3/menu/4", "opente3:reload"},
    {"TvSettings:OpenTE3Menu5", "/control/opente3/menu/5", "opente3:reload"},
    {"TvSettings:OpenTE3Menu6", "/control/opente3/menu/6", "opente3:reload"},
    {"TvSettings:OpenTE3Menu7", "/control/opente3/menu/7", "opente3:reload"},
    {"TvSettings:OpenTE3Menu8", "/control/opente3/menu/8", "opente3:reload"},
    {"TvSettings:OpenTE3Menu9", "/control/opente3/menu/9", "opente3:reload"},
    {"TvSettings:OpenTE3LiveTv", "/control/opente3/live-tv", NULL},
    {"TvSettings:OpenTE3Remove1", "/control/opente3/remove-1", NULL},
    {"TvSettings:OpenTE3Remove2", "/control/opente3/remove-2", NULL},
    {"TvSettings:OpenTE3Remove3", "/control/opente3/remove-3", NULL},
    {"TvSettings:OpenTE3Remove4", "/control/opente3/remove-4", NULL},
    {"TvSettings:OpenTE3Remove5", "/control/opente3/remove-5", NULL},
    {"TvSettings:DisableAutoboot", "/control/opente3/desktop", "global:back"},
};

static int handle_autoboot_item(void *command,void *action)
{
    typedef void (*Get)(void*,const void*);
    typedef const char *(*Utf8)(const void*);
    typedef void (*Destroy)(void*);
    typedef void (*Make)(void*,const char*);
    typedef void (*Dispatch)(void*,const void*,unsigned char);
    typedef void (*Consume)(void*,int);
    static Get get;static Utf8 utf8;static Destroy destroy;static Make make;static Dispatch dispatch;static Consume consume;
    if(!get)get=(Get)dlsym(RTLD_DEFAULT,"_ZN13TvModelString3GetEPK17TvModelExpression");
    if(!utf8)utf8=(Utf8)tmk_symbol("_ZNK9TmkString4Utf8Ev");
    if(!destroy)destroy=(Destroy)tmk_symbol("_ZN9TmkStringD1Ev");
    if(!make)make=(Make)tmk_symbol("_ZN9TmkStringC1EPKc");
    if(!dispatch)dispatch=(Dispatch)dlsym(RTLD_DEFAULT,"_ZN10SiHostUtil16DispatchFsmEventEP7TmkCoreRK9TmkStringb");
    if(!consume)consume=(Consume)tmk_symbol("_ZN8TmkEvent7ConsumeENS_6StatusE");
    const void *model=command?*(void**)((uint8_t*)command+24):NULL;
    if(!get || !utf8 || !destroy || !consume || !model || !action)return 0;
    uint32_t name[4]={0};get(name,model);
    const char *text=utf8(name);
    int (*live_command)(void*,const char*)=(int(*)(void*,const char*))dlsym(RTLD_DEFAULT,"opentivo_live_installer_command");
    if(live_command && live_command(command,text)){destroy(name);consume(action,1);return 1;}
    int (*library_command)(void*,const char*)=(int(*)(void*,const char*))dlsym(RTLD_DEFAULT,"opentivo_library_list_command");
    if(library_command && library_command(command,text)){destroy(name);consume(action,1);return 1;}
    int match=-1;
    for(unsigned i=0;text && i<sizeof opente3_events/sizeof *opente3_events;i++)
        if(!strcmp(text,opente3_events[i].event)){match=(int)i;break;}
    destroy(name);
    if(match<0)return 0;
    int done=opente3_control_request(opente3_events[match].path);
    fprintf(stderr,"OPENTE3_SETTINGS_ACTION %s acknowledged=%d\n",opente3_events[match].path,done);
    /* SiButton falls back to Consume(error=2) when its command leaves this
     * action pending. Use the real method: OnConsumed propagates success=1
     * to the originating key and selects its normal sound before navigation.
     * Writing only the status word would skip that parent propagation. */
    consume(action,done?1:2);
    const char *then=opente3_events[match].then;
    if(done && !strcmp(opente3_events[match].path,"/control/host/channel-numbers")) {
        /* Stay inside the original Channels FSM. Its existing Channel List
         * transition creates the request redirected by the armed native list
         * adapter. Back therefore returns naturally to Channels Settings. */
        int (*library_arm)(void)=(int(*)(void))dlsym(RTLD_DEFAULT,"opentivo_library_list_arm");
        if(!library_arm || !library_arm())return 1;
    } else if(done && !strncmp(opente3_events[match].event,"TvSettings:OpenTE3Menu",21) &&
       opente3_control_request("/control/opente3/input-arm")){
        void (*arm)(void)=(void(*)(void))dlsym(RTLD_DEFAULT,"opentivo_first_run_arm");
        if(arm){arm();then="TvSettingsRecordingMenu:recordingQuality";}
    } else if(done && (!strncmp(opente3_events[match].event,"TvSettings:OpenTE3Menu",21) ||
              !strcmp(opente3_events[match].event,"TvSettings:OpenTE3LocalChannels") ||
              !strcmp(opente3_events[match].event,"TvSettings:OpenTE3Appearance") ||
              !strcmp(opente3_events[match].event,"TvSettings:OpenTE3Torrents") ||
              !strcmp(opente3_events[match].event,"TvSettings:OpenTE3DesktopPairing"))){
        int (*library_arm)(void)=(int(*)(void))dlsym(RTLD_DEFAULT,"opentivo_library_list_arm");
        if(library_arm && library_arm())then="TvSettingsRecordingMenu:recordingQuality";
    }
    if(done && (!strcmp(opente3_events[match].event,"TvSettings:OpenTE3AddServer") ||
                !strcmp(opente3_events[match].event,"TvSettings:OpenTE3ProviderNames"))) {
        void (*arm)(void)=(void(*)(void))dlsym(RTLD_DEFAULT,"opentivo_first_run_arm");
        if(!arm){fprintf(stderr,"OPENTE3_ADD_SERVER no_entry_screen\n");return 1;}
        arm();
    }
    if(done && then && make && dispatch) {
        uint32_t next[4]={0};
        if(!strcmp(then,"opente3:reload")) {
            make(next,"global:back");dispatch(command,next,0);destroy(next);
            /* The gateway waits for the Settings parent before re-entry. */
        } else {make(next,then);dispatch(command,next,0);destroy(next);}
    }
    return 1;
}

static void autoboot_action(void *command,void *event)
{
    if(handle_autoboot_item(command,event))return;
    original_action(command,event);
}

static void autoboot_action_thunk(void *listener,void *event)
{
    if(handle_autoboot_item((uint8_t*)listener-12,event))return;
    original_action_thunk(listener,event);
}

__attribute__((constructor)) static void install_settings_autoboot(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    uintptr_t *table=dlsym(RTLD_DEFAULT,"_ZTV17SiCommandFsmEvent");
    void *method=dlsym(RTLD_DEFAULT,"_ZN17SiCommandFsmEvent18ProcessActionEventEP13SiActionEvent");
    void *thunk=dlsym(RTLD_DEFAULT,"_ZThn12_N17SiCommandFsmEvent18ProcessActionEventEP13SiActionEvent");
    if(!table || (uintptr_t)method!=0x23dc810 || (uintptr_t)thunk!=0x23dc7f0)return;
    long page_size=sysconf(_SC_PAGESIZE);unsigned replaced=0;
    for(unsigned i=0;i<16;i++) {
        void *replacement=NULL;
        if(table[i]==(uintptr_t)method){original_action=method;replacement=(void*)autoboot_action;}
        else if(table[i]==(uintptr_t)thunk){original_action_thunk=thunk;replacement=(void*)autoboot_action_thunk;}
        if(!replacement)continue;
        uintptr_t page=(uintptr_t)(table+i)&~((uintptr_t)page_size-1);
        if(mprotect((void*)page,page_size,PROT_READ|PROT_WRITE))continue;
        table[i]=(uintptr_t)replacement;replaced++;
    }
    fprintf(stderr,"OPENTE3_SETTINGS_AUTOBOOT_HOOK slots=%u\n",replaced);
}
