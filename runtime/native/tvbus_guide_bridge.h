/* Bounded, asynchronous native Guide transport. TvBus fragments IDL into
 * 256-byte payloads. Hold the full response and its close before adapting it.
 * Fallback preserves every original wire fragment, in order.
 */
#ifndef OPENTE3_TVBUS_GUIDE_BRIDGE_H
#define OPENTE3_TVBUS_GUIDE_BRIDGE_H
#include <arpa/inet.h>
#include <netinet/in.h>
enum { guide_bridge_slots=8, guide_bridge_body_limit=60000,
       guide_bridge_wire_limit=guide_bridge_body_limit+24*256 };
struct GuidePending {
 uint32_t id,client,slot,session;
 uint64_t deadline;
 size_t size,received,expected,tail_size;
 int waiting;
 uint8_t tail[56],frame[guide_bridge_wire_limit],packet[20+guide_bridge_body_limit];
};
struct GuideQuery {
 uint32_t client,session;
 uint64_t deadline;
 size_t received,expected;
 uint8_t packet[20+guide_bridge_body_limit];
};
static struct GuidePending guide_pending[guide_bridge_slots];
static struct GuideQuery guide_queries[guide_bridge_slots];
static int guide_bridge_fd=-1;
static uint32_t guide_bridge_sequence;
static uint64_t guide_bridge_ms(void) {
 struct timespec now;clock_gettime(CLOCK_MONOTONIC,&now);
 return (uint64_t)now.tv_sec*1000+now.tv_nsec/1000000;
}
static void guide_bridge_open(void) {
 guide_bridge_fd=socket(AF_INET,SOCK_DGRAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
 if(guide_bridge_fd<0)return;
 struct sockaddr_in host={.sin_family=AF_INET,.sin_port=htons(11406)};
 inet_pton(AF_INET,"10.0.2.2",&host.sin_addr);
 if(connect(guide_bridge_fd,(struct sockaddr*)&host,sizeof host)) {
  close(guide_bridge_fd);guide_bridge_fd=-1;
 }
}
static int guide_bridge_record(const uint8_t *frame,size_t size,uint32_t kind) {
 return size>=40 && size<=24+guide_bridge_body_limit && guide_be32(frame+8)==0x29f3a &&
  guide_be32(frame+24)==0x12340003 && guide_be32(frame+28)==kind;
}
static size_t guide_bridge_expected(const uint8_t *frame,size_t size,uint32_t kind) {
 if(!guide_bridge_record(frame,size,kind))return 0;
 uint32_t payload=guide_be32(frame+36);
 return payload<=guide_bridge_body_limit-16 && payload+16>=size-24 ? payload+16 : 0;
}
static void guide_bridge_query(uint32_t client,uint32_t session,const uint8_t *frame,size_t size) {
 if(guide_bridge_fd<0 || size<24 || guide_be32(frame+8)!=0x29f3a)return;
 struct GuideQuery *q=NULL;
 uint64_t now=guide_bridge_ms();
 for(unsigned i=0;i<guide_bridge_slots;i++) {
  if(guide_queries[i].client && now>=guide_queries[i].deadline)guide_queries[i].client=0;
  if(guide_queries[i].client==client && guide_queries[i].session==session)q=&guide_queries[i];
 }
 if(!q) {
  size_t expected=guide_bridge_expected(frame,size,0x29f3b);if(!expected)return;
  for(unsigned i=0;i<guide_bridge_slots;i++)if(!guide_queries[i].client){q=&guide_queries[i];break;}
  if(!q)return;
  *q=(struct GuideQuery){.client=client,.session=session,.expected=expected,.deadline=now+1000};
  guide_put32(q->packet,0x4f544747);guide_put32(q->packet+4,1);guide_put32(q->packet+8,0);
  guide_put32(q->packet+12,client);guide_put32(q->packet+16,session);
 }
 size_t chunk=size-24;
 if(chunk>q->expected-q->received){q->client=0;return;}
 memcpy(q->packet+20+q->received,frame+24,chunk);q->received+=chunk;
 if(q->received==q->expected) {
  send(guide_bridge_fd,q->packet,20+q->received,MSG_DONTWAIT);q->client=0;
 }
}
static int guide_bridge_alive(const struct GuidePending *p) {
 return sockets[p->slot].fd>=0 && clients[p->slot].serial==p->client;
}
static void guide_bridge_original(struct GuidePending *p) {
 if(guide_bridge_alive(p))send_record(p->slot,p->frame,p->size);
}
static int guide_bridge_defer(uint32_t slot,uint32_t client,uint32_t session,
                              const uint8_t *frame,size_t size) {
 if(guide_bridge_fd<0 || size<24 || guide_be32(frame+8)!=0x29f3a)return 0;
 struct GuidePending *p=NULL;
 for(unsigned i=0;i<guide_bridge_slots;i++)if(guide_pending[i].id && guide_pending[i].client==client && guide_pending[i].session==session)p=&guide_pending[i];
 if(!p) {
  size_t expected=guide_bridge_expected(frame,size,0x29f3c);if(!expected)return 0;
  for(unsigned i=0;i<guide_bridge_slots;i++)if(!guide_pending[i].id){p=&guide_pending[i];break;}
  if(!p)return 0;
  uint32_t id=++guide_bridge_sequence;if(!id)id=++guide_bridge_sequence;
  *p=(struct GuidePending){.id=id,.client=client,.slot=slot,.session=session,
                          .expected=expected,.deadline=guide_bridge_ms()+1000};
  guide_put32(p->packet,0x4f544747);guide_put32(p->packet+4,2);guide_put32(p->packet+8,id);
  guide_put32(p->packet+12,client);guide_put32(p->packet+16,session);
 }
 size_t chunk=size-24;
 if(p->waiting || chunk>p->expected-p->received || size>sizeof p->frame-p->size) {
  guide_bridge_original(p);p->id=0;return 0;
 }
 memcpy(p->frame+p->size,frame,size);p->size+=size;
 memcpy(p->packet+20+p->received,frame+24,chunk);p->received+=chunk;
 if(p->received==p->expected) {
  if(send(guide_bridge_fd,p->packet,20+p->received,MSG_DONTWAIT)!=(ssize_t)(20+p->received)) {
   guide_bridge_original(p);p->id=0;
  } else {p->waiting=1;p->deadline=guide_bridge_ms()+50;}
 }
 return 1;
}
static int guide_bridge_hold_close(uint32_t client,uint32_t session,const uint8_t *frame,size_t size) {
 if(size!=56)return 0;
 for(unsigned i=0;i<guide_bridge_slots;i++) {
  struct GuidePending *p=&guide_pending[i];
  if(p->id && p->client==client && p->session==session) {
   memcpy(p->tail,frame,size);p->tail_size=size;return 1;
  }
 }
 return 0;
}
static void guide_bridge_cancel(uint32_t client,uint32_t session) {
 for(unsigned i=0;i<guide_bridge_slots;i++) {
  if(guide_pending[i].client==client && guide_pending[i].session==session)guide_pending[i].id=0;
  if(guide_queries[i].client==client && guide_queries[i].session==session)guide_queries[i].client=0;
 }
}
static void guide_bridge_tail(struct GuidePending *p) {
 if(p->tail_size && guide_bridge_alive(p))send_record(p->slot,p->tail,p->tail_size);
 p->id=0;
}
static int guide_bridge_has_pending(void) {
 for(unsigned i=0;i<guide_bridge_slots;i++)if(guide_pending[i].id)return 1;
 return 0;
}
static void guide_bridge_adapted(struct GuidePending *p,const uint8_t *body,size_t size) {
 uint8_t frame[24+256];memcpy(frame,p->frame,24);
 uint32_t flags=guide_be32(frame+16)&~0x200u;
 for(size_t at=0;at<size && guide_bridge_alive(p);) {
  size_t chunk=size-at;if(chunk>256)chunk=256;
  guide_put32(frame+12,chunk);guide_put32(frame+16,flags|(at+chunk<size?0x200:0));
  memcpy(frame+24,body+at,chunk);send_record(p->slot,frame,24+chunk);at+=chunk;
 }
}
static void guide_bridge_poll(void) {
 uint8_t packet[8+guide_bridge_body_limit];ssize_t got;
 while(guide_bridge_fd>=0 && (got=recv(guide_bridge_fd,packet,sizeof packet,MSG_DONTWAIT))>0) {
  if(got<24 || guide_be32(packet)!=0x4f544741)continue;
  uint32_t id=guide_be32(packet+4);
  for(unsigned i=0;i<guide_bridge_slots;i++) {
   struct GuidePending *p=&guide_pending[i];
   if(!p->id || p->id!=id || !p->waiting)continue;
   size_t body=got-8;
   if(guide_be32(packet+8)!=0x12340003 || guide_be32(packet+12)!=0x29f3c ||
      guide_be32(packet+16)!=0x1b54fee || guide_be32(packet+20)!=body-16)break;
   guide_bridge_adapted(p,packet+8,body);guide_bridge_tail(p);break;
  }
 }
 uint64_t now=guide_bridge_ms();
 for(unsigned i=0;i<guide_bridge_slots;i++) {
  struct GuidePending *p=&guide_pending[i];
  if(!p->id || now<p->deadline)continue;
  guide_bridge_original(p);guide_bridge_tail(p);
 }
}
#endif
