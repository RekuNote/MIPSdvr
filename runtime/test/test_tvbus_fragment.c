/* Valid production-sized capability replies and renewable record sequences. */
#include <assert.h>
#include <stdio.h>
#include "../native/tvbus_fragment.h"
struct Sink {uint8_t body[2048],header[24];size_t size;unsigned calls;int fail;uint32_t prior_flags;};
static int collect(void *context,const uint8_t *p,size_t count)
{
    struct Sink *s=context;uint32_t size=tvbus_frame_word(p+12);
    assert(count==24+size && size<=256 && count<=280);
    assert(!memcmp(p,s->header,12) && !memcmp(p+20,s->header+20,4));
    assert((tvbus_frame_word(p+16)&~0x200u)==(s->prior_flags&~0x200u));
    if(s->calls)assert(s->prior_flags&0x200);
    s->prior_flags=tvbus_frame_word(p+16);s->calls++;
    assert(s->size+size<=sizeof s->body);memcpy(s->body+s->size,p+24,size);s->size+=size;
    return !s->fail;
}
static void single(unsigned size,uint32_t flags)
{
    uint8_t packet[24+1024]={0};
    for(unsigned i=0;i<24;i++)packet[i]=(uint8_t)(i+1);
    tvbus_frame_put(packet+12,size);tvbus_frame_put(packet+16,flags);
    for(unsigned i=0;i<size;i++)packet[24+i]=(uint8_t)i;
    struct Sink sink={0};memcpy(sink.header,packet,24);sink.prior_flags=flags;
    assert(tvbus_emit_records(packet,24+size,collect,&sink));
    assert(sink.size==size && !memcmp(sink.body,packet+24,size));
    assert(sink.calls==(size?((size+255)/256):1));assert(sink.prior_flags==flags);
}
struct Sequence {unsigned records,fragments;uint32_t total;};
static int sequence(void *context,const uint8_t *p,size_t count)
{
    struct Sequence *s=context;uint32_t size=tvbus_frame_word(p+12);
    assert(size<=256 && count==size+24);s->fragments++;s->total+=size;
    if(!(tvbus_frame_word(p+16)&0x200))s->records++;
    return 1;
}
int main(void)
{
    unsigned sizes[]={0,1,255,256,257,265,512,1024};
    for(unsigned i=0;i<sizeof sizes/sizeof *sizes;i++){single(sizes[i],0x20);single(sizes[i],0x220);}
    uint8_t pair[52+289]={0};tvbus_frame_put(pair+12,28);tvbus_frame_put(pair+52+12,265);
    struct Sequence sink={0};assert(tvbus_emit_records(pair,sizeof pair,sequence,&sink));
    assert(sink.records==2 && sink.fragments==3 && sink.total==293);
    sink=(struct Sequence){0};assert(!tvbus_emit_records(pair,sizeof pair-1,sequence,&sink));assert(!sink.fragments);
    struct Sink stopped={.fail=1};uint8_t packet[24+265]={0};tvbus_frame_put(packet+12,265);
    assert(!tvbus_emit_records(packet,sizeof packet,collect,&stopped));assert(stopped.calls==1);
    puts("TVBUS_FRAGMENT_BOUNDARY_AND_RENEWAL_PASS");return 0;
}
