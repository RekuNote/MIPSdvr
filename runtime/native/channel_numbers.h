/* Presentation/input crosswalk. Original NPK/RF numbers and channel/station
 * identities are immutable. This header is also compiled by the host tests. */
#ifndef OPENTE3_CHANNEL_NUMBERS_H
#define OPENTE3_CHANNEL_NUMBERS_H
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define CHANNEL_NUMBER_LIMIT 10000
#define CHANNEL_NUMBER_INVALID UINT32_C(0xffffffff)
struct ChannelNumberRow {
 uint32_t native,display;
 uint64_t id;
 char uuid[33];
};
struct ChannelNumberTable {
 unsigned count;
 struct ChannelNumberRow rows[CHANNEL_NUMBER_LIMIT];
};
static uint32_t channel_number_pack(unsigned major,unsigned minor) {
 return major | (minor ? UINT32_C(0x80000000)|(minor<<16) : 0);
}
static int channel_number_valid(unsigned major,unsigned minor) {
 return major>0 && major<=65535 && minor<=32767;
}
static uint32_t channel_number_order(uint32_t packed) {
 return ((packed&65535)<<16) | (packed>>31 ? (packed>>16)&32767 : 0);
}
static int channel_number_table_valid(const struct ChannelNumberTable *table) {
 if(!table || table->count>CHANNEL_NUMBER_LIMIT)return 0;
 for(unsigned i=0;i<table->count;i++) {
  const struct ChannelNumberRow *a=table->rows+i;
  if(!a->id || !(a->native&65535) || !(a->display&65535) || strlen(a->uuid)!=32)return 0;
  for(unsigned j=0;j<i;j++) {
   const struct ChannelNumberRow *b=table->rows+j;
   if(a->native==b->native || a->display==b->display || a->id==b->id || !strcmp(a->uuid,b->uuid))return 0;
  }
 }
 return 1;
}
static uint32_t channel_number_display(const struct ChannelNumberTable *table,uint32_t native) {
 if(table)for(unsigned i=0;i<table->count;i++)if(table->rows[i].native==native)return table->rows[i].display;
 return native;
}
static uint32_t channel_number_tune(const struct ChannelNumberTable *table,uint32_t display) {
 if(!table || !table->count)return display;
 for(unsigned i=0;i<table->count;i++)if(table->rows[i].display==display)return table->rows[i].native;
 /* In custom mode an obsolete native number must not silently tune another
  * channel. Let the original firmware reject its own invalid-number value. */
 return CHANNEL_NUMBER_INVALID;
}
struct ChannelNumberOrder {uint64_t id;uint32_t key;unsigned index;};
static int channel_number_compare(const void *left,const void *right) {
 const struct ChannelNumberOrder *a=left,*b=right;
 if(a->key!=b->key)return a->key>b->key?1:-1;
 return a->index>b->index?1:a->index<b->index?-1:0;
}
static int channel_number_sort_ids_policy(const struct ChannelNumberTable *table,void *ids,unsigned count,unsigned stride,int unknown_tail) {
 if(!table || !table->count)return 1;
 if(!ids || count>CHANNEL_NUMBER_LIMIT || stride!=sizeof(uint64_t))return 0;
 struct ChannelNumberOrder *order=calloc(count?count:1,sizeof *order);
 if(!order)return 0;
 unsigned mapped=0;
 for(unsigned i=0;i<count;i++) {
  uint64_t id;memcpy(&id,(char*)ids+i*stride,sizeof id);
  unsigned found=0;
  for(unsigned j=0;j<table->count;j++)if(table->rows[j].id==id) {
   order[i]=(struct ChannelNumberOrder){id,channel_number_order(table->rows[j].display),i};found=1;mapped++;break;
  }
  if(!found) {
   /* Only the verified stock All Channel List contract opts in. Every
    * unknown ID retains its original relative sequence after mapped rows.
    * The sentinel exceeds even the largest valid major/minor sort key. */
   if(!unknown_tail){free(order);return 0;}
   order[i]=(struct ChannelNumberOrder){id,UINT32_MAX,i};
  }
 }
 if(count && !mapped){free(order);return 0;}
 qsort(order,count,sizeof *order,channel_number_compare);
 for(unsigned i=0;i<count;i++)memcpy((char*)ids+i*stride,&order[i].id,sizeof(uint64_t));
 free(order);return 1;
}
static int channel_number_sort_ids(const struct ChannelNumberTable *table,void *ids,unsigned count,unsigned stride) {
 /* Unknown identities in every other filtered list remain fail-closed. */
 return channel_number_sort_ids_policy(table,ids,count,stride,0);
}
static int channel_number_id_index(const void *ids,unsigned count,unsigned stride,uint64_t id) {
 if(!ids || stride!=sizeof(uint64_t))return -1;
 for(unsigned i=0;i<count;i++) {
  uint64_t candidate;memcpy(&candidate,(const char*)ids+i*stride,sizeof candidate);
  if(candidate==id)return (int)i;
 }
 return -1;
}
#endif
