/* Text for the existing original preview component; no widgets or model edits. */
#ifndef OPENTE3_MYSHOWS_SUMMARY_H
#define OPENTE3_MYSHOWS_SUMMARY_H
#include <stdio.h>
#include <time.h>
#include <limits.h>
#include <string.h>
struct NmdCounts {unsigned recordings;int available,hd;};
static const char *nmd_summary_body(unsigned index,const char *total)
{
    /* Native body setters interpret an empty String as reuse-cached-text.
     * A nonempty ordinary space visibly clears body1 through that setter. */
    return index?total:" ";
}
static int nmd_summary_identity(const char *text,size_t length,unsigned *number)
{
    if(!text || length<=8 || length>18 || memcmp(text,"tivo:cl.",8))return 0;
    unsigned value=0;
    for(size_t i=8;i<length;i++){
        unsigned digit=(unsigned)(text[i]-'0');
        if(digit>9 || value>(UINT_MAX-digit)/10)return 0;
        value=value*10+digit;
    }
    if(!value)return 0;
    *number=value;return 1;
}
static int nmd_parse_counts(FILE *file,struct NmdCounts *counts,time_t now)
{
    long long expires=0;char extra;
    if(!file || fscanf(file,"%u %d %d %lld %c",&counts->recordings,&counts->available,&counts->hd,&expires,&extra)!=4)return 0;
    return counts->recordings<=100000 && counts->available>=-1 && counts->available<=2000 && counts->hd>=-1 &&
        counts->hd<=(int)counts->recordings+(counts->available>0?counts->available:0) && expires>(long long)now && expires<=(long long)now+300;
}
static int nmd_select_counts(FILE *file,struct NmdCounts *counts,time_t now,unsigned number,int folder)
{
    int saved_vod=folder && number>=0x20000000u && number<0x40000000u;
    if(nmd_parse_counts(file,counts,now) && (!saved_vod || !counts->recordings))return 1;
    if(!saved_vod)return 0;
    /* A missing/expired optional fact never turns a saved VOD folder into
     * recordings. This reserved identity belongs to the existing catalog. */
    counts->recordings=0;counts->available=-1;counts->hd=-1;return 1;
}
static void nmd_format_counts(char *out,size_t size,const struct NmdCounts *counts)
{
    if(counts->available<0){
        if(!counts->recordings)snprintf(out,size,"Availability pending");
        else snprintf(out,size,"%u recording%s (availability pending)",counts->recordings,counts->recordings==1?"":"s");
        return;
    }
    if(!counts->recordings){snprintf(out,size,"%d available",counts->available);return;}
    if(counts->available){
        if(counts->hd<0)snprintf(out,size,"%u episodes (%u recording%s, %d available)",
            counts->recordings+counts->available,counts->recordings,counts->recordings==1?"":"s",counts->available);
        else snprintf(out,size,"%u episodes (%u recording%s, %d available, %d HD)",
            counts->recordings+counts->available,counts->recordings,counts->recordings==1?"":"s",counts->available,counts->hd);
    }else if(counts->hd<0)snprintf(out,size,"%u episode%s",counts->recordings,counts->recordings==1?"":"s");
    else snprintf(out,size,"%u episode%s (%d HD)",counts->recordings,counts->recordings==1?"":"s",counts->hd);
}
#endif
