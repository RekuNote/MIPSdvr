/* Present the laptop's Wi-Fi to the firmware as a TiVo wireless adapter.
 *
 * tivoapp 20.7.4d: TvSystemLinuxNetworkInterface's constructor (0x17d0b14)
 * asks TvSystemPolicy::GetInterfaceDetails (0x1857148) for the interface's
 * medium (4 wired, 5 802.11, 12 DOCSIS, 13 MoCA); for 802.11 the
 * TvSystemLinuxNetwork80211Interface (0x17de940) picks its backend from
 * TvSystemPolicy::GetWirelessInterface (0x1856690: 1 WLC, 2 Hornet, 3 Wext,
 * 4 wpa_supplicant).
 *
 * When the laptop is on Wi-Fi (/etc/opente3-host-network.json says so), eth0
 * is reported as medium 5 with the wpa_supplicant backend. tools/wifi_bridge.py
 * answers that wpa_supplicant control socket from NetworkManager, so the
 * firmware's own Wi-Fi status, network list and password screens drive the
 * real Wi-Fi. Only GOT entries that dispatch to the two policy functions
 * change; every other interface keeps the original answers.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#define GET_INTERFACE_DETAILS 0x1857148u
#define GET_WIRELESS_INTERFACE 0x1856690u
#define GOT_START 0x2e21000u
#define GOT_SIZE 0x110f94u
#define MEDIUM_80211 5
#define WIRELESS_WPA_SUPPLICANT 4

typedef int (*details_fn)(const char *, unsigned char *, int *, unsigned long *);
static details_fn original_details;

static int host_is_wifi(void)
{
    static int known = -1;
    if(known >= 0)return known;
    known = 0;
    int fd = open("/etc/opente3-host-network.json", O_RDONLY);
    if(fd < 0)return known;
    char text[1024];
    ssize_t n = read(fd, text, sizeof text - 1);
    close(fd);
    if(n > 0){text[n] = 0;known = strstr(text, "\"type\": \"wifi\"") != NULL;}
    return known;
}

static int interface_details(const char *name, unsigned char *builtin, int *medium, unsigned long *flags)
{
    int found = original_details(name, builtin, medium, flags);
    if(found && name && !strcmp(name, "eth0") && medium && *medium == 4 && host_is_wifi())
        *medium = MEDIUM_80211;
    return found;
}

static int wireless_interface(void)
{
    return WIRELESS_WPA_SUPPLICANT;
}

/* Settings > Network > Change network settings (SetupChangeNetworkSettings::
 * Assemble, 0xe43be0) offers the firmware's own Wi-Fi setup ("wireless":
 * network list and password) only when TvHwCap::FHasInternalWiFiAdapter() is
 * true, and the TiVo Wireless N bridge (WPS/PC setup, "nada") when
 * TvHwCap::FSupportsNada() is. The laptop's Wi-Fi is an internal adapter. */
static int has_internal_wifi(void) { return 1; }
static int supports_nada(void) { return 0; }

/* TvSystemLinux80211WpaSupplicantInterface::StartSupplicant (0x17eba78)
 * queries the adapter with the driver-private ioctl 0x89fd on an AF_INET
 * socket before starting wpa_supplicant, and gives up when it fails (as it
 * does for the virtual eth0: "ioctl unsupported -1"). Answer only that
 * request; the caller's zeroed buffer selects the default driver. */
#define WIFI_PRIVATE_IOCTL 0x89fdu
typedef int (*ioctl_fn)(int, unsigned long, void *);
static ioctl_fn original_ioctl;

static int wifi_ioctl(int fd, unsigned long request, void *argument)
{
    if(request == WIFI_PRIVATE_IOCTL)return 0;
    return original_ioctl(fd, request, argument);
}

/* The original SendDHCPDiscover (0x17e2478) uses an aligned lw on the IP
 * header at Ethernet offset 14 (PC 0x17e2520). Real TiVo kernels repaired
 * that access; user-mode MIPS translation raises SIGBUS instead. Keep its
 * original packet listener/verification flow, building only this transport
 * packet with byte accesses. NetworkManager still performs Wi-Fi auth. */
