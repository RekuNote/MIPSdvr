/* Diagnostic only: metadata layout verified with original libtrio in IDA. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
struct Definition {uint32_t count;const char **names;};
int Opente3enums_Init(void *unused)
{
    (void)unused;
    const uintptr_t addresses[]={0x2c6d92b0,0x2b3dbe20,0x2c67cc50,0x2c67cb2c,0x2c679dfc};
    for(unsigned i=0;i<sizeof(addresses)/sizeof(addresses[0]);i++){
        Dl_info info;if(dladdr((void*)addresses[i],&info))
            fprintf(stderr,"LIB_LOCATION %#lx %s +%#lx\n",(unsigned long)addresses[i],info.dli_fname,
                (unsigned long)(addresses[i]-(uintptr_t)info.dli_fbase));
    }
    struct Definition **definitions=dlsym(RTLD_DEFAULT,"_ZN4trio6Schema9vEnumDefGE");
    FILE *out=fopen("/run/opente3-trio-enums.txt","w");if(!out || !definitions)return 1;
    const unsigned ids[]={698,700,716,1879,2036};
    for(unsigned i=0;i<sizeof(ids)/sizeof(ids[0]);i++){
        struct Definition *definition=definitions[ids[i]];
        if(!definition || definition->count>256)continue;
        for(unsigned n=0;n<definition->count;n++)if(definition->names[n])
            fprintf(out,"%u %u %.200s\n",ids[i],n,definition->names[n]);
    }
    fclose(out);return 0;
}
