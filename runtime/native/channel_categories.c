/* Original Premiere UK Guide service-theme filter. Data-only sidecar; no DB
 * writes. The base SQL surfer still applies original channelBits/body/sort
 * restrictions. Filter only its PRIVATE ID list and ID-sorted lookup array.
 * Refcounted lookup removals use the firmware's own TmkGenericArray::Remove.
 * channel_numbers.c calls this boundary before its independent number sort.
 */
#define _GNU_SOURCE
#include <stdint.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "guide_filter_request.h"
#ifndef OPENTE3_CHANNEL_CATEGORIES_TEST
#include <dlfcn.h>
#include <sys/mman.h>
#include <unistd.h>
#endif
#ifndef OPENTE3_CHANNEL_CATEGORIES_TEST
#include "guide_empty_state.h"
#endif

#define CATEGORY_LIMIT 10000
struct CategoryRow {unsigned major,minor,genre;uint64_t id;char uuid[33];};
struct CategoryTable {unsigned count;struct CategoryRow rows[CATEGORY_LIMIT];};
static void (*category_base_obtain)(void *);
static void (*category_original_obtain)(void *);
static void (*category_remove)(void *,int,int);
static unsigned char (*category_original_filter_cap)(void);
static int (*category_original_desired_filter)(void *,int *,int *);
static unsigned category_desired_filter_traces;
static void (*category_group_data)(void **);
static void (*category_update_filter)(void *,long);
static void (*category_group_downref)(void *);
static int category_filter_cap_enabled(void);

static int category_apply_guide_request(void) {
 if(!category_group_data || !category_update_filter || !category_group_downref ||
    !category_filter_cap_enabled() || !guide_request_pending())return 0;
 void *group=NULL;category_group_data(&group);if(!group)return 0;
 int genre=0,applied=guide_request_take(&genre);
 if(applied) {
  category_update_filter(group,(long)genre);
  fprintf(stderr,"OPENTE3_GUIDE_CATEGORY_HANDOFF genre=%d\n",genre);
 }
 category_group_downref(group);return applied;
}

/* Diagnostic only: preserve the original Guide request and report its two
 * resolved genre arguments. Bounded, numeric output contains no media data. */
static int category_desired_filter(void *self,int *primary,int *secondary) {
 category_apply_guide_request();
 int result=category_original_desired_filter(self,primary,secondary);
 if(category_desired_filter_traces++<16)
  fprintf(stderr,"OPENTE3_GUIDE_FILTER_REQUEST primary=%d secondary=%d\n",
   primary?*primary:-1,secondary?*secondary:-1);
 return result;
}
static int category_desired_filter_guard(uintptr_t address,const uint32_t *code) {
 return address==0x15d4920u && code && code[0]==0x3c1c0193u &&
        code[1]==0x279c5848u && code[2]==0x0399e021u && code[3]==0x27bdffc0u;
}
static unsigned category_desired_filter_retarget(uint32_t *slots,unsigned count,uint32_t replacement) {
 unsigned changed=0;
 for(unsigned i=0;i<count;i++)if(slots[i]==0x15d4920u){slots[i]=replacement;changed++;}
 return changed;
}

static int category_remove_import_guard(uintptr_t primary,uintptr_t alias) {
 return primary && primary==alias;
}

static int category_filter_cap_enabled(void) {
 const char *enabled=getenv("OPENTE3_CHANNEL_CATEGORY_ADAPTER");
 const char *layout=getenv("OPENTE3_UI_LAYOUT");
 if(!getenv("OPENTE3_LINUX_USER") || !enabled || strcmp(enabled,"1") ||
    !layout || strcmp(layout,"home_live"))return 0;
 FILE *file=fopen("/run/opente3-channel-categories.tsv","r");if(!file)return 0;
 char header[32];int valid=fgets(header,sizeof header,file) && !strcmp(header,"OPENTE3_CHANNEL_CATEGORIES\t1\n");
 fclose(file);return valid;
}
static unsigned char category_filter_cap(void) {
 unsigned char original=category_original_filter_cap?category_original_filter_cap():0;
 return !original && category_filter_cap_enabled()?1:original;
}
static int category_filter_cap_guard(uintptr_t address,const uint32_t *code) {
 return address==0x23c73fcu && code && code[0]==0x3c1c00b0u &&
        code[1]==0x279c34b8u && code[2]==0x0399e021u && code[3]==0x27bdffe0u;
}
static unsigned category_filter_cap_retarget(uint32_t *slots,unsigned count,uint32_t replacement) {
 unsigned changed=0;
 for(unsigned i=0;i<count;i++)if(slots[i]==0x23c73fcu){slots[i]=replacement;changed++;}
 return changed;
}

