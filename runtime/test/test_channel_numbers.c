/* Exercise the exact native mapping/sort core without firmware or runtime IO. */
#include <assert.h>
#include <stdio.h>
#include "../native/channel_numbers.h"

static struct ChannelNumberTable table;
int main(void) {
 table.count=3;
 table.rows[0]=(struct ChannelNumberRow){33,601,UINT64_C(0x200000000021ffff),"00000000000000000000000000000001"};
 table.rows[1]=(struct ChannelNumberRow){42,101,UINT64_C(0x20000000002affff),"00000000000000000000000000000002"};
 table.rows[2]=(struct ChannelNumberRow){17,102,UINT64_C(0x200000000011ffff),"00000000000000000000000000000003"};
 assert(channel_number_table_valid(&table));
 for(unsigned i=0;i<table.count;i++)assert(channel_number_tune(&table,channel_number_display(&table,table.rows[i].native))==table.rows[i].native);
 assert(channel_number_tune(&table,33)==CHANNEL_NUMBER_INVALID);
 assert(channel_number_tune(NULL,33)==33);
 uint64_t ids[]={table.rows[0].id,table.rows[1].id,table.rows[2].id};
 struct ChannelNumberTable original=table;
 assert(channel_number_sort_ids(&table,ids,3,8));
 assert(ids[0]==table.rows[1].id && ids[1]==table.rows[2].id && ids[2]==table.rows[0].id);
 assert(!memcmp(&table,&original,sizeof table)); /* Native identities/numbers immutable. */
 assert(channel_number_id_index(ids,3,8,table.rows[0].id)==2);
 uint64_t filtered[]={table.rows[0].id,table.rows[2].id};
 assert(channel_number_sort_ids(&table,filtered,2,8));
 assert(filtered[0]==table.rows[2].id && filtered[1]==table.rows[0].id);
 uint64_t unknown[]={table.rows[0].id,UINT64_C(99)},unchanged[2];
 memcpy(unchanged,unknown,sizeof unknown);
 assert(!channel_number_sort_ids(&table,unknown,2,8));assert(!memcmp(unknown,unchanged,sizeof unknown));
 table.rows[2].display=101;assert(!channel_number_table_valid(&table));table=original;
 table.rows[2].id=table.rows[1].id;assert(!channel_number_table_valid(&table));table=original;
 assert(channel_number_valid(65535,32767));assert(!channel_number_valid(65536,0));
 uint32_t minor=channel_number_pack(101,2);assert(minor==UINT32_C(0x80020065));
 assert(channel_number_order(channel_number_pack(101,1))<channel_number_order(minor));
 puts("channel-number mapping, identity preservation and full-list ordering passed");return 0;
}
