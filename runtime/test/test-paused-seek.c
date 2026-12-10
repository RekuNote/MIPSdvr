#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static int active=1,supported=1,original_calls,cap_calls,last_cap;
static unsigned char fixture_policy[32],fixture_state[32];
static void *fixture_pointer(uint32_t word){assert(word==0 || word==123);return word?fixture_state:NULL;}
static int paused_seek_active(void){return active;}
#define OPENTE3_PAUSED_SEEK_TEST 1
#define PAUSED_SEEK_POINTER(value) fixture_pointer(value)
#ifndef OPENTE3_PAUSED_SEEK_SOURCE
#define OPENTE3_PAUSED_SEEK_SOURCE "../native/paused_seek.c"
#endif
#include OPENTE3_PAUSED_SEEK_SOURCE
static int original(void *self,unsigned char direction){assert(self==fixture_policy || !self);original_calls++;return 1000+direction;}
static unsigned char capability(void *self,int mode){assert(self==fixture_policy);cap_calls++;last_cap=mode;return (unsigned char)supported;}
static void speed(int32_t value){memcpy(fixture_state+12,&value,4);}
int main(void)
{
    uint32_t pointer=123;memcpy(fixture_policy+20,&pointer,4);
    original_play_direction=original;original_trick_supported=capability;
    speed(0);assert(paused_play_direction(fixture_policy,1)==300 && last_cap==6);
    assert(paused_play_direction(fixture_policy,0)==-300 && last_cap==11);
    assert(original_calls==0 && cap_calls==2);
    supported=0;assert(paused_play_direction(fixture_policy,0)==1000);assert(original_calls==1);
    supported=1;active=0;assert(paused_play_direction(fixture_policy,1)==1001);assert(cap_calls==3);
    active=1;
    static const int32_t speeds[]={20,100,300,-300,1800,-1800,6000,-6000};
    for(unsigned i=0;i<sizeof speeds/sizeof speeds[0];i++){
        speed(speeds[i]);assert(paused_play_direction(fixture_policy,0)==1000);assert(paused_play_direction(fixture_policy,1)==1001);
    }
    assert(cap_calls==3);speed(0);pointer=0;memcpy(fixture_policy+20,&pointer,4);
    assert(paused_play_direction(fixture_policy,0)==1000);assert(paused_play_direction(NULL,1)==1001);
    assert(paused_play_direction(fixture_policy,2)==1002);assert(cap_calls==3);
    puts("Paused seek: original speed requests in both directions; unsupported, slow and unrelated paths preserved.");
    return 0;
}
