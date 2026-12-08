/* Exercise the actual native subtitle adapter with in-memory /run files.
 * No firmware, HTTP, device state, decoder or settings are used. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int vod=1,tracks=1,stale_tracks,write_failure,rename_failure;
static int stock_set_calls,stock_toggle_calls,stock_selected_calls,dirty_calls;
static const char identity[]="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
static char state[160],pending[160];static FILE *writing;
static FILE *test_open(const char *path,const char *mode)
{
    FILE *file;
    if(!strcmp(mode,"w")){if(write_failure)return NULL;return writing=tmpfile();}
    file=tmpfile();assert(file);
    if(!strcmp(path,"/run/opente3-vod-active"))fprintf(file,"%s\n",identity);
    else if(!strcmp(path,"/run/opente3-vod-subtitle-tracks.tsv")){
        fprintf(file,"%s\n",stale_tracks?"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb":identity);
        if(tracks>0)fprintf(file,"3\tEnglish\n");
        if(tracks>1)fprintf(file,"7\tFrench\n");
    }else if(!strcmp(path,"/run/opente3-vod-subtitles"))fputs(state,file);
    else{fclose(file);return NULL;}
    rewind(file);return file;
}
static int test_close(FILE *file)
{
    if(file==writing){rewind(file);size_t count=fread(pending,1,sizeof pending-1,file);pending[count]=0;writing=NULL;}
    return fclose(file);
}
static int test_rename(const char *from,const char *to)
{(void)from;(void)to;if(rename_failure)return -1;snprintf(state,sizeof state,"%s",pending);return 0;}
static int test_unlink(const char *path){(void)path;pending[0]=0;return 0;}
static int jellyfin_vod_active(void){return vod;}
static void *firmware_symbol(const char *path,const char *name){(void)path;(void)name;return NULL;}
static void test_dirty(void *self,unsigned char enabled){assert(self&&enabled);dirty_calls++;}
static void *test_dlsym(void *handle,const char *name){(void)handle;return !strcmp(name,"_ZN12TvBaseWidget8SetDirtyEb")?(void*)test_dirty:NULL;}
static int redirect_got(uintptr_t from,uintptr_t to){(void)from;(void)to;return 0;}
static int redirect_section(uintptr_t from,uintptr_t to,const char *section){(void)from;(void)to;(void)section;return 0;}
static long test_sysconf(int key){(void)key;return 4096;}
static int test_mprotect(void *address,size_t size,int protection){(void)address;(void)size;(void)protection;return 0;}
#define RTLD_DEFAULT NULL
#define PROT_READ 1
#define PROT_WRITE 2
#define _SC_PAGESIZE 30
#define fopen test_open
#define fclose test_close
#define rename test_rename
#define unlink test_unlink
#define dlsym test_dlsym
#define sysconf test_sysconf
#define mprotect test_mprotect
#define __attribute__(value)
#include "../native/jellyfin_subtitles.h"
#undef __attribute__

static int stock_set(void *self,unsigned char enabled){(void)self;(void)enabled;stock_set_calls++;return 71;}
static int stock_toggle(void *self){(void)self;stock_toggle_calls++;return 73;}
static int stock_selected(void *self,void *item){(void)self;(void)item;stock_selected_calls++;return 79;}
static int stock_layout(void *self){(void)self;return 17;}
static void choice(int enabled,int index){snprintf(state,sizeof state,"%s %d %d\n",identity,enabled,index);}
static void expect_choice(int enabled,int index){int chosen=-1;assert(subtitle_selection(&chosen)==enabled);assert(chosen==index);}
int main(void)
{
    void *widget[16]={0};int model[5]={0};
    original_set_subtitle=stock_set;original_subtitle_toggle_option=stock_toggle;
    original_selected_subtitle=stock_selected;original_subtitle_layout=stock_layout;
    widget[4]=widget;
    choice(1,3);assert(subtitle_layout(widget)==0);
    assert(subtitle_toggle_option(widget)==1);expect_choice(0,3);
    assert(subtitle_toggle_option(widget)==1);expect_choice(1,3);
    assert(dirty_calls==2); /* One-track widget invalidates without a panel. */
    assert(!stock_toggle_calls&&!stock_set_calls);
    tracks=2;assert(subtitle_layout(widget)==1);
    assert(set_subtitle(widget,0)==0);expect_choice(0,3);
    model[4]=SUBTITLE_ID_BASE+7;assert(selected_subtitle(widget,model)==0);expect_choice(0,7);
    assert(set_subtitle(widget,1)==0);expect_choice(1,7);
    assert(!stock_set_calls&&!stock_selected_calls);
    /* The Track row starts on its own entry for the saved track. */
    int first[5]={0},second[5]={0},copy[5]={0};void *rows[]={first,second};
    first[4]=SUBTITLE_ID_BASE+3;second[4]=copy[4]=SUBTITLE_ID_BASE+7;
    assert(subtitle_list_entry(rows,2,copy)==second);
    copy[4]=SUBTITLE_ID_BASE+9;assert(subtitle_list_entry(rows,2,copy)==copy);
    assert(subtitle_list_entry(NULL,0,copy)==copy);
    rename_failure=1;set_subtitle(widget,0);expect_choice(1,7);rename_failure=0;
    write_failure=1;set_subtitle(widget,0);expect_choice(1,7);write_failure=0;
    model[4]=SUBTITLE_ID_BASE+8;assert(selected_subtitle(widget,model)==79);assert(stock_selected_calls==1);
    stale_tracks=1;assert(subtitle_toggle_option(widget)==73);assert(set_subtitle(widget,0)==71);stale_tracks=0;
    vod=0;assert(subtitle_layout(widget)==17);assert(subtitle_toggle_option(widget)==73);assert(set_subtitle(widget,0)==71);
    assert(stock_set_calls==2&&stock_toggle_calls==2);
    puts("PASS native subtitle menu: single/multiple tracks, original fallbacks, selected track, atomic failures");return 0;
}
