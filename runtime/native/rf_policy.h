#ifndef OPENTE3_RF_POLICY_H
#define OPENTE3_RF_POLICY_H
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#ifdef __mips__
/* Reuse this adapter's existing legacy_libc.c scanner bridge. */
extern int rf_scan(const char*,const char*,...) __asm__("__isoc23_sscanf");
#else
#define rf_scan sscanf
#endif

static unsigned rf_expected_carrier(unsigned major)
{
    static const unsigned plan[][3]={{2,4,57},{5,6,79},{7,13,177},{14,22,123},{23,94,219},{95,99,93},{100,158,651}};
    for(unsigned i=0;i<sizeof plan/sizeof plan[0];i++)
        if(major>=plan[i][0] && major<=plan[i][1])
            return (plan[i][2]+6u*(major-plan[i][0]))*1000000u;
    return 1000000000u+major*100000u;
}

/* Exact capability rows only. Reject duplicates, split/oversized records,
 * short UUIDs and trailing data rather than selecting a nearby RF station. */
static int rf_owned_stream(FILE *file,unsigned major)
{
    char line[160];unsigned count=0,matches=0;
    while(fgets(line,sizeof line,file)){
        if(++count>10000 || !strchr(line,'\n'))return 0;
        unsigned a=0,b=0;char id[33]={0},tail[2]={0};int used=0;
        if(rf_scan(line,"%u %u %32[0-9a-f]%n",&a,&b,id,&used)!=3 || strlen(id)!=32)return 0;
        if(rf_scan(line+used,"%1s",tail)==1)return 0;
        if(a==major && b==0 && ++matches>1)return 0;
    }
    return matches==1;
}

static int rf_network_matches(unsigned major,const void *value)
{
    const uint8_t *n=value;
    uint32_t carrier=0,modulation=0;uint16_t program=0;
    if(!n || !n[20] || !n[28] || !n[36])return 0;
    memcpy(&carrier,n+24,4);memcpy(&program,n+30,2);memcpy(&modulation,n+40,4);
    return carrier==rf_expected_carrier(major) && program==1 && modulation==16;
}
#endif
