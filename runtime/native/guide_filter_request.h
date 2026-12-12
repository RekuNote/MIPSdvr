/* One-shot Central -> classic Guide transport; original widgets own state. */
#ifndef OPENTE3_GUIDE_FILTER_REQUEST_H
#define OPENTE3_GUIDE_FILTER_REQUEST_H
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <stdlib.h>
#include <errno.h>
#include <ctype.h>
#ifndef GUIDE_REQUEST_FILE
#define GUIDE_REQUEST_FILE "/run/opente3-guide-category-request"
#endif
#ifndef GUIDE_SESSION_FILE
#define GUIDE_SESSION_FILE "/run/opente3-guide-category-session"
#endif
static int guide_request_genre(int genre) {
 return genre==5 || genre==6 || genre==7 || genre==8 || genre==9 || genre==10 ||
        genre==15 || genre==18 || genre==253 || genre==254;
}
static int guide_request_parse(const char *wire,const char *session,time_t now,int *genre) {
 char marker[32],owner[64];int offset=0;char *end;
 if(!wire || !session || !*session || sscanf(wire,"%31s %63s %n",marker,owner,&offset)!=2 ||
    strcmp(marker,"OPENTE3_GUIDE_CATEGORY_1") || strcmp(owner,session))return 0;
 const char *start=wire+offset;errno=0;long stamp=strtol(start,&end,10);
 if(errno || end==start || !isspace((unsigned char)*end) || stamp<0)return 0;
 start=end;errno=0;long value=strtol(start,&end,10);
 if(errno || end==start || value<0 || value>254)return 0;
 while(isspace((unsigned char)*end))end++;
 if(*end || difftime(now,(time_t)stamp)<0 || difftime(now,(time_t)stamp)>15 || !guide_request_genre((int)value))return 0;
 *genre=(int)value;return 1;
}
static int guide_request_owned(int regular,unsigned mode,unsigned long owner,unsigned long session_owner) {
 return regular && !(mode&077u) && owner==session_owner;
}
#if defined(OPENTE3_CENTRAL_LAYOUT_TEST) || defined(OPENTE3_CHANNEL_CATEGORIES_TEST)
#ifndef OPENTE3_GUIDE_REQUEST_WRITE
#define OPENTE3_GUIDE_REQUEST_WRITE(genre) ((void)(genre),0)
#endif
#ifndef OPENTE3_GUIDE_REQUEST_PENDING
#define OPENTE3_GUIDE_REQUEST_PENDING() 0
#endif
#ifndef OPENTE3_GUIDE_REQUEST_TAKE
#define OPENTE3_GUIDE_REQUEST_TAKE(genre) ((void)(genre),0)
#endif
static int guide_request_write(int genre){return OPENTE3_GUIDE_REQUEST_WRITE(genre);}
static int guide_request_pending(void){return OPENTE3_GUIDE_REQUEST_PENDING();}
static int guide_request_take(int *genre){return OPENTE3_GUIDE_REQUEST_TAKE(genre);}
#else
#include <stdlib.h>
#include <unistd.h>
#include <sys/stat.h>
#include <fcntl.h>
static int guide_request_session(char session[64],unsigned long *owner) {
 /* The firmware libc has no lstat export. Inspect and read the same opened
  * regular file, rejecting symlinks before either operation. */
 int fd=open(GUIDE_SESSION_FILE,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);if(fd<0)return 0;
 struct stat info;
 if(fstat(fd,&info) || !S_ISREG(info.st_mode) || (info.st_mode&077) || info.st_size>64){close(fd);return 0;}
 FILE *file=fdopen(fd,"r");if(!file){close(fd);return 0;}
 char extra;int ok=fscanf(file,"%63s %c",session,&extra)==1;fclose(file);
 if(!ok || !*session)return 0;
 for(const char *p=session;*p;p++)if(!((*p>='0'&&*p<='9')||(*p>='a'&&*p<='z')||(*p>='A'&&*p<='Z')||*p=='-'||*p=='_'))return 0;
 *owner=(unsigned long)info.st_uid;return 1;
}
static int guide_request_write(int genre) {
 if(!guide_request_genre(genre)){unlink(GUIDE_REQUEST_FILE);return 0;}
 char session[64];unsigned long owner;if(!guide_request_session(session,&owner))return 0;
 char pending[]=GUIDE_REQUEST_FILE".XXXXXX";int fd=mkstemp(pending);if(fd<0)return 0;
 struct stat info;int ok=!fstat(fd,&info) && guide_request_owned(S_ISREG(info.st_mode),(unsigned)info.st_mode,(unsigned long)info.st_uid,owner);
 FILE *file=fdopen(fd,"w");if(!file){close(fd);unlink(pending);return 0;}
 if(ok)ok=fprintf(file,"OPENTE3_GUIDE_CATEGORY_1 %s %ld %d\n",session,(long)time(NULL),genre)>0;
 if(fclose(file))ok=0;
 if(ok)ok=!rename(pending,GUIDE_REQUEST_FILE);
 if(!ok)unlink(pending);
 return ok;
}
static int guide_request_pending(void) {return !access(GUIDE_REQUEST_FILE,F_OK);}
static int guide_request_take(int *genre) {
 char session[64];unsigned long owner;if(!guide_request_session(session,&owner))return 0;
 char claimed[160];snprintf(claimed,sizeof claimed,"%s.%ld.consume",GUIDE_REQUEST_FILE,(long)getpid());
 if(rename(GUIDE_REQUEST_FILE,claimed))return 0;
 int fd=open(claimed,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
 struct stat info;int ok=fd>=0 && !fstat(fd,&info) && guide_request_owned(S_ISREG(info.st_mode),(unsigned)info.st_mode,(unsigned long)info.st_uid,owner) && info.st_size>0 && info.st_size<160;
 char wire[160]={0};FILE *file=ok?fdopen(fd,"r"):NULL;
 if(!file && fd>=0)close(fd);
 if(file){ok=fread(wire,1,sizeof wire-1,file)>0;fclose(file);}else ok=0;
 unlink(claimed);return ok && guide_request_parse(wire,session,time(NULL),genre);
}
#endif
#endif
