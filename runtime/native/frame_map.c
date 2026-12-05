/* Publish only the physical page map of the Nexus heap. Pixels stay in place. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

enum { heap_size=48*1024*1024, page_size=4096, page_count=heap_size/page_size };
int main(void) {
    int heap=-1;
    struct stat info;
    for(;;) {
        heap=open("/run/opente3-nexus-heap",O_RDWR);
        if(heap>=0 && !fstat(heap,&info) && info.st_size==heap_size) break;
        if(heap>=0) close(heap);
        sleep(1);
    }
    volatile unsigned char *memory=mmap(NULL,heap_size,PROT_READ|PROT_WRITE,MAP_SHARED,heap,0);
    if(memory==MAP_FAILED) return 2;
    int pagemap=open("/proc/self/pagemap",O_RDONLY);
    int disk=open("/dev/sdb",O_WRONLY);
    if(pagemap<0 || disk<0) return 3;
    unsigned char header[64]={ 'O','T','P','M' };
    uint32_t *fields=(uint32_t *)(header+4);
    fields[0]=htonl(1); fields[1]=htonl(page_size); fields[2]=htonl(page_count);
    unsigned char addresses[page_count*8];
    for(unsigned i=0;i<page_count;i++) {
        // Ramfs has no fallocate operation. Atomic OR zero faults in a shared
        // writable page without changing any bits or overwriting concurrent
        // draws. No swap/balloon exists to move the resulting ramfs pages.
        __atomic_fetch_or((uint32_t *)(memory+i*page_size),0,__ATOMIC_RELAXED);
        uint64_t entry;
        off_t at=((uintptr_t)memory/page_size+i)*8;
        if(pread(pagemap,&entry,8,at)!=8 || !(entry & (UINT64_C(1)<<63))) return 5;
        uint64_t physical=(entry & ((UINT64_C(1)<<55)-1))*page_size;
        for(unsigned j=0;j<8;j++) addresses[i*8+j]=(unsigned char)(physical>>(56-j*8));
    }
    if(pwrite(disk,addresses,sizeof(addresses),64)!=sizeof(addresses)) return 6;
    if(pwrite(disk,header,sizeof(header),0)!=sizeof(header)) return 4;
    fsync(disk);
    puts("OPENTE3_FRAME_MAP_READY");
    return 0;
}