static void wifi_put16(unsigned char *p,unsigned value)
{p[0]=(unsigned char)(value>>8);p[1]=(unsigned char)value;}
static unsigned wifi_checksum(const unsigned char *p,unsigned size)
{
    unsigned sum=0;
    while(size>=2){sum+=((unsigned)p[0]<<8)|p[1];p+=2;size-=2;}
    if(size)sum+=(unsigned)p[0]<<8;
    while(sum>>16)sum=(sum&65535)+(sum>>16);
    return (~sum)&65535;
}
static unsigned wifi_discover_packet(unsigned char *packet,unsigned capacity,
                                     const unsigned char *mac,uint32_t transaction)
{
    const unsigned size=286;
    if(capacity<size || !mac)return 0;
    memset(packet,0,size);memset(packet,255,6);memcpy(packet+6,mac,6);
    wifi_put16(packet+12,0x0800);
    unsigned char *ip=packet+14,*udp=ip+20,*bootp=udp+8;
    ip[0]=0x45;ip[1]=0x10;wifi_put16(ip+2,size-14);ip[8]=16;ip[9]=17;
    memset(ip+16,255,4);wifi_put16(ip+10,wifi_checksum(ip,20));
    wifi_put16(udp,68);wifi_put16(udp+2,67);wifi_put16(udp+4,size-34);
    /* IPv4 permits a zero UDP checksum. BOOTP request, Ethernet, six-byte MAC. */
    bootp[0]=1;bootp[1]=1;bootp[2]=6;
    bootp[4]=(unsigned char)(transaction>>24);bootp[5]=(unsigned char)(transaction>>16);
    bootp[6]=(unsigned char)(transaction>>8);bootp[7]=(unsigned char)transaction;
    wifi_put16(bootp+10,0x8000);memcpy(bootp+28,mac,6);
    bootp[236]=99;bootp[237]=130;bootp[238]=83;bootp[239]=99;
    bootp[240]=53;bootp[241]=1;bootp[242]=1;bootp[243]=255;
    return size;
}
static size_t wifi_send_discover(void *self)
{
    void *info=*((void**)self+5),*fd_object=*((void**)self+6);
    void *record=info?*(void**)((unsigned char*)info+44):NULL;
    if(!record || !fd_object || *(uint16_t*)((unsigned char*)record+62)!=6)return 1;
    unsigned char *mac=(unsigned char*)record+56;
    if(*((unsigned char*)record+67))mac=*(unsigned char**)mac;
    static uint32_t sequence=0x4f540000;
    unsigned char packet[286];
    unsigned size=wifi_discover_packet(packet,sizeof packet,mac,++sequence^(uint32_t)getpid());
    if(!size)return 1;
    int fd=*(int*)((unsigned char*)fd_object+12);
    return write(fd,packet,size)==(ssize_t)size?0:1;
}

__attribute__((constructor)) static void install_network_wifi(void)
{
    if(!getenv("OPENTE3_LINUX_USER") || !host_is_wifi())return;
    void *details = dlsym(RTLD_DEFAULT, "_ZN14TvSystemPolicy19GetInterfaceDetailsEPKcPbP21TvSystemNetworkMediumPm");
    void *wireless = dlsym(RTLD_DEFAULT, "_ZN14TvSystemPolicy20GetWirelessInterfaceEv");
    if((uintptr_t)details != GET_INTERFACE_DETAILS || (uintptr_t)wireless != GET_WIRELESS_INTERFACE)
        return;  /* only this tivoapp */
    long size = sysconf(_SC_PAGESIZE);
    uintptr_t first = GOT_START & ~((uintptr_t)size - 1);
    if(mprotect((void *)first, (GOT_START + GOT_SIZE) - first, PROT_READ | PROT_WRITE))return;
    original_details = (details_fn)details;
    original_ioctl = (ioctl_fn)dlsym(RTLD_DEFAULT, "ioctl");
    void *internal = dlsym(RTLD_DEFAULT, "_ZN7TvHwCap23FHasInternalWiFiAdapterEv");
    void *nada = dlsym(RTLD_DEFAULT, "_ZN7TvHwCap13FSupportsNadaEv");
    void *discover=dlsym(RTLD_DEFAULT,"_ZN27TvSystemLinuxPacketListener16SendDHCPDiscoverEv");
    if((uintptr_t)discover!=0x17e2478u)return;
    unsigned a = 0, b = 0, c = 0, e = 0, packets = 0;
    for(uintptr_t *slot = (uintptr_t *)GOT_START; slot < (uintptr_t *)(GOT_START + GOT_SIZE); slot++){
        if(*slot == (uintptr_t)details){*slot = (uintptr_t)interface_details;a++;}
        else if(*slot == (uintptr_t)wireless){*slot = (uintptr_t)wireless_interface;b++;}
        else if(original_ioctl && *slot == (uintptr_t)original_ioctl){*slot = (uintptr_t)wifi_ioctl;c++;}
        else if(internal && *slot == (uintptr_t)internal){*slot = (uintptr_t)has_internal_wifi;e++;}
        else if(nada && *slot == (uintptr_t)nada){*slot = (uintptr_t)supports_nada;e++;}
        else if(*slot==(uintptr_t)discover){*slot=(uintptr_t)wifi_send_discover;packets++;}
    }
    fprintf(stderr, "OPENTE3_NETWORK_WIFI_HOOK details=%u wireless=%u ioctl=%u caps=%u packets=%u\n", a, b, c, e, packets);
}
