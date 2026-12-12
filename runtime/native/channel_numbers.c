/* Staged original-UI channel-number adapter, Premiere 20.7.4d only.
 *
 * Opt-in requires OPENTE3_CHANNEL_NUMBER_ADAPTER=1 and a separately prepared
 * /etc/opente3-channel-numbers.tsv. No native DB or transport-map writes.
 * Formatting passes a stack copy to the stock method. Numeric entry is
 * inverted once at CommitNumber, before the original tune/Guide lookup.
 * The original iterator applies ownership/RECEIVED/favorite/genre filters
 * first; only its PRIVATE ID vector is then sorted before pagination.
 * Shared cache links, ID hash tables and station/recording IDs never change.
 */
#define _GNU_SOURCE
#ifndef OPENTE3_CHANNEL_NUMBERS_TEST
#include <dlfcn.h>
#include <sys/mman.h>
#include <unistd.h>
#endif
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "channel_numbers.h"

static struct ChannelNumberTable channel_numbers;
static int channel_numbers_loaded;
static __thread unsigned channel_number_format_depth;

static int number_uuid(const char *text) {
 if(strlen(text)!=32)return 0;
 for(unsigned i=0;i<32;i++)if(!((text[i]>='0'&&text[i]<='9')||(text[i]>='a'&&text[i]<='f')))return 0;
 return 1;
}
static int load_channel_numbers(void) {
 int loaded=__atomic_load_n(&channel_numbers_loaded,__ATOMIC_ACQUIRE);
 /* A second UI thread must not treat a half-loaded custom table as Default
  * and send an uninverted custom number to the original tune service. */
 while(loaded==1)loaded=__atomic_load_n(&channel_numbers_loaded,__ATOMIC_ACQUIRE);
 if(loaded)return channel_numbers.count!=0;
 if(!__sync_bool_compare_and_swap(&channel_numbers_loaded,0,1))return load_channel_numbers();
 FILE *file=fopen("/etc/opente3-channel-numbers.tsv","r");
 if(!file){__atomic_store_n(&channel_numbers_loaded,2,__ATOMIC_RELEASE);return 0;}
 char line[256],extra;int retry=0,ok=fgets(line,sizeof line,file) && !strcmp(line,"OPENTE3_CHANNEL_NUMBERS\t1\tcustom\n");
 struct ChannelNumberTable *pending=calloc(1,sizeof *pending);
 if(!pending){fclose(file);__atomic_store_n(&channel_numbers_loaded,2,__ATOMIC_RELEASE);return 0;}
 while(ok && fgets(line,sizeof line,file)) {
  unsigned major,minor,shown_major,shown_minor;char uuid[33];
  if(!strchr(line,'\n') || pending->count==CHANNEL_NUMBER_LIMIT ||
     sscanf(line,"%u %u %u %u %32s %c",&major,&minor,&shown_major,&shown_minor,uuid,&extra)!=5 ||
     !channel_number_valid(major,minor) || !channel_number_valid(shown_major,shown_minor) || !number_uuid(uuid)){ok=0;break;}
  struct ChannelNumberRow *row=pending->rows+pending->count++;
  row->native=channel_number_pack(major,minor);row->display=channel_number_pack(shown_major,shown_minor);
  memcpy(row->uuid,uuid,33);
 }
 if(ferror(file))ok=0;
 fclose(file);
 /* Cross-check every UUID against the ORIGINAL transport capability map,
  * then bind its ID only from the firmware's original exported definitions.
  * The packed ID layout is deliberately not used to manufacture IDs. */
 const char *paths[]={"/etc/opente3-jellyfin-channel-map.tsv","/run/opente3-channel-index.tsv"};
 for(unsigned kind=0;ok && kind<2;kind++) {
  /* myworld starts before the serial original channel export. Its early
   * service iterators must remain canonical, then retry once the original
   * index has been published before SiHost starts. Never cache that absence
   * as a permanent rejection of this otherwise valid session snapshot. */
  file=fopen(paths[kind],"r");if(!file){ok=0;retry=1;break;}
  unsigned count=0;unsigned char *seen=calloc(pending->count?pending->count:1,1);
  if(!seen){fclose(file);ok=0;break;}
  while(ok && fgets(line,sizeof line,file)) {
   unsigned major,minor,bits;uint64_t id=0;char uuid[33];
   int fields=kind ? sscanf(line,"%" SCNu64 " %u %u %u %c",&id,&major,&minor,&bits,&extra) :
                     sscanf(line,"%u %u %32s %c",&major,&minor,uuid,&extra);
   if(!strchr(line,'\n') || fields!=(kind?4:3) || !channel_number_valid(major,minor)){ok=0;break;}
   unsigned found=0;uint32_t native=channel_number_pack(major,minor);
   for(unsigned i=0;i<pending->count;i++)if(pending->rows[i].native==native) {
    if(seen[i] || (kind?!id:strcmp(pending->rows[i].uuid,uuid))){ok=0;break;}
    seen[i]=1;found=1;count++;if(kind)pending->rows[i].id=id;break;
   }
   if(!found)ok=0;
  }
  if(ferror(file) || count!=pending->count)ok=0;
  fclose(file);free(seen);
 }
 if(ok && pending->count && channel_number_table_valid(pending))channel_numbers=*pending;
 free(pending);
 if(!channel_numbers.count && !retry)fprintf(stderr,"OPENTE3_CHANNEL_NUMBERS_REJECTED original_identity_crosscheck\n");
 else if(channel_numbers.count)fprintf(stderr,"OPENTE3_CHANNEL_NUMBERS_LOADED channels=%u\n",channel_numbers.count);
 __atomic_store_n(&channel_numbers_loaded,retry?0:2,__ATOMIC_RELEASE);
 return channel_numbers.count!=0;
}
static uint32_t shown_number(const uint32_t *native) {
 return native && load_channel_numbers() && !channel_number_format_depth ?
        channel_number_display(&channel_numbers,*native) : native?*native:CHANNEL_NUMBER_INVALID;
}
typedef void (*CompoundNumber)(void*,const uint32_t*);
static CompoundNumber original_hd_number,original_sd_number;
/* PrimeChannelNum is mangled as taking TvChannelNumber by value. This
 * nontrivial C++ class uses an invisible reference in the original o32 ABI:
 * 0x157d2bc loads its packed word from 0(a1), and 0x157d2dc from 0(s1).
 * Do not substitute a scalar-value C signature based on the mangled name. */
