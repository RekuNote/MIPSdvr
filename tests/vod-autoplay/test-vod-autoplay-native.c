#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

/* All production /run file operations are redirected to this fixture's
 * freshly created private directory. No real runtime paths are accessed. */
static char fixture[128];static time_t fake_now=1000;static int vod=1,renames;
static void path_for(const char *path,char output[256]) {
 if(!strncmp(path,"/run/",5))snprintf(output,256,"%s/%s",fixture,path+5);
 else {assert(!strncmp(path,fixture,strlen(fixture)));snprintf(output,256,"%s",path);}
}
static FILE *test_fopen(const char *path,const char *mode){char target[256];path_for(path,target);return fopen(target,mode);}
static int test_access(const char *path,int mode){char target[256];path_for(path,target);return access(target,mode);}
static int test_unlink(const char *path){char target[256];path_for(path,target);return unlink(target);}
static int test_rename(const char *from,const char *to){char a[256],b[256];path_for(from,a);path_for(to,b);renames++;return rename(a,b);}
static int test_mkstemp(char *path){char target[256];path_for(path,target);assert(strlen(target)<128);strcpy(path,target);return mkstemp(path);}
static time_t test_time(time_t *out){if(out)*out=fake_now;return fake_now;}
static int jellyfin_vod_active(void){return vod;}
#define fopen test_fopen
#define access test_access
#define unlink test_unlink
#define rename test_rename
#define mkstemp test_mkstemp
#define time test_time
#include "vod_autoplay.h"
#undef fopen
#undef access
#undef unlink
#undef rename
#undef mkstemp
#undef time

static const char *first="11111111111111111111111111111111";
static const char *second="22222222222222222222222222222222";
static const char *identity="33333333333333333333333333333333";
static void write_file(const char *name,const char *body){char path[256];snprintf(path,256,"%s/%s",fixture,name);FILE *f=fopen(path,"w");assert(f);fputs(body,f);fclose(f);}
static int exists(const char *name){char path[256];snprintf(path,256,"%s/%s",fixture,name);return !access(path,F_OK);}
int main(void) {
 strcpy(fixture,"/tmp/mipsdvr-autoplay-XXXXXX");assert(mkdtemp(fixture));
 char body[128],a[33]={0},b[33]={0};
 snprintf(body,sizeof body,"%s %s\n",first,identity);write_file("opente3-autoplay-request",body);
 write_file("opente3-autoplay-enabled","");
 autoplay_packet((void*)1,0);autoplay_packet((void*)1,-5);assert(!exists("opente3-autoplay-eos"));
 autoplay_packet((void*)1,-541478725);assert(exists("opente3-autoplay-eos"));
 assert(autoplay_pair("/run/opente3-autoplay-eos",a,b) && !strcmp(a,first) && !strcmp(b,identity));
 int count=renames;autoplay_packet((void*)1,-541478725);assert(renames==count);
 test_unlink("/run/opente3-autoplay-eos");
 snprintf(body,sizeof body,"%s %s\n",second,identity);write_file("opente3-autoplay-request",body);
 autoplay_packet((void*)1,-541478725);autoplay_packet((void*)2,-541478725);assert(!exists("opente3-autoplay-eos"));
 autoplay_packet((void*)1,0);autoplay_packet((void*)1,-541478725);
 assert(autoplay_pair("/run/opente3-autoplay-eos",a,b) && !strcmp(a,second));
 autoplay_user_input();assert(autoplay_pair("/run/opente3-autoplay-key",a,b) && !strcmp(a,second));
 test_unlink("/run/opente3-autoplay-eos");test_unlink("/run/opente3-autoplay-enabled");fake_now++;
 autoplay_packet((void*)3,0);autoplay_packet((void*)3,-541478725);assert(!exists("opente3-autoplay-eos"));
 write_file("opente3-autoplay-enabled","");fake_now++;vod=0;
 autoplay_packet((void*)3,0);autoplay_packet((void*)3,-541478725);assert(!exists("opente3-autoplay-eos"));vod=1;
 snprintf(body,sizeof body,"%s %llu %s\n",identity,(unsigned long long)fake_now+11,second);write_file("opente3-autoplay-next",body);
 assert(!autoplay_next_vod(identity));
 snprintf(body,sizeof body,"%s %llu %s\n",identity,(unsigned long long)fake_now+5,second);write_file("opente3-autoplay-next",body);
 assert(!autoplay_next_vod(first));assert(autoplay_next_vod(identity));assert(!exists("opente3-autoplay-next"));
 snprintf(body,sizeof body,"%s %llu %s\n",identity,(unsigned long long)fake_now-1,second);write_file("opente3-autoplay-next",body);
 assert(!autoplay_next_vod(identity));
 const char *names[]={"opente3-autoplay-request","opente3-autoplay-enabled","opente3-autoplay-eos","opente3-autoplay-key","opente3-autoplay-next"};
 for(unsigned i=0;i<sizeof names/sizeof names[0];i++){char path[256];snprintf(path,256,"%s/%s",fixture,names[i]);unlink(path);}
 rmdir(fixture);puts("Autoplay native generation/EOF/error/disabled/DVR/duplicate/pending guards PASS");return 0;
}
