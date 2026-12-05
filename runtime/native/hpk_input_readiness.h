/* Original clear-RF recovery for an RCS whose advertised streams all have
 * invalid PIDs. NpkSetPmtPids22e2a70 skips those entries but retains the count;
 * HPK then sees NONE/PID-1 and Startcc328 fails0x230003 before Nexus starts.
 * Use the original zero-stream confirmation instead of starting that input.
 * Never alter an IDL, fabricate PIDs, enable allpass or suppress an assertion. */
#ifndef OPENTE3_HPK_INPUT_READINESS_H
#define OPENTE3_HPK_INPUT_READINESS_H

#ifndef HPK_READY_POINTER
#define HPK_READY_POINTER(value) ((void *)(uintptr_t)(value))
#endif

struct HpkInputReadinessOps {
    int (*authorized)(void);
    uint32_t (*kind)(const void *);
    void (*original)(void *,const void *);
    void (*confirm)(void *,uint32_t);
    uint32_t source_vtable;
};
static struct HpkInputReadinessOps hpk_input_readiness_ops;

static uint32_t hpk_ready_word(const void *object,unsigned offset)
{uint32_t value;memcpy(&value,(const uint8_t*)object+offset,4);return value;}
static uint16_t hpk_ready_short(const void *object,unsigned offset)
{uint16_t value;memcpy(&value,(const uint8_t*)object+offset,2);return value;}
static void *hpk_ready_pointer(const void *object,unsigned offset)
{return HPK_READY_POINTER(hpk_ready_word(object,offset));}

static int hpk_input_empty_pid_map(void *source,const void *rcs,
                                 const struct HpkInputReadinessOps *ops)
{
    if(!source || !rcs || !ops->authorized || !ops->kind || !ops->confirm ||
       !ops->source_vtable || !ops->authorized() || ops->kind(rcs)!=170810 ||
       hpk_ready_word(source,0)!=ops->source_vtable)return 0;
    /* These are the same current-tune/input fields checked by original
     * ProcessNpkStatus251e428 before ProcessRecordChannelStatus251d504. */
    uint32_t input=hpk_ready_word(source,88);
    void *tune=hpk_ready_pointer(source,176);
    if(input>=4 || !((uint8_t*)source)[154] || ((uint8_t*)source)[464] ||
       ((uint8_t*)source)[5008] || !tune || hpk_ready_word(source,240)>1 ||
       hpk_ready_word(source,244)!=0 || input!=hpk_ready_word(rcs,16) ||
       hpk_ready_word(tune,12)!=hpk_ready_word(rcs,20))return 0;
    /* This exact virtual-RF failure reports interface4 (the original analog
     * fallback), as proven by its ConfigAndStart log. Other frontend types
     * retain their original paths, as do PlanY/allpass and active inputs. */
    uint32_t status=hpk_ready_word(rcs,32),transport=hpk_ready_word(rcs,40);
    if(hpk_ready_word(rcs,28)!=4 || (status!=0 && status!=12) ||
       transport==6 || transport==8 || hpk_ready_short(rcs,38)!=0)return 0;
    unsigned count=hpk_ready_short(rcs,54);
    void *entries=hpk_ready_pointer(rcs,48);
    if(!count || count>50 || !entries)return 0;
    for(unsigned index=0;index<count;index++) {
        void *entry=hpk_ready_pointer(entries,index*4);
        if(!entry || ops->kind(entry)!=170817)return 0;
        void *stream=hpk_ready_pointer(entry,16);
        if(!stream || ops->kind(stream)!=164013)return 0;
        unsigned pid=hpk_ready_short(stream,18);
        /* Exact original NpkSetPmtPids validation: only2..8190 survive. */
        if(pid>=2 && pid<0x1fff)return 0;
    }
    return 1;
}

static void hpk_configure_ready_input(void *source,const void *rcs)
{
    const struct HpkInputReadinessOps *ops=&hpk_input_readiness_ops;
    if(!hpk_input_empty_pid_map(source,rcs,ops)) {
        ops->original(source,rcs);return;
    }
    /* Original ConfigAndStartHpkInput22e884c takes this same action for a
     * zero-stream map. It creates/sends its genuine confirmation and releases
     * that owned message. Incoming RCS and source remain untouched. */
    ops->confirm(source,hpk_ready_word(rcs,20));
    static unsigned traced;
    if(__atomic_fetch_add(&traced,1,__ATOMIC_RELAXED)<8)
        fprintf(stderr,"OPENTE3_HPK_INPUT_DEFER invalid_pid_map=1 input=%u\n",
                hpk_ready_word(source,88));
}

#ifndef HPK_INPUT_READINESS_FIXTURE
static int hpk_input_readiness_authorized(void)
{
    const char *mode=getenv("OPENTE3_LINUX_USER");
    return mode && !strcmp(mode,"1") && native_live_tuners_enabled() &&
           !access("/run/opente3-jellyfin-live-tv-authorized",F_OK);
}

__attribute__((constructor)) static void install_hpk_input_readiness(void)
{
    if(!getenv("OPENTE3_LINUX_USER"))return;
    const char *configure="_ZN22TvMomHpkTsSwitchSource22ConfigAndStartHpkInputEPK27TvNpkRecordChannelStatusTmk";
    const char *confirm="_ZN25TvMomTuneableSwitchSource23SendNullRcsConfirmationEm";
    void *original=dlsym(RTLD_DEFAULT,configure),*confirmation=dlsym(RTLD_DEFAULT,confirm);
    uint32_t *vtable=dlsym(RTLD_DEFAULT,"_ZTV22TvMomHpkTsSwitchSource");
    if((uintptr_t)original!=0x22e884c || (uintptr_t)confirmation!=0x251d40c ||
       (uintptr_t)vtable!=0x2de4f20 || vtable[2+108/4]!=0x22e884c)return;
    hpk_input_readiness_ops.kind=firmware_symbol("/lib/libtvbustmk.so","_ZNK14TvIdlStructTmk11IdlStructIdEv");
    if(!hpk_input_readiness_ops.kind)return;
    hpk_input_readiness_ops.authorized=hpk_input_readiness_authorized;
    hpk_input_readiness_ops.original=original;hpk_input_readiness_ops.confirm=confirmation;
    hpk_input_readiness_ops.source_vtable=0x2de4f28;
    unsigned got=redirect_got(0x22e884c,(uintptr_t)hpk_configure_ready_input);
    unsigned methods=redirect_section(0x22e884c,(uintptr_t)hpk_configure_ready_input,".data.rel.ro");
    fprintf(stderr,"OPENTE3_HPK_INPUT_READINESS got=%u virtual=%u\n",got,methods);
}
#endif
#endif
