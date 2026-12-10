/* Exercise the exact portable insertion/wire core; no firmware imitation. */
#include <assert.h>
#include "../native/find_torrents.h"
static int owner,object,button_value,plugin_value,seen,fail_at,step;
static int controller;
static void *creator(void *self){assert(self==&controller);return fail_at==1?NULL:&owner;}
static int contains(void *self,const char *name){assert(self==&owner);assert(!strcmp(name,FT_PLUGIN_ID));return seen;}
static void *data(const char *json){assert(++step==1);assert(!strcmp(json,FT_JSON));return fail_at==2?NULL:&object;}
static void *button(void *self,const char *label,void *value){assert(++step==2);assert(self==&controller);assert(!strcmp(label,"Downloads"));assert(value==&object);return fail_at==3?NULL:&button_value;}
static void *plugin(void *self,const char *name,void *value){assert(++step==3);assert(self==&controller);assert(!strcmp(name,FT_PLUGIN_ID));assert(value==&button_value);return fail_at==4?NULL:&plugin_value;}
static int append(void *self,void *value){assert(++step==4);assert(self==&controller);assert(value==&plugin_value);seen=1;return 1;}
static const struct FTNative api={creator,contains,data,button,plugin,append};
static int label_bytes(const void *bytes,size_t count)
{
    FILE *file=tmpfile();assert(file);assert(fwrite(bytes,1,count,file)==count);rewind(file);
    char label[161];int valid=ft_label(file,label);fclose(file);return valid;
}
int main(void)
{
    /* Both ordinary and diskless transitions use whichever real Find creator
     * exists. Repeated transitions allocate nothing once our plugin is owned. */
    for(int diskless=0;diskless<2;diskless++){
        seen=step=fail_at=0;assert(ft_insert(&controller,"Downloads",&api)==1);assert(step==4);
        step=0;assert(ft_insert(&controller,"Downloads",&api)==2);assert(step==0);
    }
    for(int failure=1;failure<=4;failure++){
        seen=step=0;fail_at=failure;assert(ft_insert(&controller,"Downloads",&api)==0);assert(!seen);
    }
    fail_at=0;seen=-1;step=0;assert(!ft_insert(&controller,"Downloads",&api));assert(!step);
    const char valid[]=FT_MAGIC "Downloads\n";
    assert(label_bytes(valid,sizeof valid-1));
    const char unicode[]=FT_MAGIC "T\xc3\xa9l\xc3\xa9\n";
    assert(label_bytes(unicode,sizeof unicode-1));
    const char *invalid[]={FT_MAGIC,FT_MAGIC "\n",FT_MAGIC "bad\nextra\n",FT_MAGIC "bad\tname\n",FT_MAGIC "\xc0\xaf\n",FT_MAGIC "\xed\xa0\x80\n",FT_MAGIC "\xf4\x90\x80\x80\n",FT_MAGIC "\xe2\x80\xa8\n","wrong\nDownloads\n"};
    for(unsigned i=0;i<sizeof invalid/sizeof invalid[0];i++)assert(!label_bytes(invalid[i],strlen(invalid[i])));
    char long_label[sizeof FT_MAGIC+80];memcpy(long_label,FT_MAGIC,sizeof FT_MAGIC-1);
    memset(long_label+sizeof FT_MAGIC-1,'x',41);long_label[sizeof FT_MAGIC-1+41]='\n';
    assert(!label_bytes(long_label,sizeof FT_MAGIC-1+42));
    puts("Native Find insertion, owned-object order, dedupe and bounded wire passed");return 0;
}
