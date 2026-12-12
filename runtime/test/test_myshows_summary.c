/* Pure formatter/parser fixture: no guest, mounts or devices. */
#include <assert.h>
#include <string.h>
#include "../native/myshows_summary.h"
static int parse(const char *text,struct NmdCounts *counts)
{
    FILE *file=tmpfile();assert(file);fputs(text,file);rewind(file);
    int result=nmd_parse_counts(file,counts,1000);fclose(file);return result;
}
static void expect(unsigned recordings,int available,int hd,const char *expected)
{
    char text[128];struct NmdCounts counts={recordings,available,hd};
    nmd_format_counts(text,sizeof text,&counts);assert(!strcmp(text,expected));
}
int main(void)
{
    expect(0,685,-1,"685 available");expect(0,0,-1,"0 available");
    expect(0,-1,-1,"Availability pending");expect(3,-1,-1,"3 recordings (availability pending)");
    expect(3,9,-1,"12 episodes (3 recordings, 9 available)");
    expect(3,9,4,"12 episodes (3 recordings, 9 available, 4 HD)");
    expect(1,9,-1,"10 episodes (1 recording, 9 available)");
    expect(3,0,2,"3 episodes (2 HD)");expect(1,0,-1,"1 episode");
    struct NmdCounts counts;
    assert(parse("3 9 4 1100\n",&counts));assert(counts.recordings==3 && counts.available==9 && counts.hd==4);
    assert(!parse("3 9 4 999\n",&counts));assert(!parse("3 9 4 1301\n",&counts));
    assert(!parse("3 9 13 1100\n",&counts));assert(!parse("3 2001 4 1100\n",&counts));
    assert(!parse("3 9 4 1100 secret\n",&counts));
    assert(parse("0 -1 -1 1100\n",&counts));assert(!parse("0 -2 -1 1100\n",&counts));
    unsigned number=0;
    assert(nmd_summary_identity("tivo:cl.536870913",17,&number));assert(number==0x20000001u);
    assert(!nmd_summary_identity("tivo:cl.4294967296",18,&number));
    assert(!nmd_summary_identity("tivo:rc.536870913",17,&number));
    assert(nmd_select_counts(NULL,&counts,1000,0x20000001u,1));
    assert(counts.recordings==0 && counts.available==-1);
    /* Model the original empty-means-reuse body setter across a cached
     * back-navigation and expired .counts file. Neither line may retain
     * the original recordings label. */
    const char *body1="685 recordings (685 NEW)",*body2="685 recordings";
    char total[128];nmd_format_counts(total,sizeof total,&counts);
    const char *first=nmd_summary_body(0,total),*second=nmd_summary_body(1,total);
    if(strlen(first))body1=first;
    if(strlen(second))body2=second;
    assert(!strcmp(body1," "));assert(!strcmp(body2,"Availability pending"));
    assert(!nmd_select_counts(NULL,&counts,1000,123,1));
    assert(!nmd_select_counts(NULL,&counts,1000,0x20000001u,0));
    FILE *expired=tmpfile();assert(expired);fputs("0 685 -1 999\n",expired);rewind(expired);
    assert(nmd_select_counts(expired,&counts,1000,0x20000001u,1));fclose(expired);
    assert(counts.recordings==0 && counts.available==-1);
    puts("native preview VOD/mixed/DVR summary and stale-fact checks passed");return 0;
}
