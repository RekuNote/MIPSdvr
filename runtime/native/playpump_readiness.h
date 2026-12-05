/* Generation-safe readiness delivery through the original HPK callback queue. */
#ifndef OPENTE3_PLAYPUMP_READINESS_H
#define OPENTE3_PLAYPUMP_READINESS_H
#include <stdint.h>
#include <pthread.h>
struct PlaypumpReadiness {uint32_t generation;unsigned active,armed,notified,queued;};
struct PlaypumpReadyProxy {
 struct PlaypumpReadiness *state;uint32_t generation;
 void *lock,*context;int parameter,kind;
 int (*try_lock)(void *,uint64_t);
 void (*call_locked)(void *,int,int);
 void (*unlock)(void *,const char *,int);
};
static unsigned playpump_ready_threshold(unsigned capacity)
{unsigned n=capacity>65536?capacity-65536:capacity;return n>2*1024*1024?2*1024*1024:n;}
static void playpump_ready_begin(struct PlaypumpReadiness *r,uint32_t generation,unsigned active)
{*r=(struct PlaypumpReadiness){.generation=generation,.active=active};}
static void playpump_ready_cancel(struct PlaypumpReadiness *r)
{*r=(struct PlaypumpReadiness){0};}
static void playpump_ready_arm(struct PlaypumpReadiness *r)
{if(r->active && !r->notified)r->armed=1;}
static void playpump_ready_consumed(struct PlaypumpReadiness *r)
{r->notified=0;}
static int playpump_ready_take(struct PlaypumpReadiness *r,uint32_t generation,unsigned queued,unsigned capacity)
{
 if(!r->active || r->generation!=generation || !r->armed || r->queued || queued>=playpump_ready_threshold(capacity))return 0;
 r->armed=0;r->notified=1;r->queued=1;return 1;
}
/* Stop holds HPK's global lock before taking guard. Never wait for that lock
   while holding guard: a zero-timeout TryLock breaks the inverse ordering.
   The generation test protects even the cached lock pointer from destruction.
   After acquiring HPK's lock, its original Close cannot free context until
   the original locked callback and Unlock finish. */
static int playpump_ready_deliver(const struct PlaypumpReadyProxy *p,pthread_mutex_t *guard)
{
 pthread_mutex_lock(guard);
 struct PlaypumpReadiness *r=p->state;
 if(!r->active || r->generation!=p->generation){pthread_mutex_unlock(guard);return 0;}
 if(!p->try_lock(p->lock,0)) {
  r->queued=0;r->notified=0;r->armed=1;pthread_mutex_unlock(guard);return -1;
 }
 pthread_mutex_unlock(guard);
 p->call_locked(p->context,p->parameter,p->kind);
 p->unlock(p->lock,"../../../drivers/nexus/TvHpkOutputNexusApi.C",10770);
 pthread_mutex_lock(guard);
 if(r->generation==p->generation)r->queued=0;
 pthread_mutex_unlock(guard);return 1;
}
#endif
