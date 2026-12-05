/* Complete the original block-device vector contract through POSIX files. */
#ifndef OPENTE3_DISK_WRITEV_COMPLETION_H
#define OPENTE3_DISK_WRITEV_COMPLETION_H
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/uio.h>
#if defined(__mips__) && !defined(__mips64)
_Static_assert(sizeof(ssize_t)==4 && sizeof(struct iovec)==8 && offsetof(struct iovec,iov_len)==4,"MIPS o32 writev ABI");
#endif
struct DiskWritevOutcome {size_t requested;ssize_t first;int first_errno;unsigned calls,shorts,interrupts;};
static ssize_t disk_writev_complete(int fd,const struct iovec *iov,int count,
 ssize_t (*write_once)(int,const struct iovec*,int),struct DiskWritevOutcome *volatile outcome)
{
 struct DiskWritevOutcome local={0};
 struct DiskWritevOutcome *const out=outcome?outcome:&local;
 if(outcome)memset(outcome,0,sizeof *outcome);
 if(count<=0 || count>1024 || !iov)return write_once(fd,iov,count);
 for(int i=0;i<count;i++) {
  if(iov[i].iov_len>(size_t)SSIZE_MAX-out->requested)return write_once(fd,iov,count);
  out->requested+=iov[i].iov_len;
 }
 ssize_t result=write_once(fd,iov,count);const int first_errno=errno;
 out->first=result;out->first_errno=result<0?first_errno:0;out->calls=1;
 if(!out->requested || result==0 || (result>=0 && (size_t)result>=out->requested) ||
    (result<0 && first_errno!=EINTR))return result;
 struct iovec stack[64],*copy=count<=64?stack:malloc((size_t)count*sizeof *copy);
 if(!copy){errno=first_errno;return result;}
 memcpy(copy,iov,(size_t)count*sizeof *copy);
 size_t done=0;int at=0,final_errno=first_errno;unsigned interrupted=0;
 pthread_cleanup_push(free,copy==stack?NULL:copy);
 for(;;) {
  if(result<0){out->interrupts++;if(++interrupted>=64){result=done?(ssize_t)done:-1;break;}}
  else {
   interrupted=0;
   out->shorts++;done+=(size_t)result;size_t consumed=(size_t)result;
   while(at<count && consumed>=copy[at].iov_len){consumed-=copy[at].iov_len;at++;}
   if(at<count && consumed){copy[at].iov_base=(char*)copy[at].iov_base+consumed;copy[at].iov_len-=consumed;}
  }
  result=write_once(fd,copy+at,count-at);final_errno=errno;out->calls++;
  if(result<0 && final_errno==EINTR)continue;
  if(result<=0){if(done)result=(ssize_t)done;break;}
  if((size_t)result>=out->requested-done){result+=(ssize_t)done;final_errno=first_errno;break;}
 }
 pthread_cleanup_pop(1);
 errno=final_errno;return result;
}
#endif