static int category_valid(unsigned genre) {
 return genre==0 || genre==5 || genre==6 || genre==7 || genre==8 ||
        genre==9 || genre==10 || genre==18;
}
static int category_uuid(const char *text) {
 if(strlen(text)!=32)return 0;
 for(unsigned i=0;i<32;i++)if(!((text[i]>='0'&&text[i]<='9')||(text[i]>='a'&&text[i]<='f')))return 0;
 return 1;
}
static int category_load(struct CategoryTable *table) {
 FILE *file=fopen("/run/opente3-channel-categories.tsv","r");if(!file)return 0;
 char line[256],extra;int ok=fgets(line,sizeof line,file) && !strcmp(line,"OPENTE3_CHANNEL_CATEGORIES\t1\n");
 while(ok && fgets(line,sizeof line,file)) {
  struct CategoryRow row={0};
  if(!strchr(line,'\n') || table->count==CATEGORY_LIMIT ||
     sscanf(line,"%u %u %u %32s %c",&row.major,&row.minor,&row.genre,row.uuid,&extra)!=4 ||
     !row.major || row.major>65535 || row.minor>32767 || !category_valid(row.genre) || !category_uuid(row.uuid)){ok=0;break;}
  for(unsigned i=0;i<table->count;i++)if((table->rows[i].major==row.major && table->rows[i].minor==row.minor) || !strcmp(table->rows[i].uuid,row.uuid)){ok=0;break;}
  if(ok)table->rows[table->count++]=row;
 }
 if(ferror(file))ok=0;
 fclose(file);
 /* Bind identities ONLY through the unchanged transport capability map and
  * an export by the original firmware. Never derive IDs from packed bits. */
 const char *paths[]={"/etc/opente3-jellyfin-channel-map.tsv","/run/opente3-channel-index.tsv"};
 for(unsigned kind=0;ok && kind<2;kind++) {
  file=fopen(paths[kind],"r");if(!file){ok=0;break;}
  unsigned count=0;unsigned char *seen=calloc(table->count?table->count:1,1);
  if(!seen){fclose(file);return 0;}
  while(ok && fgets(line,sizeof line,file)) {
   unsigned major,minor,bits;uint64_t id=0;char identity[33];
   int fields=kind?sscanf(line,"%" SCNu64 " %u %u %u %c",&id,&major,&minor,&bits,&extra):
                   sscanf(line,"%u %u %32s %c",&major,&minor,identity,&extra);
   if(!strchr(line,'\n') || fields!=(kind?4:3) || !major || major>65535 || minor>32767){ok=0;break;}
   for(unsigned i=0;i<table->count;i++)if(table->rows[i].major==major && table->rows[i].minor==minor) {
    if(seen[i] || (kind?!id:strcmp(table->rows[i].uuid,identity))){ok=0;break;}
    if(kind) {
     for(unsigned j=0;j<i;j++)if(table->rows[j].id==id){ok=0;break;}
     table->rows[i].id=id;
    }
    seen[i]=1;count++;break;
   }
  }
  if(ferror(file) || count!=table->count)ok=0;
  fclose(file);free(seen);
 }
 for(unsigned i=0;ok && i<table->count;i++)for(unsigned j=0;j<i;j++)if(table->rows[i].id==table->rows[j].id){ok=0;break;}
 return ok;
}
static void *category_array(void *array,unsigned width,unsigned *count) {
 unsigned char *raw=array;uint16_t size;int16_t stride;
 memcpy(&size,raw+10,2);memcpy(&stride,raw+12,2);
 if(size>CATEGORY_LIMIT || stride!=(int)width || raw[15]>1)return NULL;
 *count=size;
#ifdef OPENTE3_CHANNEL_CATEGORY_ARRAY_POINTER
 return raw[15]?OPENTE3_CHANNEL_CATEGORY_ARRAY_POINTER(raw+4):(void*)(raw+4);
#else
 return raw[15]?*(void**)(raw+4):(void*)(raw+4);
#endif
}
static void *category_index_at(void *self,unsigned index) {
#ifdef OPENTE3_CHANNEL_CATEGORY_INDEX_AT
 return OPENTE3_CHANNEL_CATEGORY_INDEX_AT(self,index);
#else
 void **entries=*(void***)((char*)self+0x28);return entries?entries[index]:NULL;
#endif
}
static int category_id_index(const void *ids,unsigned count,uint64_t id) {
 for(unsigned i=0;i<count;i++){uint64_t value;memcpy(&value,(const char*)ids+i*8,8);if(value==id)return (int)i;}
 return -1;
}
static int category_keep(const struct CategoryTable *table,uint64_t id,const uint32_t *genres,unsigned genre_count) {
 for(unsigned i=0;i<table->count;i++)if(table->rows[i].id==id) {
  for(unsigned j=0;j<genre_count;j++)if(table->rows[i].genre==genres[j])return 1;
  break;
 }
 return 0;
}
static int category_filter(void *self,const struct CategoryTable *table,const uint32_t *genres,unsigned genre_count) {
 unsigned count=0;void *ids=category_array((char*)self+0x34,8,&count);
 if(!ids || *(uint16_t*)((char*)self+0x2e)!=count)return 0;
 unsigned char *keep=calloc(count?count:1,1);if(!keep)return 0;
 /* Complete structural validation before changing either private array. */
 for(unsigned i=0;i<count;i++) {
  void *entry=category_index_at(self,i);uint64_t id=0;
  if(!entry){free(keep);return 0;}memcpy(&id,(char*)entry+16,8);
  int at=category_id_index(ids,count,id);
  if(at<0 || *(unsigned*)((char*)entry+24)!=(unsigned)at){free(keep);return 0;}
  keep[i]=(unsigned char)category_keep(table,id,genres,genre_count);
 }
 uint64_t current_id=0;int *current=(int*)((char*)self+0x54);
 if(*current>=0 && (unsigned)*current<count)memcpy(&current_id,(char*)ids+*current*8,8);
 /* Remove backwards; the original routine shifts/refcounts the lookup
  * records and updates its count. The ID keys remain sorted and immutable. */
 for(unsigned i=count;i>0;i--)if(!keep[i-1])category_remove((char*)self+0x24,(int)i-1,1);
 free(keep);
 unsigned retained=0;
 for(unsigned i=0;i<count;i++) {
  uint64_t id;memcpy(&id,(char*)ids+i*8,8);
  if(category_keep(table,id,genres,genre_count)){memcpy((char*)ids+retained*8,&id,8);retained++;}
 }
 *(uint16_t*)((char*)self+0x3e)=(uint16_t)retained;
 for(unsigned i=0;i<retained;i++) {
  void *entry=category_index_at(self,i);uint64_t id;memcpy(&id,(char*)entry+16,8);
  *(unsigned*)((char*)entry+24)=(unsigned)category_id_index(ids,retained,id);
 }
 int restored=category_id_index(ids,retained,current_id);*current=restored>=0?restored:0;
 return 1;
}
/* Return 1 only when this adapter has supplied the complete original list.
 * All Channels (253), Favourites (254), HD (15) and unknown native genres
 * retain their original non-Virgin paths. Missing/invalid sidecars fail back
 * to the unmodified native genre obtain; no broad All Channels fallback. */
