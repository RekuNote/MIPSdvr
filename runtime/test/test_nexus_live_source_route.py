"""Production RF-ready route diagnostics without devices, sockets or threads."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[1]


def function(source, signature):
    start = source.index(signature + '\n{')
    end = source.index('{', start) + 1
    depth = 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


PREFIX = r'''
#include <assert.h>
#include <errno.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef struct {int held;} pthread_mutex_t;
typedef unsigned pthread_t;
typedef int pthread_once_t;
#define PTHREAD_MUTEX_INITIALIZER {0}
#define PTHREAD_ONCE_INIT 0
struct Playpump {uint32_t token;};
static struct Playpump pump={48642};
static unsigned lock_count,info_calls,token_calls,trace_count;
static unsigned info_band=2,info_pid=257;
static uint64_t info_generation=0x100000002ULL;
static int info_ok=1,once_calls,trace_fail;
static char trace[512];
static int pthread_mutex_init(pthread_mutex_t *lock,void *unused)
{(void)unused;lock->held=0;return 0;}
static int pthread_mutex_lock(pthread_mutex_t *lock)
{assert(!lock->held);lock->held=1;++lock_count;return 0;}
static int pthread_mutex_unlock(pthread_mutex_t *lock)
{assert(lock->held && lock_count);lock->held=0;--lock_count;return 0;}
static int pthread_once(pthread_once_t *once,void (*initialize)(void))
{++once_calls;if(!*once){initialize();*once=1;}return 0;}
static int opente3_tuner_pid_info(uintptr_t channel,unsigned *band,unsigned *pid,uint64_t *generation)
{
 assert(channel==0x1cafe);++info_calls;assert(lock_count==2);
 *band=info_band;*pid=info_pid;*generation=info_generation;return info_ok;
}
static uint32_t decoder_token(struct Playpump *value)
{assert(value==&pump && lock_count==2);++token_calls;return value->token;}
/* A trace error may change errno, but must not change the API result. */
static int trace_fprintf(FILE *stream,const char *format,...)
{
 assert(stream==stderr && !lock_count);++trace_count;
 va_list args;va_start(args,format);int size=vsnprintf(trace,sizeof trace,format,args);va_end(args);
 errno=EIO;return trace_fail?-1:size;
}
#define fprintf trace_fprintf
'''


SUFFIX = r'''
#undef fprintf
static void unchanged_rejection(struct Opente3Live *live,unsigned owner,unsigned pid)
{
 struct Opente3LiveOwner before=live->owners[owner];unsigned before_traces=trace_count;
 unsigned before_tokens=token_calls;errno=ERANGE;
 assert(opente3_live_decoder_started(owner,pid,7)==2 && errno==ERANGE);
 assert(!memcmp(&before,&live->owners[owner],sizeof before));
 assert(trace_count==before_traces && token_calls==before_tokens && !lock_count);
}
int main(void)
{
 errno=ERANGE;assert(opente3_live_decoder_started(3,257,7)==2 && errno==ERANGE);
 assert(!once_calls && !info_calls && !trace_count && !token_calls);
 assert(opente3_live_decoder_started(0,257,7)==2);
 assert(once_calls==1 && !info_calls && !trace_count && !lock_count);
 struct Opente3Live *live=&opente3_live[0];
 live->active=1;live->band=2;live->tuner=1;live->pump=&pump;
 live->owners[0]=(struct Opente3LiveOwner){.channel=0x1cafe,
  .generation=info_generation,.pid=257,.used=1};
 opente3_live_owner[0]=live;
 live->stop=1;unchanged_rejection(live,0,257);live->stop=0;
 live->finished=1;unchanged_rejection(live,0,257);live->finished=0;
 live->owners[0].used=0;unchanged_rejection(live,0,257);live->owners[0].used=1;
 unchanged_rejection(live,0,258);
 info_ok=0;unchanged_rejection(live,0,257);info_ok=1;
 info_band=3;unchanged_rejection(live,0,257);info_band=2;
 info_pid=258;unchanged_rejection(live,0,257);info_pid=257;
 ++info_generation;unchanged_rejection(live,0,257);--info_generation;
 errno=ERANGE;trace_fail=1;
 assert(!opente3_live_decoder_started(0,257,7) && errno==ERANGE);
 assert(live->owners[0].ready && live->owners[0].codec==7);
 assert(trace_count==1 && token_calls==1 && !lock_count);
 assert(!strcmp(trace,"OPENTE3_LIVE_SOURCE_ROUTE decoder_handle=48642 owner=0 band=2 tuner=1 pid=257 generation=4294967298\n"));
 /* Identical callbacks are bounded; a codec transition is reported once. */
 for(unsigned i=0;i<1000;++i)assert(!opente3_live_decoder_started(0,257,7));
 assert(trace_count==1 && token_calls==1);
 assert(!opente3_live_decoder_started(0,257,9));
 assert(trace_count==2 && token_calls==2 && live->owners[0].codec==9);
 assert(!opente3_live_decoder_started(0,257,9) && trace_count==2);
 /* Ready owners still reject stale generation without changing state. */
 ++info_generation;unchanged_rejection(live,0,257);--info_generation;
 /* Independent audio owners use the same source token and their own PID. */
 for(unsigned owner=1;owner<opente3_live_owners;++owner){
  info_pid=257+owner;live->owners[owner]=(struct Opente3LiveOwner){
   .channel=0x1cafe,.generation=info_generation,.pid=info_pid,.used=1};
  opente3_live_owner[owner]=live;errno=EDOM;
  assert(!opente3_live_decoder_started(owner,info_pid,7) && errno==EDOM);
  char expected[512];snprintf(expected,sizeof expected,
   "OPENTE3_LIVE_SOURCE_ROUTE decoder_handle=48642 owner=%u band=2 tuner=1 pid=%u generation=4294967298\n",owner,info_pid);
  assert(!strcmp(trace,expected) && !lock_count);
 }
 assert(trace_count==4 && token_calls==4);
 puts("RF source diagnostics validate actual ready contracts, numeric routes, bounded logging, unlocked I/O and errno preservation.");
 return 0;
}
'''


class LiveSourceRoute(unittest.TestCase):
    def test_production_ready_transition_and_rejections(self):
        production = (PROJECT / 'native/nexus_live.h').read_text()
        declarations = production[production.index('enum { opente3_live_owners'):production.index('static void opente3_live_pause(')]
        started = function(production, 'static int opente3_live_decoder_started(unsigned owner, unsigned pid, unsigned codec)')
        compiler = os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').exists():
            compiler = 'C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler)
        env = dict(os.environ, PATH=str(Path(compiler).parent) + os.pathsep + os.environ.get('PATH', ''))
        with tempfile.TemporaryDirectory(prefix='live-source-route-') as folder:
            source = Path(folder) / 'route.c'
            target = Path(folder) / ('route.exe' if os.name == 'nt' else 'route')
            source.write_text(PREFIX + declarations + started + SUFFIX)
            subprocess.run([compiler, '-std=c11', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(target)],
                           env=env, check=True)
            subprocess.run([str(target)], env=env, check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