static CompoundNumber original_prime_number;
static void hd_number(void *self,const uint32_t *native) {
 uint32_t shown=shown_number(native);channel_number_format_depth++;
 original_hd_number(self,native?&shown:NULL);channel_number_format_depth--;
}
static void sd_number(void *self,const uint32_t *native) {
 uint32_t shown=shown_number(native);channel_number_format_depth++;
 original_sd_number(self,native?&shown:NULL);channel_number_format_depth--;
}
static void prime_number(void *self,const uint32_t *native) {
 uint32_t shown=shown_number(native);channel_number_format_depth++;
 original_prime_number(self,native?&shown:NULL);channel_number_format_depth--;
}
/* C++ TmkString return uses the o32 hidden result pointer, then this/number. */
typedef void *(*PresentationNumber)(void*,const void*,const uint32_t*);
static PresentationNumber original_presentation_number;
static void *presentation_number(void *result,const void *self,const uint32_t *native) {
 uint32_t shown=shown_number(native);channel_number_format_depth++;
 void *reply=original_presentation_number(result,self,native?&shown:NULL);channel_number_format_depth--;return reply;
}
typedef void *(*ProgramNumber)(void*,const uint32_t*);
static ProgramNumber original_program_number;
static void *program_number(void *result,const uint32_t *native) {
 uint32_t shown=shown_number(native);channel_number_format_depth++;
 void *reply=original_program_number(result,native?&shown:NULL);channel_number_format_depth--;return reply;
}
static void (*original_row_layout)(void*);
static void *(*original_number_string_assign)(void*,const void*);
static void (*original_number_string_destroy)(void*);
static void row_layout(void *self) {
 original_row_layout(self);
 if(!self || !*((unsigned char*)self+0x19) || !load_channel_numbers())return;
#ifdef OPENTE3_CHANNEL_NUMBER_DEFINITION_POINTER
 const void *definition=OPENTE3_CHANNEL_NUMBER_DEFINITION_POINTER(self);
#else
 const void *definition=*(const void**)((char*)self+0x1c);
#endif
 if(!definition)return;
 uint32_t native;memcpy(&native,(const char*)definition+0x3c,sizeof native);
 uint32_t shown=channel_number_display(&channel_numbers,native);
 if(shown==native)return;
 /* UpdateLayout's simple-number branch formats the original major directly,
  * bypassing SetCompoundChanNum. Replace only this row's private text after
  * its normal layout. The shared definition/cache and all identities stay
  * untouched. The original formatter and paint/bounds code retain the stock
  * number spelling, font and geometry, including custom subchannels. */
 uint32_t text[2]={0};channel_number_format_depth++;
 original_program_number(text,&shown);channel_number_format_depth--;
 original_number_string_assign((char*)self+0x44,text);
 original_number_string_destroy(text);
}
static void (*original_commit_number)(void*,uint32_t*);
static void commit_number(void *self,uint32_t *number) {
 original_commit_number(self,number);
 if(number && load_channel_numbers())*number=channel_number_tune(&channel_numbers,*number);
}