int opente3_channel_categories_obtain(void *self) {
 if(!self || !category_base_obtain || !category_remove)return 0;
 unsigned genre_count=0;uint32_t *genres=category_array((char*)self+0x6c,4,&genre_count);
 if(!genres || !genre_count || genre_count>2)return 0;
 for(unsigned i=0;i<genre_count;i++)if(!category_valid(genres[i]) || !genres[i])return 0;
 struct CategoryTable *table=calloc(1,sizeof *table);if(!table)return 0;
 if(!category_load(table)){free(table);return 0;}
 category_base_obtain(self);
 int ok=category_filter(self,table,genres,genre_count);free(table);
 /* If an unexpected private layout fails validation, discard the broad
  * base result by letting the original genre method repopulate it. */
 return ok;
}
#if !defined(OPENTE3_CHANNEL_CATEGORIES_TEST) || defined(OPENTE3_CHANNEL_CATEGORIES_TEST_INSTALL)
static void category_enable_filter_cap(void) {
 if(!category_filter_cap_enabled())return;
 void *getter=dlsym(RTLD_DEFAULT,"_ZN7TvUiCap26GetEngrAllowGuideFilteringEv");
 if(!category_filter_cap_guard((uintptr_t)getter,getter))return;
 /* Original GetDesiredGenreFilter otherwise ignores the valid Genre URI.
  * Retarget only this getter's references; its initializer still runs and
  * every stored capability, including all partner flags, stays intact. */
 long page=sysconf(_SC_PAGESIZE);if(page<=0)return;
 uintptr_t first=0x2e21000u,last=first+0x110f94u,base=first&~((uintptr_t)page-1);
 if(mprotect((void*)base,last-base,PROT_READ|PROT_WRITE))return;
 category_original_filter_cap=getter;
 unsigned changed=category_filter_cap_retarget((uint32_t*)first,(unsigned)((last-first)/4),
  (uint32_t)(uintptr_t)category_filter_cap);
 fprintf(stderr,"OPENTE3_GUIDE_FILTER_CAPABILITY home_live=1 category_sidecar=1 slots=%u\n",changed);
 void *desired=dlsym(RTLD_DEFAULT,"_ZN19TvGuideHdBaseWidget21GetDesiredGenreFilterERiS0_");
 if(category_desired_filter_guard((uintptr_t)desired,desired)) {
  void *group=dlsym(RTLD_DEFAULT,"_ZN11TvGuideData12GetGroupDataEv");
  void *update=dlsym(RTLD_DEFAULT,"_ZN11TvGuideData19UpdateChannelFilterEl");
  /* Original GetDesiredGenreFilter calls this exact imported DownRef slot
   * for its returned TmkSmartPtr. Do not choose a global interposed owner. */
  uintptr_t downref=*(uintptr_t*)0x2f0f15cu;
  if((uintptr_t)group==0x162c1fcu && (uintptr_t)update==0x1630058u && downref) {
   category_group_data=group;category_update_filter=update;category_group_downref=(void(*)(void*))downref;
  }
  category_original_desired_filter=desired;
  unsigned traces=category_desired_filter_retarget((uint32_t*)first,(unsigned)((last-first)/4),
   (uint32_t)(uintptr_t)category_desired_filter);
  /* Exact original virtual slots in the base, grid and list HD Guides.
   * A virtual call need not use any of the method's three GOT aliases. */
  const uintptr_t slots[]={0x2daa9f0u,0x2d7c370u,0x2d7ccc8u};
  for(unsigned i=0;i<sizeof slots/sizeof *slots;i++) {
   uint32_t *slot=(uint32_t*)slots[i];
   if(*slot==0x15d4920u && !mprotect((void*)(slots[i]&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE))
    {*slot=(uint32_t)(uintptr_t)category_desired_filter;traces++;}
  }
  fprintf(stderr,"OPENTE3_GUIDE_FILTER_TRACE slots=%u limit=16 handoff=%u\n",traces,
   category_group_data && category_update_filter && category_group_downref?1u:0u);
#ifndef OPENTE3_CHANNEL_CATEGORIES_TEST
  guide_empty_install();
#endif
 }
}
static void category_obtain(void *self) {
 if(!opente3_channel_categories_obtain(self))category_original_obtain(self);
}
__attribute__((constructor)) static void install_channel_categories(void) {
 const char *enabled=getenv("OPENTE3_CHANNEL_CATEGORY_ADAPTER");
 if(!getenv("OPENTE3_LINUX_USER") || !enabled || strcmp(enabled,"1"))return;
 category_base_obtain=dlsym(RTLD_DEFAULT,"_ZN18DbSqlChannelSurfer19ObtainChannelIdListEv");
 category_original_obtain=dlsym(RTLD_DEFAULT,"_ZN26DbVirginGenreChannelSurfer19ObtainChannelIdListEv");
 uintptr_t *table=dlsym(RTLD_DEFAULT,"_ZTV26DbVirginGenreChannelSurfer");
 /* This preload also runs in tivosh/mfsd. Their address spaces must never
  * be dereferenced using tivoapp's imported-method addresses. */
 if((uintptr_t)category_base_obtain!=0x209b8b4 || (uintptr_t)category_original_obtain!=0x209c114 ||
    (uintptr_t)table!=0x2dd7fc8){category_base_obtain=NULL;return;}
 /* DT_MIPS_GOTSYM/LOCAL_GOTNO and the original dynamic symbol table pin
  * 0x2e234c4 to TmkGenericArray::Remove(int,int). Use the SAME implementation
  * as the original surfer, not RTLD_DEFAULT: libgfxcompositor also exports
  * this name and wins dlsym on the real laptop. Both original GOT aliases
  * must agree before the private refcounted array can be changed. */
 uintptr_t remove_import=*(uintptr_t*)0x2e234c4u;
 uintptr_t remove_alias=*(uintptr_t*)0x2ed8adcu;
 category_remove=(void(*)(void*,int,int))remove_import;
 if(!category_remove_import_guard(remove_import,remove_alias))
    {category_base_obtain=NULL;return;}
 category_enable_filter_cap();
 /* The number adapter owns the shared hook when enabled, and calls the
  * exported boundary above before sorting. Avoid constructor-order races. */
 const char *numbers=getenv("OPENTE3_CHANNEL_NUMBER_ADAPTER");
 if(numbers && !strcmp(numbers,"1"))return;
 if(table[8]!=0x209c114){category_base_obtain=NULL;return;}
 long page=sysconf(_SC_PAGESIZE);if(page<=0)return;
 uintptr_t first=0x2e21000u,last=first+0x110f94u,base=first&~((uintptr_t)page-1);
 if(mprotect((void*)base,last-base,PROT_READ|PROT_WRITE) ||
    mprotect((void*)((uintptr_t)table&~((uintptr_t)page-1)),page,PROT_READ|PROT_WRITE))return;
 unsigned patched=0;
 for(uintptr_t *slot=(uintptr_t*)first;slot<(uintptr_t*)last;slot++)if(*slot==0x209c114){*slot=(uintptr_t)category_obtain;patched++;}
 table[8]=(uintptr_t)category_obtain;
 fprintf(stderr,"OPENTE3_CHANNEL_CATEGORIES_STAGED slots=%u\n",patched+1);
}
#endif
