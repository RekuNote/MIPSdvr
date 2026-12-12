"""Synthetic TS scan padding against the production Playpump writable span."""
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
#include <stdint.h>
#include <stdio.h>
#include <string.h>
enum {invalid_parameter=2,unsupported=8,packet=188,limit=65536,guard=188};
struct Playpump {void *buffer;unsigned capacity;};
static unsigned char storage[guard+limit+guard];
static struct Playpump pump={storage+guard,0x178000};
static unsigned queued;
static int fail_queue,waits;
static struct Playpump *get_playpump(uintptr_t handle){return handle==0x700?&pump:NULL;}
static int decoder_queue(struct Playpump *p,unsigned *out,uint64_t *played)
{assert(p==&pump);*out=queued;*played=0;return fail_queue;}
static unsigned playpump_ready_threshold(unsigned capacity)
{unsigned n=capacity>65536?capacity-65536:capacity;return n>2*1024*1024?2*1024*1024:n;}
static void playpump_wait_for_space(struct Playpump *p){assert(p==&pump);++waits;}
'''


SUFFIX = r'''
/* Original HPK RegularWrite (libhpkhl.so 0x6a760) pads its last TS packet
 * before ReadComplete: memset(end-188+valid,0,188-valid). Simulate that
 * original arithmetic with a guarded buffer and immediate submission.
 * No firmware, process memory, devices, network or UI are used. */
static void scan_block(unsigned span,unsigned total,unsigned valid,int safe)
{
 unsigned char submitted[packet*700];
 assert(total<=sizeof submitted && total%packet==0 && valid<packet);
 memset(storage,0xa5,sizeof storage);memset(submitted,0xcc,sizeof submitted);
 unsigned used=0;
 while(used<total){
  unsigned part=total-used;if(part>span)part=span;
  unsigned char *buffer=pump.buffer;
  memset(buffer,0x47,part);
  if(used+part==total)memset(buffer+part-packet+valid,0,packet-valid);
  memcpy(submitted+used,buffer,part);used+=part;
 }
 unsigned damaged=0,bad_padding=0;
 for(unsigned i=0;i<guard;i++)damaged+=storage[i]!=0xa5;
 for(unsigned i=0;i<total;i++){
  unsigned char expected=i<total-packet+valid?0x47:0;
  bad_padding+=submitted[i]!=expected;
 }
 if(safe){assert(!damaged && !bad_padding);}
 else {assert(damaged && bad_padding);}
 for(unsigned i=guard+limit;i<sizeof storage;i++)assert(storage[i]==0xa5);
}
int main(void)
{
 /* Negative control: 349 packets leave 76 bytes after the old 65536 span.
  * Padding with 32 valid bytes then writes 80 bytes before the buffer and
  * cannot repair the preceding data that was already submitted. */
 scan_block(limit,packet*349,32,0);
 void *buffer=NULL;unsigned span=0;
 assert(!NEXUS_Playpump_GetBuffer(0x700,&buffer,&span));
 assert(buffer==pump.buffer && span && span<=limit && span%packet==0);
 scan_block(span,packet*349,32,1);
 scan_block(span,packet*698,0,1);
 scan_block(span,packet*700,187,1);
 const unsigned capacities[]={188,189,65423,65424,65535,65536,0x178000};
 for(unsigned i=0;i<sizeof capacities/sizeof *capacities;i++){
  pump.capacity=capacities[i];
  assert(!NEXUS_Playpump_GetBuffer(0x700,&buffer,&span));
  assert(buffer==pump.buffer && span && span<=pump.capacity && span<=limit && span%packet==0);
  scan_block(span,packet*349,32,1);
 }
 pump.capacity=187;buffer=(void*)1;span=1;
 assert(NEXUS_Playpump_GetBuffer(0x700,&buffer,&span)==invalid_parameter && !buffer && !span);
 pump.capacity=0x178000;queued=playpump_ready_threshold(pump.capacity);
 assert(!NEXUS_Playpump_GetBuffer(0x700,&buffer,&span) && !buffer && !span && waits==1);
 queued=0;fail_queue=1;
 assert(NEXUS_Playpump_GetBuffer(0x700,&buffer,&span)==unsupported);
 fail_queue=0;
 assert(NEXUS_Playpump_GetBuffer(0,&buffer,&span)==invalid_parameter);
 assert(NEXUS_Playpump_GetBuffer(0x700,NULL,&span)==invalid_parameter);
 assert(NEXUS_Playpump_GetBuffer(0x700,&buffer,NULL)==invalid_parameter);
 puts("TS packet spans preserve original scan padding, guards, submitted bytes and backpressure.");
 return 0;
}
'''


class PlaypumpPackets(unittest.TestCase):
    def test_original_scan_padding_stays_inside_advertised_buffer(self):
        production = (PROJECT / 'native/nexus_decode.h').read_text()
        get_buffer = function(production, 'int NEXUS_Playpump_GetBuffer(uintptr_t handle,void **buffer,unsigned *size)')
        compiler = os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').exists():
            compiler = 'C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler)
        env = dict(os.environ, PATH=str(Path(compiler).parent) + os.pathsep + os.environ.get('PATH', ''))
        with tempfile.TemporaryDirectory(prefix='playpump-packets-') as folder:
            source = Path(folder) / 'packets.c'
            target = Path(folder) / ('packets.exe' if os.name == 'nt' else 'packets')
            source.write_text(PREFIX + get_buffer + SUFFIX)
            subprocess.run([compiler, '-std=c11', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(target)],
                           env=env, check=True)
            subprocess.run([str(target)], env=env, check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