static void *private_array(void *array,unsigned *count,unsigned *stride) {
 unsigned char *raw=array;uint16_t size;int16_t width;
 memcpy(&size,raw+10,2);memcpy(&width,raw+12,2);
 *count=size;*stride=(unsigned)width;
 if(size>CHANNEL_NUMBER_LIMIT || width!=8 || raw[15]>1)return NULL;
#ifdef OPENTE3_CHANNEL_NUMBER_ARRAY_POINTER
 return raw[15]?OPENTE3_CHANNEL_NUMBER_ARRAY_POINTER(raw+4):(void*)(raw+4);
#else
 return raw[15]?*(void**)(raw+4):(void*)(raw+4);
#endif
}
/* C1 has seventeen explicit arguments; uint64_t body retains its native o32
 * alignment. Reverse/wrap/options/filters pass through byte-for-byte. */
typedef void (*IteratorConstructor)(void*,const void*,unsigned,unsigned,unsigned,unsigned,const void*,unsigned char,unsigned,unsigned char,unsigned,uint64_t,unsigned char,unsigned,unsigned,unsigned,unsigned,unsigned);
static IteratorConstructor original_iterator_constructor;
static void (*original_iterator_next)(void*);
static void iterator_constructor(void *self,const void *filter,unsigned a,unsigned b,unsigned c,unsigned d,
 const void *anchor,unsigned char reverse,unsigned wrap,unsigned char nearest,unsigned options,uint64_t body,
 unsigned char extra,unsigned e,unsigned f,unsigned g,unsigned h,unsigned sort) {
 original_iterator_constructor(self,filter,a,b,c,d,anchor,reverse,wrap,nearest,options,body,extra,e,f,g,h,sort);
 if(!self || *(uint32_t*)((char*)self+0x40) || body || sort==2 || sort>2 || !load_channel_numbers())return;
 unsigned count,stride;void *ids=private_array((char*)self+0x78,&count,&stride);
 if(!ids || !count)return;
 int *start=(int*)((char*)self+0x68),*current=(int*)((char*)self+0x6c);
 uint64_t start_id=0,current_id=0;
 if(*start>=0 && (unsigned)*start<count)memcpy(&start_id,(char*)ids+(unsigned)*start*stride,8);
 if(*current>=0 && (unsigned)*current<count)memcpy(&current_id,(char*)ids+(unsigned)*current*stride,8);
 /* Stock Settings Channel List requests ALL definition fields, no source
  * filter and only excludeAnyBits=HIDDEN. It deliberately includes channels
  * with RECEIVED cleared, including unmapped original orphan rows. Their
  * IDs remain an unchanged stable tail; they acquire no custom tune alias.
  * The four primary masks are includeAll/includeAny/excludeAll/excludeAny;
  * anchor-specific secondary masks must also be absent for this scope. */
 /* The original manager normalizes this query before C1: when neither
  * include mask requests bit0x80000, it adds that bit to excludeAny.
  * Accept only that exact normalized stock-All form as well as raw HIDDEN. */
 int all_channels=!filter && !a && !b && !c && (d==1 || d==0x80001) && options==UINT32_MAX && !e && !f && !g && !h;
 if(!(all_channels?channel_number_sort_ids_policy(&channel_numbers,ids,count,stride,1):
                   channel_number_sort_ids(&channel_numbers,ids,count,stride)))return;
 if(start_id)*start=channel_number_id_index(ids,count,stride,start_id);
 if(current_id)*current=channel_number_id_index(ids,count,stride,current_id);
 if(!anchor) {
  /* A top/bottom window must start at the custom endpoint. Ask the original
   * Next to load/refcount its own canonical definition from the sorted IDs. */
  /* Next's ordinary path increments before loading; its original nearest
   * candidate path loads the exact supplied ID without skipping the first
   * row. Set that PRIVATE candidate to the custom endpoint and let Next
   * perform all original lookups/refcount transitions. */
  unsigned endpoint=*((unsigned char*)self+0x30)?count-1:0;
  memcpy((char*)self+0x60,(char*)ids+endpoint*stride,8);
  *((unsigned char*)self+0x74)=1;
  original_iterator_next(self);
 }
 static unsigned traced;if(traced++<8)fprintf(stderr,"OPENTE3_CHANNEL_NUMBERS_ITERATOR sorted=%u anchored=%d all_channels=%d\n",count,anchor!=NULL,all_channels);
}
static void (*original_surfer_obtain)(void*);
static void (*original_genre_obtain)(void*),(*original_virgin_obtain)(void*);
static void *surfer_index_entry(void *self,unsigned index) {
#ifdef OPENTE3_CHANNEL_NUMBER_INDEX_AT
 return OPENTE3_CHANNEL_NUMBER_INDEX_AT(self,index);
#else
 void **entries=*(void***)((char*)self+0x28);return entries?entries[index]:NULL;
#endif
}
static void sort_surfer(void *self) {
 if(!self || *(unsigned*)((char*)self+0x20)==2 || !load_channel_numbers())return;
 unsigned count,stride;void *ids=private_array((char*)self+0x34,&count,&stride);
 if(!ids || !count || *(uint16_t*)((char*)self+0x2e)!=count)return;
 /* The original surfer also owns a private ID-sorted lookup vector whose
  * records store the ID-vector ordinal at +24. Keep ID sorting and every
  * key unchanged; update ONLY each ordinal after the private view is sorted.
  * Otherwise a post-refresh Channel Up would index the old ordering. */
 for(unsigned i=0;i<count;i++) {
  void *entry=surfer_index_entry(self,i);uint64_t id=0;
  if(!entry)return;
  memcpy(&id,(char*)entry+16,8);
  if(channel_number_id_index(ids,count,stride,id)<0)return;
 }
 int *current=(int*)((char*)self+0x54);uint64_t current_id=0;
 if(*current>=0 && (unsigned)*current<count)memcpy(&current_id,(char*)ids+(unsigned)*current*stride,8);
 if(!channel_number_sort_ids(&channel_numbers,ids,count,stride))return;
 for(unsigned i=0;i<count;i++) {
  void *entry=surfer_index_entry(self,i);uint64_t id;memcpy(&id,(char*)entry+16,8);
  *(unsigned*)((char*)entry+24)=(unsigned)channel_number_id_index(ids,count,stride,id);
 }
 if(current_id)*current=channel_number_id_index(ids,count,stride,current_id);
}
static void surfer_obtain(void *self) {original_surfer_obtain(self);sort_surfer(self);}
static void genre_obtain(void *self) {original_genre_obtain(self);sort_surfer(self);}
extern int opente3_channel_categories_obtain(void *) __attribute__((weak));
static void virgin_obtain(void *self) {
 if(!opente3_channel_categories_obtain || !opente3_channel_categories_obtain(self))original_virgin_obtain(self);
 sort_surfer(self);
}

