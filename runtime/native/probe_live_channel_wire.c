/* Decode an original NPK wire record with the firmware's own unmarshaller. */
#include "jellyfin_media.c"
int Probe_Init(void *unused)
{
    (void)unused;
    typedef void *(*Pool)(void);
    typedef void (*Release)(void*);
    Pool pool=dlsym(RTLD_DEFAULT,"_ZN7TmkInit14GetMainMempoolEv");
    Release release=(Release)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    if(!pool || !release)return 1;
    void *channel=read_native_channel(pool(),1,0);
    if(!channel)return 1;
    uint32_t number;memcpy(&number,(uint8_t*)channel+60,4);
    fprintf(stderr,"OPENTE3_CHANNEL_WIRE_ROUNDTRIP number=%u present=%u\n",number&65535,((uint8_t*)channel)[56]);
    release(channel);return number!=1;
}
