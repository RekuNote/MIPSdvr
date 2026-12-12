/* Exact private-list filtering and sidecar rejection without mount/dev/DB IO. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static unsigned char surfer[128],records[4][32];
static void *lookup[4];static uint64_t ids[4];static uint32_t genres[2];
static const char *category_wire,*map_wire,*index_wire;
static unsigned removes,base_calls;
static char *test_linux,*test_layout,*test_adapter,*test_theme;
static char *category_test_getenv(const char *key){
 if(!strcmp(key,"OPENTE3_LINUX_USER"))return test_linux;
 if(!strcmp(key,"OPENTE3_UI_LAYOUT"))return test_layout;
 if(!strcmp(key,"OPENTE3_CHANNEL_CATEGORY_ADAPTER"))return test_adapter;
 if(!strcmp(key,"OPENTE3_UI_THEME"))return test_theme;
 assert(0);return NULL;
}
static FILE *category_test_open(const char *path,const char *mode) {
 (void)mode;const char *wire=strstr(path,"categories")?category_wire:strstr(path,"channel-map")?map_wire:index_wire;
 if(!wire)return NULL;
 FILE *file=tmpfile();assert(file);fputs(wire,file);rewind(file);return file;
}
static void *category_test_array(void *location){return location==surfer+0x38?(void*)ids:(void*)genres;}
static void *category_test_index(void *self,unsigned index){assert(self==surfer);return lookup[index];}
static uintptr_t test_base_symbol,test_virgin_symbol,test_table_symbol;
static unsigned test_symbol_lookups;
static const char *guide_wire;
static int guide_take(int *genre);
#define OPENTE3_GUIDE_REQUEST_PENDING() (guide_wire!=NULL)
#define OPENTE3_GUIDE_REQUEST_TAKE(genre) guide_take(genre)
static void *category_test_dlsym(void *handle,const char *name){
 (void)handle;test_symbol_lookups++;
 if(!strcmp(name,"_ZN18DbSqlChannelSurfer19ObtainChannelIdListEv"))return (void*)test_base_symbol;
 if(!strcmp(name,"_ZN26DbVirginGenreChannelSurfer19ObtainChannelIdListEv"))return (void*)test_virgin_symbol;
 if(!strcmp(name,"_ZTV26DbVirginGenreChannelSurfer"))return (void*)test_table_symbol;
 assert(0);return NULL;
}
static int category_test_mprotect(void *address,size_t size,int mode){(void)address;(void)size;(void)mode;assert(0);return -1;}
static long category_test_sysconf(int value){(void)value;assert(0);return -1;}
#define OPENTE3_CHANNEL_CATEGORIES_TEST
#define OPENTE3_CHANNEL_CATEGORIES_TEST_INSTALL
#define OPENTE3_CHANNEL_CATEGORY_ARRAY_POINTER(location) category_test_array(location)
#define OPENTE3_CHANNEL_CATEGORY_INDEX_AT(self,index) category_test_index(self,index)
#define fopen category_test_open
#define getenv category_test_getenv
#define dlsym category_test_dlsym
#define mprotect category_test_mprotect
#define sysconf category_test_sysconf
#define RTLD_DEFAULT NULL
#define PROT_READ 1
#define PROT_WRITE 2
#define _SC_PAGESIZE 0
#include "../native/channel_categories.c"
#undef fopen
#undef getenv
static unsigned char original_cap_value;
static unsigned original_cap_calls;
static unsigned char original_cap(void){original_cap_calls++;return original_cap_value;}
static unsigned desired_calls;
static int guide_take(int *genre){const char *wire=guide_wire;guide_wire=NULL;return guide_request_parse(wire,"current",100,genre);}
static int group_object,group_refs,group_updates,group_releases,group_available=1,last_group_genre;
static void original_group(void **out){*out=group_available?&group_object:NULL;if(*out)group_refs++;}
static void original_update(void *self,long genre){assert(self==&group_object && group_refs==1);group_updates++;last_group_genre=(int)genre;}
static void original_downref(void *self){assert(self==&group_object && group_refs==1);group_refs--;group_releases++;}
static int original_desired(void *self,int *primary,int *secondary){
 assert(self==surfer);desired_calls++;*primary=10;*secondary=-1;return 73;
}
static void count_at(unsigned offset,unsigned value){uint16_t v=value;memcpy(surfer+offset,&v,2);}
static unsigned count_at_read(unsigned offset){uint16_t v;memcpy(&v,surfer+offset,2);return v;}
static void original_base(void *self) {
 assert(self==surfer);base_calls++;count_at(0x2e,4);count_at(0x3e,4);
 /* Native number order and ID order differ, as in the real SQL surfer. */
 const uint64_t values[]={300,100,400,200};memcpy(ids,values,sizeof ids);
 for(unsigned i=0;i<4;i++) {
  uint64_t id=(i+1)*100;memcpy(records[i]+16,&id,8);
  unsigned ordinal=(unsigned)category_id_index(ids,4,id);memcpy(records[i]+24,&ordinal,4);lookup[i]=records[i];
 }
}
static void original_remove(void *array,int start,int count) {
 assert(array==surfer+0x24 && count==1 && start>=0);unsigned size=count_at_read(0x2e);assert((unsigned)start<size);
 /* Original Remove is the only owner-release boundary used by the adapter. */
 removes++;memmove(lookup+start,lookup+start+1,(size-start-1)*sizeof *lookup);count_at(0x2e,size-1);
}
static void fixture(void) {
 memset(surfer,0,sizeof surfer);count_at(0x40,8);surfer[0x43]=1;
 count_at(0x76,1);count_at(0x78,4);surfer[0x7b]=1;genres[0]=7;
 *(int*)(surfer+0x54)=2;removes=base_calls=0;
 category_base_obtain=original_base;category_original_obtain=original_base;category_remove=original_remove;
 category_wire="OPENTE3_CHANNEL_CATEGORIES\t1\n1\t0\t7\t00000000000000000000000000000001\n2\t0\t9\t00000000000000000000000000000002\n3\t0\t7\t00000000000000000000000000000003\n";
 map_wire="1\t0\t00000000000000000000000000000001\n2\t0\t00000000000000000000000000000002\n3\t0\t00000000000000000000000000000003\n";
 index_wire="100\t1\t0\t256\n200\t2\t0\t256\n300\t3\t0\t256\n400\t4\t0\t0\n";
}
int main(void) {
 /* Execute the REAL constructor with non-tivoapp symbol sets. Fixed guest
  * addresses are unmapped in this fixture, so an early GOT access crashes
  * under ASan and in the plain native run instead of passing a mock check. */
 test_linux="1";test_adapter="1";
 for(unsigned invalid=0;invalid<3;invalid++){
  test_base_symbol=invalid==0?0:0x209b8b4;
  test_virgin_symbol=invalid==1?0:0x209c114;
  test_table_symbol=invalid==2?0:0x2dd7fc8;
  test_symbol_lookups=0;install_channel_categories();
  assert(!category_base_obtain && test_symbol_lookups==3);
 }
 fixture();category_original_filter_cap=original_cap;
 test_linux="1";test_layout="home_live";test_adapter="1";test_theme="wine_red";
 assert(category_filter_cap()==1 && original_cap_calls==1);
 test_theme="blue";assert(category_filter_cap()==1); /* Theme/layout are independent. */
 test_layout="tivo_central";assert(category_filter_cap()==0);
 test_layout=NULL;assert(category_filter_cap()==0);
 test_layout="home_live";test_adapter="0";assert(category_filter_cap()==0);
 test_adapter="1";test_linux=NULL;assert(category_filter_cap()==0);
 test_linux="1";category_wire=NULL;assert(category_filter_cap()==0);
 category_wire="invalid\n";assert(category_filter_cap()==0);
 original_cap_value=1;assert(category_filter_cap()==1); /* Original initializer/getter always wins true. */
 assert(original_cap_calls==9);
 uint32_t prologue[]={0x3c1c00b0,0x279c34b8,0x0399e021,0x27bdffe0};
 assert(category_filter_cap_guard(0x23c73fc,prologue));
 for(unsigned i=0;i<4;i++){prologue[i]^=4;assert(!category_filter_cap_guard(0x23c73fc,prologue));prologue[i]^=4;}
 assert(!category_filter_cap_guard(0x23c5ee0,prologue));
 uint32_t slots[]={0x23c73fc,0x23c5ee0,0x209c114,0x23c73fc,0};
 assert(category_filter_cap_retarget(slots,5,0x12345678)==2);
 assert(slots[0]==0x12345678 && slots[1]==0x23c5ee0 && slots[2]==0x209c114 && slots[3]==0x12345678 && !slots[4]);
 uint32_t desired_prologue[]={0x3c1c0193,0x279c5848,0x0399e021,0x27bdffc0};
 assert(category_desired_filter_guard(0x15d4920,desired_prologue));
 assert(!category_desired_filter_guard(1,(const uint32_t*)1));
 assert(!category_desired_filter_guard(0x15d4920,NULL));
 for(unsigned i=0;i<4;i++){desired_prologue[i]^=4;assert(!category_desired_filter_guard(0x15d4920,desired_prologue));desired_prologue[i]^=4;}
 uint32_t desired_slots[]={0x15d4920,0x15daf44,0x15d4920,0};
 assert(category_desired_filter_retarget(desired_slots,4,0x12345678)==2);
 assert(desired_slots[0]==0x12345678 && desired_slots[1]==0x15daf44 && desired_slots[2]==0x12345678 && !desired_slots[3]);
 int primary=-1,secondary=99;category_original_desired_filter=original_desired;
 assert(category_desired_filter(surfer,&primary,&secondary)==73 && primary==10 && secondary==-1 && desired_calls==1);
 fixture();category_group_data=original_group;category_update_filter=original_update;category_group_downref=original_downref;
 guide_wire="OPENTE3_GUIDE_CATEGORY_1 current 99 10\n";
 assert(category_apply_guide_request() && !guide_wire && last_group_genre==10 && !group_refs && group_releases==1);
 assert(!category_apply_guide_request() && group_updates==1 && group_releases==1);
 const char *rejected[]={"OPENTE3_GUIDE_CATEGORY_1 foreign 99 10\n","OPENTE3_GUIDE_CATEGORY_1 current 84 10\n",
  "OPENTE3_GUIDE_CATEGORY_1 current 101 10\n","OPENTE3_GUIDE_CATEGORY_1 current 99 999\n","broken"};
 for(unsigned i=0;i<sizeof rejected/sizeof *rejected;i++){guide_wire=rejected[i];assert(!category_apply_guide_request() && !guide_wire && !group_refs);}
 int fresh[]={253,254,15};
 for(unsigned i=0;i<3;i++){char wire[100];snprintf(wire,sizeof wire,"OPENTE3_GUIDE_CATEGORY_1 current 100 %d\n",fresh[i]);guide_wire=wire;assert(category_apply_guide_request() && last_group_genre==fresh[i] && !group_refs);}
 guide_wire="OPENTE3_GUIDE_CATEGORY_1 current 99 10\n";test_layout="tivo_central";
 assert(!category_apply_guide_request() && guide_wire && !group_refs);test_layout="home_live";
 group_available=0;assert(!category_apply_guide_request() && guide_wire && !group_refs);group_available=1;
 assert(category_apply_guide_request() && !guide_wire && !group_refs);
 assert(guide_request_owned(1,0600,10,10));assert(!guide_request_owned(0,0600,10,10));
 assert(!guide_request_owned(1,0644,10,10));assert(!guide_request_owned(1,0600,11,10));
 /* The real process also exports a DIFFERENT Remove from libgfxcompositor.
  * Only the firmware's two matching imported boundaries are eligible. */
 assert(category_remove_import_guard(0x2c82beb4,0x2c82beb4));
 assert(!category_remove_import_guard(0x2c82beb4,0x2bcdd4c0));
 assert(!category_remove_import_guard(0,0));
 fixture();assert(opente3_channel_categories_obtain(surfer));
 assert(base_calls==1 && removes==2 && count_at_read(0x2e)==2 && count_at_read(0x3e)==2);
 assert(ids[0]==300 && ids[1]==100);assert(lookup[0]==records[0] && lookup[1]==records[2]);
 assert(*(unsigned*)(records[0]+24)==1 && *(unsigned*)(records[2]+24)==0);
 assert(*(int*)(surfer+0x54)==0); /* Removed current has deterministic fallback. */
 assert(surfer[0x43]==1 && count_at_read(0x40)==8); /* Array stride/storage tags intact. */
 fixture();genres[0]=18;assert(opente3_channel_categories_obtain(surfer));assert(!count_at_read(0x2e) && !count_at_read(0x3e));
 fixture();genres[1]=9;count_at(0x76,2);assert(opente3_channel_categories_obtain(surfer));
 assert(count_at_read(0x3e)==3 && ids[0]==300 && ids[1]==100 && ids[2]==200);
 for(unsigned i=0;i<3;i++){uint64_t id;memcpy(&id,(char*)lookup[i]+16,8);assert(*(unsigned*)((char*)lookup[i]+24)==(unsigned)category_id_index(ids,3,id));}
 fixture();genres[0]=15;assert(!opente3_channel_categories_obtain(surfer) && !base_calls); /* Native HD. */
 fixture();genres[0]=254;assert(!opente3_channel_categories_obtain(surfer) && !base_calls); /* Native favourites. */
 fixture();category_wire="OPENTE3_CHANNEL_CATEGORIES\t1\n1 0 7 00000000000000000000000000000099\n";
 assert(!opente3_channel_categories_obtain(surfer) && !base_calls && !removes);
 fixture();index_wire="100\t1\t0\t256\n100\t2\t0\t256\n300\t3\t0\t256\n";
 assert(!opente3_channel_categories_obtain(surfer) && !base_calls);
 fixture();index_wire=NULL;assert(!opente3_channel_categories_obtain(surfer) && !base_calls);
 fixture();struct CategoryTable table={0};assert(category_load(&table));original_base(surfer);
 *(unsigned*)(records[0]+24)=99;assert(!category_filter(surfer,&table,genres,1) && !removes);
 puts("Original UK category private IDs, ID lookup ordinals, multi-genre, empty list and identity rejection passed");
 puts("Home Guide capability scope, original getter, ABI guards and exact GOT targets passed");
 return 0;
}