#ifndef OPENTE3_CHANNEL_NUMBERS_TEST
static unsigned number_slots(uintptr_t target,uintptr_t replacement) {
 /* Exact Premiere .got bounds; first verify all named firmware methods below.
  * This never changes text instructions, stored binaries or DB records. */
 uintptr_t first=0x2e21000u,last=first+0x110f94u;
 unsigned count=0;
 for(uintptr_t *slot=(uintptr_t*)first;slot<(uintptr_t*)last;slot++)if(*slot==target){if(replacement)*slot=replacement;count++;}
 return count;
}
__attribute__((constructor)) static void install_channel_numbers(void) {
 const char *enabled=getenv("OPENTE3_CHANNEL_NUMBER_ADAPTER");
 if(!getenv("OPENTE3_LINUX_USER") || !enabled || strcmp(enabled,"1"))return;
 const char *constructor="_ZN27TvNpkSqlChannelListIteratorC1EPK25TvNpkChannelDefinitionTmk20TvNpkChannelBitFieldS3_S3_S3_S2_b27TvNpkChannelIterateWrapTypeb29TvNpkChannelDefinitionOptionsybS3_S3_S3_S3_21TvNpkChannelSortTypes";
 uintptr_t *genre_table=dlsym(RTLD_DEFAULT,"_ZTV23DbSqlGenreChannelSurfer");
 uintptr_t *virgin_table=dlsym(RTLD_DEFAULT,"_ZTV26DbVirginGenreChannelSurfer");
 uintptr_t *hd_table=dlsym(RTLD_DEFAULT,"_ZTVN21TvHdGridGuideGutsBase28TvGuideHdNumCallSignListItemE");
 uintptr_t *sd_table=dlsym(RTLD_DEFAULT,"_ZTVN15TvGridGuideGuts28TvGuideSdNumCallSignListItemE");
 uintptr_t *base_table=dlsym(RTLD_DEFAULT,"_ZTVN19TvGridGuideBaseGuts21TvNumCallSignListItemE");
 if((uintptr_t)genre_table!=0x2dd7ff0 || (uintptr_t)virgin_table!=0x2dd7fc8 || genre_table[8]!=0x209cd48 || virgin_table[8]!=0x209c114)return;
 /* Guide rows invoke virtual SetCompoundChanNum through their original
  * vptr, not the GOT. Guard those exact Premiere slots before changing any
  * boundary so row labels agree with numeric entry and the live banner. */
 if((uintptr_t)hd_table!=0x2daa458 || (uintptr_t)sd_table!=0x2d7b2c8 || hd_table[9]!=0x15c969c || sd_table[9]!=0x10aea78)return;
 if((uintptr_t)base_table!=0x2dab1b0 || base_table[13]!=0x15df720 || hd_table[13]!=0x15df720 || sd_table[13]!=0x15df720)return;
 original_number_string_assign=dlsym(RTLD_DEFAULT,"_ZN9TmkStringaSERKS_");
 original_number_string_destroy=dlsym(RTLD_DEFAULT,"_ZN9TmkStringD1Ev");
 if(!original_number_string_assign || !original_number_string_destroy)return;
 struct {const char *symbol;uintptr_t address,replacement;void **original;} hooks[]={
  {"_ZN21TvHdGridGuideGutsBase28TvGuideHdNumCallSignListItem18SetCompoundChanNumERK15TvChannelNumber",0x15c969c,(uintptr_t)hd_number,(void**)&original_hd_number},
  {"_ZN15TvGridGuideGuts28TvGuideSdNumCallSignListItem18SetCompoundChanNumERK15TvChannelNumber",0x10aea78,(uintptr_t)sd_number,(void**)&original_sd_number},
  {"_ZNK18TvPresentationUtil21ChannelNumberToStringERK15TvChannelNumber",0x2397e04,(uintptr_t)presentation_number,(void**)&original_presentation_number},
  {"_ZN19TvProgramFormatUtil21ChannelNumberToStringERK15TvChannelNumber",0x23d08c4,(uintptr_t)program_number,(void**)&original_program_number},
  {"_ZN19TvGridGuideBaseGuts21TvNumCallSignListItem12UpdateLayoutEv",0x15df720,(uintptr_t)row_layout,(void**)&original_row_layout},
  {"_ZN20TvChannelTextControl12CommitNumberER15TvChannelNumber",0x157d218,(uintptr_t)commit_number,(void**)&original_commit_number},
  {"_ZN20TvChannelTextControl15PrimeChannelNumE15TvChannelNumber",0x157d29c,(uintptr_t)prime_number,(void**)&original_prime_number},
  {constructor,0x262a148,(uintptr_t)iterator_constructor,(void**)&original_iterator_constructor},
  {"_ZN18DbSqlChannelSurfer19ObtainChannelIdListEv",0x209b8b4,(uintptr_t)surfer_obtain,(void**)&original_surfer_obtain},
  {"_ZN23DbSqlGenreChannelSurfer19ObtainChannelIdListEv",0x209cd48,(uintptr_t)genre_obtain,(void**)&original_genre_obtain},
  {"_ZN26DbVirginGenreChannelSurfer19ObtainChannelIdListEv",0x209c114,(uintptr_t)virgin_obtain,(void**)&original_virgin_obtain},
 };
 original_iterator_next=dlsym(RTLD_DEFAULT,"_ZN27TvNpkSqlChannelListIterator4NextEv");
 if((uintptr_t)original_iterator_next!=0x2629c34)return;
 for(unsigned i=0;i<sizeof hooks/sizeof *hooks;i++)if((uintptr_t)dlsym(RTLD_DEFAULT,hooks[i].symbol)!=hooks[i].address)return;
 /* Preflight every slot before installing any wrapper: all presentation,
  * numeric-entry and ordering hooks are one indivisible opt-in feature. */
 for(unsigned i=0;i<sizeof hooks/sizeof *hooks;i++)if(!number_slots(hooks[i].address,0))return;
 long size=sysconf(_SC_PAGESIZE);if(size<=0)return;
 uintptr_t first=0x2e21000u,last=first+0x110f94u,base=first&~((uintptr_t)size-1);
 if(mprotect((void*)base,last-base,PROT_READ|PROT_WRITE))return;
 uintptr_t genre_page=(uintptr_t)genre_table&~((uintptr_t)size-1),virgin_page=(uintptr_t)virgin_table&~((uintptr_t)size-1);
 if(mprotect((void*)genre_page,size,PROT_READ|PROT_WRITE) || mprotect((void*)virgin_page,size,PROT_READ|PROT_WRITE))return;
 uintptr_t hd_page=(uintptr_t)hd_table&~((uintptr_t)size-1),sd_page=(uintptr_t)sd_table&~((uintptr_t)size-1);
 if(mprotect((void*)hd_page,size,PROT_READ|PROT_WRITE) || mprotect((void*)sd_page,size,PROT_READ|PROT_WRITE))return;
 uintptr_t base_page=(uintptr_t)base_table&~((uintptr_t)size-1);
 if(mprotect((void*)base_page,size,PROT_READ|PROT_WRITE))return;
 unsigned count=0;
 for(unsigned i=0;i<sizeof hooks/sizeof *hooks;i++) {
  *hooks[i].original=(void*)hooks[i].address;
  unsigned slots=number_slots(hooks[i].address,hooks[i].replacement);
  count+=slots;
 }
 genre_table[8]=(uintptr_t)genre_obtain;virgin_table[8]=(uintptr_t)virgin_obtain;
 hd_table[9]=(uintptr_t)hd_number;sd_table[9]=(uintptr_t)sd_number;
 base_table[13]=hd_table[13]=sd_table[13]=(uintptr_t)row_layout;
 fprintf(stderr,"OPENTE3_CHANNEL_NUMBERS_STAGED hooks=%u virtual_slots=7\n",count);
}
#endif
