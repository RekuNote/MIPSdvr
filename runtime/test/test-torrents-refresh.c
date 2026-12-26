/* Exercise the production UI-thread refresh with local ABI stubs only. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static void *test_address(uintptr_t);
static void *test_pointer(void *,unsigned);
#define FW_ADDRESS(a) test_address(a)
#define OPENTE3_TORRENT_LIST_POINTER(b,o) test_pointer(b,o)
#define OPENTE3_TORRENT_LIST_TEST 1
#include "../native/torrents_browse_list.c"

static char model[144],other_model[144],minder[96],pending[16],timer[2][80];
static int model_table,minder_table,iface_table,iface,policy,policy_slot;
static int root_calls,timer_calls,stop_calls,invalidate_calls,finish_calls,freeze_calls,destroy_calls,original_policy_calls;
static int bad_table,pending_count,discard;
static const char *json="{\"mixId\":\"tivo:mx.1610612738\"}";
static void put(void *base,unsigned offset,void *value){memcpy((char *)base+offset,&value,sizeof value);}
static void as_trio(void **out,void **object){*out=*object;}
static void serialize(struct TorrentListText *out,void **object,int flags)
{assert(!flags);out->data=*object;out->length=(int)strlen(*object);}
static void *real_minder(void *self){assert(self==&iface);return minder;}
static void pending_vector(void **out,void *self)
{assert(self==minder);memcpy(pending+4,&pending_count,sizeof pending_count);*out=pending;}
static void invalidate(void *out,void *self)
{(void)out;assert(self==minder && !discard);discard=1;invalidate_calls++;}
static void finish(void *out,void *self)
{(void)out;assert(self==minder && discard);discard=0;finish_calls++;}
static void root(void **slot){assert(!*slot);root_calls++;}
static void callback(void **out,void *self,void (*fn)(void **,void *))
{assert(self==model || self==other_model);assert(fn==torrent_list_poll);*out=(void *)fn;}
static void new_timer(void **out,double interval)
{assert(interval==5000.0 && timer_calls<2);*out=timer[timer_calls++];}
static void stop(void *out,void *self)
{(void)out;assert(self==timer[0] || self==timer[1]);stop_calls++;}
static void freeze(void **out,void *self)
{assert(self==model || self==other_model);*out=NULL;freeze_calls++;}
static void destroy(void **out,void *self)
{assert(self==model || self==other_model);*out=NULL;destroy_calls++;}
static void original_policy(void **out,void *self,void **mix)
{(void)self;(void)mix;*out=&policy_slot;original_policy_calls++;}
static void *test_pointer(void *base,unsigned offset)
{
    if(base==minder && offset==0)return &minder_table;
    if(base==&iface && offset==0)return &iface_table;
    if(base==&iface_table && offset==16)return (void *)real_minder;
    if(base==&minder_table){
        if(offset==256)return bad_table?NULL:(void *)invalidate;
        if(offset==260)return (void *)finish;
        if(offset==284)return (void *)pending_vector;
        assert(!"Unexpected minder slot");
    }
    if(base==&policy_slot && offset==0)return &policy;
    void *value;memcpy(&value,(char *)base+offset,sizeof value);return value;
}
static void *test_address(uintptr_t address)
{
    switch(address){
    case 0x48d43f0:return &model_table;
    case 0x7c1350:return (void *)as_trio;
    case 0x251d848:return (void *)serialize;
    case 0x4d493bc:return &policy_slot;
    case 0x259a05c:return (void *)invalidate;
    case 0x2598b68:return (void *)finish;
    case 0x259996c:return (void *)pending_vector;
    case 0x333ca34:return (void *)root;
    case 0x33805ac:return (void *)callback;
    case 0x77249c:return (void *)new_timer;
    case 0x77357c:return (void *)stop;
    default:assert(!"Unexpected firmware address");return NULL;
    }
}
static void poll(void *target){void *out=(void *)1;torrent_list_poll(&out,target);assert(!out);}
int main(void)
{
    put(model,0,&model_table);put(other_model,0,&model_table);
    put(model,12,&iface);put(other_model,12,&iface);
    put(model,80,(void *)json);put(other_model,80,(void *)json);
    original_torrent_query_properties=original_policy;
    original_torrent_list_freeze=freeze;original_torrent_list_destroy=destroy;
    void *out=NULL,*mix=(void *)json;
    torrent_list_query_properties(&out,model,&mix);assert(out==&policy && !original_policy_calls);
    mix="{\"mixId\":\"tivo:mx.1610612739\"}";
    torrent_list_query_properties(&out,model,&mix);assert(out==&policy);
    mix="{\"mixId\":\"tivo:mx.1610612737\"}";
    torrent_list_query_properties(&out,model,&mix);assert(out==&policy_slot && original_policy_calls==1);
    torrent_list_watch(model,2);assert(!timer_calls); /* Disabled until exact firmware guards pass. */
    torrent_refresh_enabled=1;torrent_list_watch(model,2);
    assert(root_calls==2 && timer_calls==1);poll(model);assert(invalidate_calls==1 && finish_calls==1);
    torrent_list_watch(other_model,3);assert(timer_calls==1);poll(other_model);assert(invalidate_calls==1);
    put(other_model,80,"{\"mixId\":\"tivo:mx.1610612738\"}");
    torrent_list_watch(other_model,2);assert(timer_calls==2);
    pending_count=1;poll(model);assert(invalidate_calls==1);pending_count=0;
    minder[56]=1;poll(model);assert(invalidate_calls==1);minder[56]=0;
    bad_table=1;poll(model);assert(invalidate_calls==1);bad_table=0;
    torrent_list_watch(other_model,2);assert(root_calls==4 && timer_calls==2);
    poll(model);assert(invalidate_calls==1);poll(other_model);assert(invalidate_calls==2);
    torrent_list_freeze(&out,other_model);poll(other_model);assert(invalidate_calls==2 && freeze_calls==1);
    torrent_list_watch(other_model,2);poll(other_model);assert(invalidate_calls==3 && timer_calls==2);
    torrent_list_watch(model,0);poll(other_model);assert(invalidate_calls==3); /* Search/ordinary list. */
    torrent_list_watch(other_model,2);put(other_model,80,"{\"mixId\":\"tivo:mx.536870978\"}");
    poll(other_model);assert(invalidate_calls==3);put(other_model,80,(void *)json);
    torrent_list_destroy(&out,other_model);poll(other_model);assert(stop_calls==1 && destroy_calls==1 && invalidate_calls==3);
    assert(torrent_refresh[1].rooted && !torrent_refresh[1].model && !torrent_refresh[1].timer);
    puts("Torrent private policy, async invalidation, pending coalescing and visibility lifecycle passed.");
    return 0;
}
