"""Compile production pump controls against an occupied-DATA-channel fixture."""
from pathlib import Path
import argparse
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HARNESS = r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef int pthread_mutex_t;
struct Playpump {int decoder_fd;unsigned decoder_generation,running;uint64_t submitted;pthread_mutex_t transport_lock;};
static struct Playpump pump={7,23,1,123,1};
static pthread_mutex_t decoder_control_lock=2,playpump_callback_lock=3;
static int decoder_control_fd=10,invalid_parameter=2,unsupported=8;
static int forbid_data_lock,data_locks,controls,packets,last_operation,closes,cancels,registered,ready;
static unsigned last_command,last_generation,ack;
#define MSG_WAITALL 256
static uint32_t htonl(uint32_t value)
{unsigned char b[4]={(unsigned char)(value>>24),(unsigned char)(value>>16),(unsigned char)(value>>8),(unsigned char)value};uint32_t result;memcpy(&result,b,4);return result;}
static uint32_t from_be(uint32_t value){return htonl(value);}
static int pthread_mutex_lock(pthread_mutex_t *lock)
{if(lock==&pump.transport_lock){assert(!forbid_data_lock);data_locks++;}return 0;}
static int pthread_mutex_unlock(pthread_mutex_t *lock){(void)lock;return 0;}
static int decoder_connect(void){return 10;}
static int decoder_open(struct Playpump *value){assert(value==&pump);value->decoder_fd=7;return 0;}
static uint32_t decoder_token(struct Playpump *value){assert(value==&pump);return 0x123401;}
static int decoder_packet(int fd,uint32_t operation,uint32_t token,const void *data,unsigned size)
{
    assert(token==0x123401);packets++;last_operation=(int)operation;
    if(operation==13){
        assert(fd==10 && data && size==8);const uint32_t *words=data;
        controls++;last_command=from_be(words[0]);last_generation=from_be(words[1]);
    }else assert(fd==7 && operation==16 && data && size==4);
    return 0;
}
static int recv(int fd,void *data,size_t size,int flags)
{assert((fd==7 || fd==10) && size==4 && flags==MSG_WAITALL);uint32_t value=htonl(ack);memcpy(data,&value,4);return 4;}
static int close(int fd){assert(fd==10);closes++;return 0;}
static struct Playpump *get_playpump(uintptr_t handle){return handle==1?&pump:NULL;}
/* Existing native helper clears running while holding the callback mutex. */
static void playpump_cancel_ready(struct Playpump *value){assert(value==&pump);value->running=0;cancels++;}
static void playpump_register_ready(struct Playpump *value){assert(value==&pump && value->running);registered++;}
static void playpump_data_ready(struct Playpump *value){assert(value==&pump);ready++;}
PRODUCTION
int main(void)
{
    /* DATA's mutex is already held by a blocked producer. Authenticated Stop
       and Start must complete without even trying to acquire that mutex. */
    forbid_data_lock=1;
    NEXUS_Playpump_Stop(1);
    assert(!pump.running && cancels==1 && controls==1 && last_command==9);
    assert(last_generation==23 && data_locks==0 && decoder_control_fd==10);
    assert(NEXUS_Playpump_Start(1)==0);
    assert(pump.running && !pump.submitted && controls==2 && last_command==8);
    assert(last_generation==23 && data_locks==0 && registered==1 && ready==1);
    unsigned char bytes[4]={0};
    static const unsigned operations[]={4,5,7,8,9,10,11,12,14};
    for(unsigned i=0;i<sizeof operations/sizeof operations[0];i++){
        assert(!decoder_send(&pump,operations[i],NULL,0,0));
        assert(last_operation==13 && last_command==operations[i] && last_generation==23);
    }
    NEXUS_Playpump_Stop(1);ack=2;
    assert(NEXUS_Playpump_Start(1)==unsupported);
    assert(!pump.running && registered==1 && closes==1 && decoder_control_fd==-1);
    ack=0;assert(!NEXUS_Playpump_Start(1));
    assert(pump.running && registered==2 && last_generation==23);
    /* Compressed DATA still uses its own connection and existing ACK path. */
    forbid_data_lock=0;int previous=controls;
    assert(!decoder_send(&pump,16,bytes,sizeof bytes,1));
    assert(data_locks==1 && controls==previous && last_operation==16);
    previous=packets;NEXUS_Playpump_Stop(99);
    assert(packets==previous && cancels==2);
    puts("Paused DATA cannot block authenticated pump Stop/Start; failure and normal DATA paths passed.");
    return 0;
}
'''


def source():
    decode = (ROOT / 'native/nexus_decode.h').read_text()
    media = (ROOT / 'native/nexus_media.c').read_text()
    body = decode[decode.index('static int decoder_control('):decode.index('static void decoder_close(')]
    body += decode[decode.index('int NEXUS_Playpump_Start('):decode.index('int NEXUS_Playpump_GetBuffer(')]
    body += media[media.index('void NEXUS_Playpump_Stop('):media.index('void NEXUS_Playpump_Close(')]
    return HARNESS.replace('PRODUCTION', body)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--emit', type=Path, help='Write the exact host fixture for another compiler.')
    args = parser.parse_args()
    if args.emit:
        args.emit.write_text(source())
        return
    with tempfile.TemporaryDirectory(prefix='native-pump-control-') as folder:
        fixture = Path(folder) / 'pump.c'
        fixture.write_text(source())
        output = Path(folder) / 'pump'
        subprocess.run(['cc', '-std=c11', '-O1', '-g', '-Wall', '-Wextra',
                        '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                        str(fixture), '-o', str(output)], check=True)
        subprocess.run([str(output)], check=True,
                       env={**os.environ, 'ASAN_OPTIONS': 'detect_leaks=1'})


if __name__ == '__main__':
    main()
