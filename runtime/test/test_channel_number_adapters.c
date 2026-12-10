/* Exercise the actual staged native wrappers against original-ABI doubles.
 * Every test is in-memory: no firmware, live runtime, DB or transport writes. */
#include <assert.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *view,*transport,*index_file;
static FILE *test_open(const char *path,const char *mode) {
 (void)mode;const char *body=NULL;
 if(!strcmp(path,"/etc/opente3-channel-numbers.tsv"))body=view;
 else if(!strcmp(path,"/etc/opente3-jellyfin-channel-map.tsv"))body=transport;
 else if(!strcmp(path,"/run/opente3-channel-index.tsv"))body=index_file;
 if(!body)return NULL;
 FILE *file=tmpfile();assert(file);fputs(body,file);rewind(file);return file;
}
static uint64_t private_ids[5];
static uint64_t index_items[5][4];
static unsigned char layout_definition[0x80];
static unsigned fixture_count=3,fixture_current=2;
static void *test_array_pointer(const void *field) {
 uint32_t handle;memcpy(&handle,field,4);assert(handle==17);return private_ids;
}
#define OPENTE3_CHANNEL_NUMBERS_TEST 1
#define OPENTE3_CHANNEL_NUMBER_ARRAY_POINTER test_array_pointer
#define OPENTE3_CHANNEL_NUMBER_INDEX_AT(self,index) ((void)(self),(void*)index_items[index])
#define OPENTE3_CHANNEL_NUMBER_DEFINITION_POINTER(self) ((void)(self),(const void*)layout_definition)
#define fopen test_open
#include "../native/channel_numbers.c"
#undef fopen

