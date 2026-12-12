/* Pure packet checks everywhere; real owned-file IO on Linux, no mounts/DB. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <assert.h>
#include <stdio.h>
#include <string.h>
#ifdef _WIN32
#define OPENTE3_CENTRAL_LAYOUT_TEST
#endif
#define GUIDE_REQUEST_FILE "request"
#define GUIDE_SESSION_FILE "session"
#include "../native/guide_filter_request.h"
int main(void) {
 int genre=-1;
 assert(guide_request_parse("OPENTE3_GUIDE_CATEGORY_1 current 85 10\n","current",100,&genre) && genre==10);
 const char *bad[]={"OPENTE3_GUIDE_CATEGORY_1 foreign 99 10","OPENTE3_GUIDE_CATEGORY_1 current 84 10",
  "OPENTE3_GUIDE_CATEGORY_1 current 101 10","OPENTE3_GUIDE_CATEGORY_1 current 99 999",
  "OPENTE3_GUIDE_CATEGORY_1 current 99999999999999999999999999999 10",
  "OPENTE3_GUIDE_CATEGORY_1 current 99 99999999999999999999999999999",
  "OPENTE3_GUIDE_CATEGORY_1 current 99 10 extra","broken"};
 for(unsigned i=0;i<sizeof bad/sizeof *bad;i++)assert(!guide_request_parse(bad[i],"current",100,&genre));
 assert(guide_request_owned(1,0600,10,10));assert(!guide_request_owned(0,0600,10,10));
 assert(!guide_request_owned(1,0644,10,10));assert(!guide_request_owned(1,0600,11,10));
#ifndef _WIN32
 umask(077);FILE *file=fopen("session","w");assert(file);fputs("current\n",file);assert(!fclose(file));assert(!chmod("session",0600));
 assert(guide_request_write(10) && guide_request_pending());
 assert(guide_request_take(&genre) && genre==10 && !guide_request_pending());assert(!guide_request_take(&genre));
 int replace[]={253,254,15};
 for(unsigned i=0;i<3;i++){assert(guide_request_write(10));assert(guide_request_write(replace[i]));assert(guide_request_take(&genre) && genre==replace[i]);}
 assert(guide_request_write(10));assert(!guide_request_write(-1) && !guide_request_pending());
 file=fopen("request","w");assert(file);fprintf(file,"OPENTE3_GUIDE_CATEGORY_1 foreign %ld 10\n",(long)time(NULL));assert(!fclose(file));
 assert(!guide_request_take(&genre) && !guide_request_pending());
 assert(guide_request_write(10));assert(!chmod("request",0644));assert(!guide_request_take(&genre));
 file=fopen("target","w");assert(file);fputs("preserved",file);assert(!fclose(file));assert(!symlink("target","request"));
 assert(!guide_request_take(&genre));char text[32]={0};file=fopen("target","r");assert(file);assert(fread(text,1,sizeof text-1,file)==9);fclose(file);assert(!strcmp(text,"preserved"));
 /* Both reads reject links and nonregular files without following or
  * blocking on them; ownership is checked on the descriptor being read. */
 assert(!rename("session","saved-session"));assert(!symlink("saved-session","session"));
 assert(!guide_request_write(10));assert(!unlink("session"));
 assert(!mkdir("session",0700));assert(!guide_request_write(10));assert(!rmdir("session"));
 assert(!mkfifo("session",0600));assert(!guide_request_write(10));assert(!unlink("session"));
 assert(!rename("saved-session","session"));
 assert(!mkfifo("request",0600));assert(!guide_request_take(&genre) && !guide_request_pending());
 unlink("session");unlink("target");
#endif
 puts("Guide handoff packet age/session/genre/ownership and one-shot file protocol passed");return 0;
}
