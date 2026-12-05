/* Availability tint at the original HD Guide's presentation boundary.
 * The original PaintComponent still draws every glyph, layout and asset.
 * Premiere 20.7.4d: PaintComponent 0x015ccacc; channel ref at item+28.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

typedef void (*Paint)(void*,void*,const void*,unsigned char);
static Paint original_paint;
static int color_set=-1,color_get=-1;
struct Unavailable {unsigned major,minor;};
static __thread struct Unavailable unavailable[1024];
static __thread unsigned unavailable_count;
static __thread long long last_refresh;

static int channel_unavailable(const uint8_t *channel)
{
 if(!channel || !channel[56])return 0;
 uint32_t packed=*(const uint32_t*)(channel+60);
 unsigned major=packed&65535,minor=packed>>31?(packed>>16)&32767:0;
 struct timespec now;clock_gettime(CLOCK_MONOTONIC,&now);
 long long ns=(long long)now.tv_sec*1000000000+now.tv_nsec;
 if(!last_refresh || ns-last_refresh>250000000LL) {
  last_refresh=ns;unavailable_count=0;
  FILE *file=fopen("/etc/opente3-unavailable-channels.tsv","r");
  if(file) {
   char line[80];unsigned a,b;
   while(unavailable_count<1024 && fgets(line,sizeof line,file))
    if(sscanf(line,"%u %u",&a,&b)==2 && a && a<=65535 && b<=32767)
     unavailable[unavailable_count++]=(struct Unavailable){a,b};
   fclose(file);
  }
 }
 for(unsigned n=0;n<unavailable_count;n++)
  if(unavailable[n].major==major && unavailable[n].minor==minor)return 1;
 return 0;
}
/* Programme cells: the original TvHdGridGuideGutsBase::DisplayGridRow
 * (0x015d18a4, vtable +304) receives TvVideoUtils::IsChannelSubscribed for
 * the row and passes it to DisplayGridCell, which draws an unsubscribed row
 * with its own dimmed cell background (this+404) and text style index 2.
 * IsChannelSubscribed always reports true here (TvUiCap channel subscription
 * is off), so pass false for rows on the dimmed list and let the original
 * code draw them. Row objects: guts+268 (array), channel ref at row+20. */
typedef int (*DisplayRow)(void*,void*,int,unsigned char);
static DisplayRow original_row;
static int display_row(void *guts,void *graphics,int row,unsigned char subscribed)
{
 if(subscribed && guts && row>=0) {
  void **rows=*(void***)((uint8_t*)guts+268);
  const uint8_t *entry=rows?rows[row]:NULL;
  const uint8_t *channel=entry?*(void**)(entry+20):NULL;
  static __thread unsigned calls;
  if(calls++<12)fprintf(stderr,"OPENTE3_GUIDE_ROW_CALL row=%d channel=%d number=%#x bits=%#x\n",row,
   channel?channel[56]:-1,channel?*(const uint32_t*)(channel+60):0,channel?*(const uint32_t*)(channel+44):0);
  if(channel_unavailable(channel)) {
   static __thread unsigned traced;
   if(traced++<8)fprintf(stderr,"OPENTE3_UNAVAILABLE_GUIDE_ROW_PAINT row=%d\n",row);
   subscribed=0;
  }
 }
 return original_row(guts,graphics,row,subscribed);
}
static void paint_availability(void *item,void *graphics,const void *rect,unsigned char selected)
{
 typedef unsigned long (*GetColor)(void*);
 typedef void (*SetColor)(void*,unsigned long);
 const uint8_t *channel=item?*(void**)((uint8_t*)item+28):NULL;
 if(graphics && color_get>=0 && color_set>=0 && channel_unavailable(channel)) {
  uintptr_t *methods=*(uintptr_t**)graphics;
  GetColor get=(GetColor)methods[color_get];SetColor set=(SetColor)methods[color_set];
  unsigned long before=get(graphics);
  set(graphics,0xff808080UL);
  static __thread unsigned traced;
  if(traced++<8)fprintf(stderr,"OPENTE3_UNAVAILABLE_GUIDE_LABEL_PAINT color=%#lx\n",before);
  original_paint(item,graphics,rect,selected);
  set(graphics,before);
 }else original_paint(item,graphics,rect,selected);
}
__attribute__((constructor)) static void install_channel_availability_presentation(void)
{
 if(!getenv("OPENTE3_LINUX_USER"))return;
 uintptr_t *null_methods=dlsym(RTLD_DEFAULT,"_ZTV14SiGraphicsNull");
 uintptr_t *table=dlsym(RTLD_DEFAULT,"_ZTVN21TvHdGridGuideGutsBase28TvGuideHdNumCallSignListItemE");
 void *method=dlsym(RTLD_DEFAULT,"_ZN21TvHdGridGuideGutsBase28TvGuideHdNumCallSignListItem14PaintComponentEP10SiGraphicsRK4Rectb");
 if(!null_methods || !table || (uintptr_t)method!=0x015ccacc)return;
 for(unsigned n=0;n<42;n++) {
  if(null_methods[n+2]==0x024916a4)color_set=n;
  if(null_methods[n+2]==0x024916ac)color_get=n;
 }
 if(color_get<0 || color_set<0)return;
 void *row_method=dlsym(RTLD_DEFAULT,"_ZN21TvHdGridGuideGutsBase14DisplayGridRowEP10SiGraphicsib");
 if((uintptr_t)row_method==0x015d18a4) {
  static const char *const guts[]={"_ZTV21TvHdGridGuideGutsBase","_ZTV17TvHdGridGuideGuts","_ZTV21TvPastHdGridGuideGuts"};
  unsigned long size=sysconf(_SC_PAGESIZE);int rows=0;
  for(unsigned t=0;t<sizeof guts/sizeof *guts;t++) {
   uintptr_t *vt=dlsym(RTLD_DEFAULT,guts[t]);
   if(!vt)continue;
   uintptr_t *slot=vt+2+76;  /* +304 */
   if(*slot!=(uintptr_t)row_method)continue;
   uintptr_t page=(uintptr_t)slot&~((uintptr_t)size-1);
   if(mprotect((void*)page,size,PROT_READ|PROT_WRITE))continue;
   original_row=(DisplayRow)row_method;*slot=(uintptr_t)display_row;rows++;
  }
  if(rows)fprintf(stderr,"OPENTE3_ORIGINAL_GUIDE_ROW_AVAILABILITY_READY tables=%d\n",rows);
 }
 for(unsigned n=2;n<64;n++)if(table[n]==(uintptr_t)method) {
  unsigned long size=sysconf(_SC_PAGESIZE);
  uintptr_t page=(uintptr_t)(table+n)&~((uintptr_t)size-1);
  if(mprotect((void*)page,size,PROT_READ|PROT_WRITE))return;
  original_paint=method;table[n]=(uintptr_t)paint_availability;
  fprintf(stderr,"OPENTE3_ORIGINAL_GUIDE_AVAILABILITY_PRESENTATION_READY\n");return;
 }
}
