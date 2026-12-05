/* Read-only inspection of the original runtime's schema registry.
 * EnumDef ABI verified in IDA, trio::TrioUtil::EnumNumberToName 0x2673e0. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
int Probe_Init(void *interp)
{
 (void)interp;
 const uintptr_t *defs=dlsym(RTLD_DEFAULT,"_ZN4trio6Schema9vEnumDefGE");
 if(!defs)return 1;
 const unsigned types[]={1402,3171,3172,3173};
 for(unsigned t=0;t<sizeof(types)/sizeof(types[0]);t++){
  const uintptr_t *definition=(void*)defs[types[t]];
  if(!definition || definition[0]>256)continue;
  const char *const *names=(void*)definition[1];
  for(unsigned i=0;i<definition[0];i++)if(names[i])
   printf("OPENTE3_TRIO_ENUM %u %u %.100s\n",types[t],i,names[i]);
 }
 fflush(stdout);return 0;
}
