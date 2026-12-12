/* Private decoder status v2: a copied picture is not a new input's preroll.
 * Old guests retain their v1 query/reply. New guests require v2 and never
 * accept an unversioned, reused-token, or pre-Start/Stop cached observation.
 */
#ifndef OPENTE3_NEXUS_STATUS_H
#define OPENTE3_NEXUS_STATUS_H
#include <stdint.h>
#include <string.h>

struct Opente3StatusLease { uint32_t token,generation,fence; };

static void opente3_status_bind(struct Opente3StatusLease *lease,uint32_t token,uint32_t generation)
{
    lease->token=token;lease->generation=generation;
    if(!++lease->fence)++lease->fence;
}

/* Host-order words. The fence echoes the query and changes before every
 * decoder Start/Stop, including a same-pump restart without a fresh OPEN. */
static int opente3_status_accept(const struct Opente3StatusLease *lease,
                                const uint32_t *reply,unsigned count,uint32_t status[16])
{
    if(count!=20 || reply[0]!=0x4f545653 || reply[1]!=2 || !lease->token || !lease->generation ||
       reply[17]!=lease->token || reply[18]!=lease->generation || reply[19]!=lease->fence)return 0;
    if((reply[2]&1) && (reply[13]!=lease->token || reply[16]!=lease->generation))return 0;
    memcpy(status,reply,16*sizeof *status);
    return 1;
}
#endif
