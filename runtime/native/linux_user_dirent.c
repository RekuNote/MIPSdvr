/* Linux user-mode directory ABI bridge for the Premiere's 32-bit libc.
 * A 64-bit host can return directory cookies that old readdir cannot fit.
 * Keep full cookies privately, exposing stable 32-bit positions to firmware.
 * seekdir restores the corresponding real position through the real DIR API.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

struct Position { int64_t offset;long token;struct Position *next; };
struct Directory { DIR *stream;struct dirent value;struct dirent64 value64;
 struct Position *positions;long current,next_token;struct Directory *next; };
static struct Directory *directories;
static pthread_mutex_t directory_lock=PTHREAD_MUTEX_INITIALIZER;
static void *libc_library;
static void *libc_symbol(const char *name)
{
 void *library=__atomic_load_n(&libc_library,__ATOMIC_ACQUIRE);
 if(!library){
  void *opened=dlopen("/lib/libc.so.6",RTLD_LAZY);if(!opened)return NULL;
  void *expected=NULL;
  if(!__atomic_compare_exchange_n(&libc_library,&expected,opened,0,__ATOMIC_RELEASE,__ATOMIC_ACQUIRE)){
   dlclose(opened);library=expected;
  }else library=opened;
 }
 return dlsym(library,name);
}

static struct Directory *directory(DIR *stream)
{
 for(struct Directory *p=directories;p;p=p->next)if(p->stream==stream)return p;
 struct Directory *p=calloc(1,sizeof(*p));if(!p)return NULL;
 p->stream=stream;p->next_token=1;p->next=directories;directories=p;return p;
}
static long position(struct Directory *dir,int64_t offset)
{
 if(!offset)return 0;
 for(struct Position *p=dir->positions;p;p=p->next)if(p->offset==offset)return p->token;
 if(dir->next_token==0x7fffffff){errno=EOVERFLOW;return -1;}
 struct Position *p=malloc(sizeof(*p));if(!p)return -1;
 *p=(struct Position){offset,dir->next_token++,dir->positions};dir->positions=p;return p->token;
}
struct dirent64 *readdir64(DIR *stream)
{
 typedef struct dirent64 *(*Read)(DIR*);
 Read original=(Read)libc_symbol("readdir64");
 if(!original || original==readdir64){errno=ENOSYS;return NULL;}
 pthread_mutex_lock(&directory_lock);
 struct Directory *dir=directory(stream);
 struct dirent64 *entry=dir?original(stream):NULL;
 if(entry){
  long token=position(dir,entry->d_off);
  if(token<0)entry=NULL;
  else{
   /* libc entries have variable record lengths; copying sizeof(dirent64)
      can read past the last record in libc's buffer. */
   memset(&dir->value64,0,sizeof(dir->value64));
   dir->value64.d_ino=entry->d_ino;dir->value64.d_off=token;
   dir->value64.d_type=entry->d_type;dir->value64.d_reclen=entry->d_reclen;
   size_t length=strnlen(entry->d_name,sizeof(dir->value64.d_name)-1);
   memcpy(dir->value64.d_name,entry->d_name,length);
   dir->current=token;entry=&dir->value64;
  }
 }
 pthread_mutex_unlock(&directory_lock);return entry;
}
struct dirent *readdir(DIR *stream)
{
 struct dirent64 *entry=readdir64(stream);if(!entry)return NULL;
 pthread_mutex_lock(&directory_lock);struct Directory *dir=directory(stream);
 if(!dir){pthread_mutex_unlock(&directory_lock);errno=ENOMEM;return NULL;}
 /* Runtime resources live on the private ext4 image, with 32-bit inodes.
    Fail explicitly if a caller binds an incompatible filesystem later. */
 if(entry->d_ino>UINT32_MAX){pthread_mutex_unlock(&directory_lock);errno=EOVERFLOW;return NULL;}
 memset(&dir->value,0,sizeof(dir->value));dir->value.d_ino=entry->d_ino;
 dir->value.d_off=entry->d_off;dir->value.d_type=entry->d_type;
 size_t size=strnlen(entry->d_name,sizeof(dir->value.d_name)-1);
 memcpy(dir->value.d_name,entry->d_name,size);
 dir->value.d_reclen=(offsetof(struct dirent,d_name)+size+1+3)&~3;
 struct dirent *result=&dir->value;pthread_mutex_unlock(&directory_lock);return result;
}
int readdir_r(DIR *stream,struct dirent *value,struct dirent **result)
{
 errno=0;struct dirent *entry=readdir(stream);
 if(!entry){*result=NULL;return errno;}
 *value=*entry;*result=value;return 0;
}
long telldir(DIR *stream)
{
 pthread_mutex_lock(&directory_lock);struct Directory *dir=directory(stream);
 long result=dir?dir->current:-1;pthread_mutex_unlock(&directory_lock);return result;
}
void rewinddir(DIR *stream)
{
 void (*original)(DIR*)=libc_symbol("rewinddir");if(!original || original==rewinddir)return;
 pthread_mutex_lock(&directory_lock);original(stream);
 struct Directory *dir=directory(stream);if(dir)dir->current=0;
 pthread_mutex_unlock(&directory_lock);
}
void seekdir(DIR *stream,long token)
{
 void (*rewind_original)(DIR*)=libc_symbol("rewinddir");
 struct dirent64 *(*read_original)(DIR*)=libc_symbol("readdir64");
 if(!rewind_original || !read_original)return;
 pthread_mutex_lock(&directory_lock);struct Directory *dir=directory(stream);
 if(!dir){pthread_mutex_unlock(&directory_lock);return;}
 int64_t offset=0;int found=!token;
 for(struct Position *p=dir->positions;p;p=p->next)if(p->token==token){offset=p->offset;found=1;break;}
 if(found){
  rewind_original(stream);dir->current=0;
  if(token){struct dirent64 *entry;while((entry=read_original(stream)))if(entry->d_off==offset){dir->current=token;break;}}
 }
 pthread_mutex_unlock(&directory_lock);
}
int closedir(DIR *stream)
{
 int (*original)(DIR*)=libc_symbol("closedir");if(!original || original==closedir){errno=ENOSYS;return -1;}
 pthread_mutex_lock(&directory_lock);struct Directory **at=&directories;
 while(*at && (*at)->stream!=stream)at=&(*at)->next;
 if(*at){struct Directory *dir=*at;*at=dir->next;
  while(dir->positions){struct Position *p=dir->positions;dir->positions=p->next;free(p);}free(dir);}
 pthread_mutex_unlock(&directory_lock);return original(stream);
}