static const uint64_t id_news=UINT64_C(0x200000000021ffff),id_one=UINT64_C(0x20000000002affff),id_two=UINT64_C(0x200000000011ffff);
static const uint64_t unknown_first=UINT64_C(0x1111111100000001),unknown_second=UINT64_C(0x1111111100000002);
static unsigned shown,stock_formats,stock_commits,stock_nexts,stock_constructors,stock_surfers;
static uint32_t typed_number;
static const void *passed_filter,*passed_anchor;
static unsigned passed_sort,passed_masks[8];
static void stock_format(void *self,const uint32_t *number) {(void)self;shown=*number;stock_formats++;}
static void *stock_program(void *result,const uint32_t *number) {
 stock_format(NULL,number);
 if(result)((uint32_t*)result)[0]=*number;
 return result;
}
static unsigned layout_strings_destroyed;
static void stock_layout(void *self) {
 memcpy((char*)self+0x44,layout_definition+0x3c,4);
}
static void *stock_string_assign(void *self,const void *source) {memcpy(self,source,4);return self;}
static void stock_string_destroy(void *self) {memset(self,0,4);layout_strings_destroyed++;}
static void *stock_presentation(void *result,const void *self,const uint32_t *number) {
 (void)self;return program_number(result,number); /* Original presentation calls the original program formatter. */
}
static void stock_commit(void *self,uint32_t *number) {(void)self;stock_commits++;*number=typed_number;}
static void make_array(void *where) {
 uint8_t *raw=where;uint32_t handle=17;uint16_t count=(uint16_t)fixture_count;int16_t stride=8;
 memcpy(raw+4,&handle,4);memcpy(raw+10,&count,2);memcpy(raw+12,&stride,2);raw[15]=1;
 private_ids[0]=id_two;private_ids[1]=id_news;private_ids[2]=id_one;
 if(fixture_count==5) {
  private_ids[0]=unknown_first;private_ids[1]=id_two;private_ids[2]=id_news;
  private_ids[3]=unknown_second;private_ids[4]=id_one;
 }
}
static void stock_constructor(void *self,const void *filter,unsigned a,unsigned b,unsigned c,unsigned d,
 const void *anchor,unsigned char reverse,unsigned wrap,unsigned char nearest,unsigned options,uint64_t body,
 unsigned char extra,unsigned e,unsigned f,unsigned g,unsigned h,unsigned sort) {
 (void)nearest;(void)wrap;(void)options;(void)body;(void)extra;stock_constructors++;
 passed_filter=filter;passed_anchor=anchor;passed_sort=sort;
 unsigned masks[]={a,b,c,d,e,f,g,h};memcpy(passed_masks,masks,sizeof masks);
 memset(self,0,0xa0);make_array((char*)self+0x78);
 memcpy((char*)self+0x58,private_ids+fixture_current,8);memcpy((char*)self+0x60,&id_news,8);
 *(int*)((char*)self+0x68)=(int)fixture_current;*(int*)((char*)self+0x6c)=(int)fixture_current;*((uint8_t*)self+0x30)=reverse;
}
static void stock_next(void *self) {
 stock_nexts++;assert(*((uint8_t*)self+0x74));
 uint64_t candidate;memcpy(&candidate,(char*)self+0x60,8);
 int index=channel_number_id_index(private_ids,fixture_count,8,candidate);assert(index>=0);
 *(int*)((char*)self+0x68)=*(int*)((char*)self+0x6c)=index;
 memcpy((char*)self+0x58,&candidate,8);*((uint8_t*)self+0x74)=0;
}
static void stock_surfer(void *self) {
 stock_surfers++;make_array((char*)self+0x34);uint16_t count=3;memcpy((char*)self+0x2e,&count,2);
 memset(index_items,0,sizeof index_items);
 for(unsigned i=0;i<3;i++){memcpy((char*)index_items[i]+16,private_ids+i,8);*(unsigned*)((char*)index_items[i]+24)=i;}
 *(int*)((char*)self+0x54)=2;
}
static void reset_files(void) {
 view="OPENTE3_CHANNEL_NUMBERS\t1\tcustom\n33\t0\t601\t0\t00000000000000000000000000000001\n42\t0\t101\t0\t00000000000000000000000000000002\n17\t0\t102\t0\t00000000000000000000000000000003\n";
 transport="33\t0\t00000000000000000000000000000001\n42\t0\t00000000000000000000000000000002\n17\t0\t00000000000000000000000000000003\n";
 static char index[256];snprintf(index,sizeof index,"%" PRIu64 " 33 0 258\n%" PRIu64 " 42 0 258\n%" PRIu64 " 17 0 258\n",id_news,id_one,id_two);index_file=index;
 channel_numbers_loaded=0;memset(&channel_numbers,0,sizeof channel_numbers);
}
static void construct(void *self,const void *anchor,unsigned reverse,unsigned sort,uint64_t body) {
 iterator_constructor(self,(void*)55,1,2,3,4,anchor,(unsigned char)reverse,1,0,7,body,0,5,6,7,8,sort);
}
static void construct_all(void *self,const void *anchor,unsigned reverse,unsigned include_all,unsigned exclude_any,unsigned secondary,unsigned sort,uint64_t body) {
 iterator_constructor(self,NULL,include_all,0,0,exclude_any,anchor,(unsigned char)reverse,1,0,UINT32_MAX,body,0,secondary,0,0,0,sort);
}
int main(void) {
 reset_files();assert(load_channel_numbers());assert(channel_numbers.count==3);
 struct ChannelNumberTable immutable=channel_numbers;
 original_hd_number=stock_format;original_sd_number=stock_format;original_program_number=stock_program;
 original_prime_number=stock_format;
 original_presentation_number=stock_presentation;original_commit_number=stock_commit;
 uint32_t native=33;hd_number(NULL,&native);assert(shown==601 && native==33);sd_number(NULL,&native);assert(shown==601);
 program_number(NULL,&native);assert(shown==601 && native==33);
 prime_number(NULL,&native);assert(shown==601 && native==33);
 /* A settings save cannot change this process's display/input pair. Only
  * the next process may read a newly published custom/default snapshot. */
 const char *original_view=view;view="OPENTE3_CHANNEL_NUMBERS\t1\tdefault\n";
 hd_number(NULL,&native);assert(shown==601 && channel_numbers.count==3);view=original_view;
 /* Swapped native/display values catch accidental double translation in
  * nested stock PresentationUtil -> ProgramFormatUtil calls. */
 channel_numbers.rows[0].display=42;channel_numbers.rows[1].display=33;
 presentation_number(NULL,NULL,&native);assert(shown==42 && native==33);channel_numbers=immutable;
 typed_number=601;commit_number(NULL,&native);assert(native==33 && stock_commits==1);
 typed_number=33;commit_number(NULL,&native);assert(native==CHANNEL_NUMBER_INVALID);
 assert(!memcmp(&channel_numbers,&immutable,sizeof immutable));

 /* The stock SIMPLE-number path bypasses virtual SetCompoundChanNum. Only
  * its private label changes; no shared definition byte or private identity,
  * style, font, geometry or owning pointer may be rewritten. */
 unsigned char row[0xa0],row_before[0xa0],definition_before[sizeof layout_definition];
 memset(row,0xa5,sizeof row);row[0x19]=1;memcpy(row_before,row,sizeof row);
 memset(layout_definition,0x5a,sizeof layout_definition);native=33;
 memcpy(layout_definition+0x3c,&native,4);memcpy(definition_before,layout_definition,sizeof layout_definition);
 original_row_layout=stock_layout;original_number_string_assign=stock_string_assign;original_number_string_destroy=stock_string_destroy;
 row_layout(row);uint32_t label;memcpy(&label,row+0x44,4);assert(label==601 && layout_strings_destroyed==1);
 for(unsigned i=0;i<sizeof row;i++)if(i<0x44 || i>=0x48)assert(row[i]==row_before[i]);
 assert(!memcmp(layout_definition,definition_before,sizeof layout_definition));
 channel_numbers.rows[0].display=channel_number_pack(101,2);row_layout(row);
 memcpy(&label,row+0x44,4);assert(label==channel_number_pack(101,2) && layout_strings_destroyed==2);
 assert(!memcmp(layout_definition,definition_before,sizeof layout_definition));channel_numbers=immutable;
 native=99;memcpy(layout_definition+0x3c,&native,4);row_layout(row);
 memcpy(&label,row+0x44,4);assert(label==99 && layout_strings_destroyed==2);
 row[0x19]=0;native=33;memcpy(layout_definition+0x3c,&native,4);row_layout(row);
 memcpy(&label,row+0x44,4);assert(label==33 && layout_strings_destroyed==2);

 original_iterator_constructor=stock_constructor;original_iterator_next=stock_next;original_surfer_obtain=stock_surfer;
 original_genre_obtain=original_virgin_obtain=stock_surfer;
 uint64_t memory[0xa0/8];unsigned char *self=(void*)memory;
 construct(self,(void*)1,0,0,0);
 assert(private_ids[0]==id_one && private_ids[1]==id_two && private_ids[2]==id_news);
 assert(*(int*)(self+0x68)==0 && *(int*)(self+0x6c)==0);
 uint64_t current,near;memcpy(&current,self+0x58,8);memcpy(&near,self+0x60,8);
 assert(current==id_one && near==id_news && !stock_nexts); /* Anchor identities, including nearest candidate, intact. */
 assert(passed_anchor==(void*)1 && passed_filter==(void*)55 && passed_sort==0);
 for(unsigned i=0;i<8;i++)assert(passed_masks[i]==i+1);
 construct(self,NULL,0,0,0);memcpy(&current,self+0x58,8);assert(current==id_one && stock_nexts==1);
 construct(self,NULL,1,0,0);memcpy(&current,self+0x58,8);assert(current==id_news && stock_nexts==2);
 construct(self,(void*)1,0,2,0);assert(private_ids[0]==id_two && private_ids[1]==id_news); /* Callsign choice untouched. */
 construct(self,(void*)1,0,0,99);assert(private_ids[0]==id_two && private_ids[1]==id_news); /* Other body untouched. */
 /* The original All list excludes HIDDEN, not unreceived orphans. Only its
  * exact contract gets known custom order plus an identity-stable tail. */
 fixture_count=5;fixture_current=0;
 unsigned before_nexts=stock_nexts;
 construct_all(self,(void*)1,0,0,1,0,0,0);
 assert(private_ids[0]==id_one && private_ids[1]==id_two && private_ids[2]==id_news);
 assert(private_ids[3]==unknown_first && private_ids[4]==unknown_second);
 assert(*(int*)(self+0x68)==3 && *(int*)(self+0x6c)==3);
 memcpy(&current,self+0x58,8);memcpy(&near,self+0x60,8);
 assert(current==unknown_first && near==id_news && stock_nexts==before_nexts);
 assert(passed_anchor==(void*)1 && !passed_filter && passed_sort==0);
 /* Original manager's exact HIDDEN|0x80000 normalized All-list mask. */
 construct_all(self,(void*)1,0,0,0x80001,0,0,0);
 assert(private_ids[0]==id_one && private_ids[1]==id_two && private_ids[2]==id_news);
 assert(private_ids[3]==unknown_first && private_ids[4]==unknown_second);
 construct_all(self,NULL,0,0,1,0,1,0);memcpy(&current,self+0x58,8);
 assert(current==id_one && stock_nexts==before_nexts+1);
 construct_all(self,NULL,1,0,1,0,1,0);memcpy(&current,self+0x58,8);
 assert(current==unknown_second && stock_nexts==before_nexts+2);
 /* Other filters, body and callsign order keep their entire original vector. */
 construct_all(self,(void*)1,0,2,1,0,0,0);assert(private_ids[0]==unknown_first && private_ids[1]==id_two);
 construct_all(self,(void*)1,0,0,3,0,0,0);assert(private_ids[0]==unknown_first && private_ids[1]==id_two);
 construct_all(self,(void*)1,0,0,1,2,0,0);assert(private_ids[0]==unknown_first && private_ids[1]==id_two);
 construct_all(self,(void*)1,0,0,1,0,2,0);assert(private_ids[0]==unknown_first && private_ids[1]==id_two);
 construct_all(self,(void*)1,0,0,1,0,0,99);assert(private_ids[0]==unknown_first && private_ids[1]==id_two);
 construct(self,(void*)1,0,0,0);assert(private_ids[0]==unknown_first && private_ids[1]==id_two);
 /* Unknown rows retain native display fallback and are never inverse aliases. */
 assert(channel_number_display(&channel_numbers,600)==600);
 assert(channel_number_tune(&channel_numbers,600)==CHANNEL_NUMBER_INVALID);
 assert(stock_nexts==before_nexts+2 && !memcmp(&channel_numbers,&immutable,sizeof immutable));
 fixture_count=3;fixture_current=2;
 memset(self,0,0xa0);surfer_obtain(self);assert(private_ids[0]==id_one && private_ids[1]==id_two && private_ids[2]==id_news);
 assert(*(int*)(self+0x54)==0); /* Same original current ID, corrected custom ordinal. */
 for(unsigned i=0;i<3;i++) {
  uint64_t id;memcpy(&id,(char*)index_items[i]+16,8);
  unsigned ordinal=*(unsigned*)((char*)index_items[i]+24);
  assert(ordinal<3 && private_ids[ordinal]==id); /* ID lookup keys preserved and ordinal inverse repaired. */
 }
 *(unsigned*)(self+0x20)=2;surfer_obtain(self);assert(private_ids[0]==id_two && private_ids[1]==id_news);
 *(unsigned*)(self+0x20)=0;genre_obtain(self);assert(private_ids[0]==id_one && private_ids[1]==id_two);
 virgin_obtain(self);assert(private_ids[0]==id_one && private_ids[1]==id_two);
 assert(!memcmp(&channel_numbers,&immutable,sizeof immutable));

 reset_files();transport="33 0 00000000000000000000000000000002\n";assert(!load_channel_numbers());
 reset_files();index_file="9 33 0 258\n9 42 0 258\n10 17 0 258\n";assert(!load_channel_numbers());
 reset_files();view="OPENTE3_CHANNEL_NUMBERS\t1\tcustom\n33\t0\t601\t0\t00000000000000000000000000000001\n";assert(!load_channel_numbers());
 reset_files();view="OPENTE3_CHANNEL_NUMBERS\t1\tdefault\n";assert(!load_channel_numbers());
 native=33;hd_number(NULL,&native);assert(shown==33 && native==33);
 reset_files();const char *saved_index=index_file;index_file=NULL;
 assert(!load_channel_numbers() && channel_numbers_loaded==0); /* Original export not ready before SiHost. */
 index_file=saved_index;assert(load_channel_numbers() && channel_numbers.count==3);
 reset_files();const char *saved_transport=transport;transport=NULL;
 assert(!load_channel_numbers() && channel_numbers_loaded==0);
 transport=saved_transport;assert(load_channel_numbers() && channel_numbers.count==3);
 puts("native wrappers: presentation, exact inverse, ordering, anchors, default fallback and identity crosschecks passed");return 0;
}
