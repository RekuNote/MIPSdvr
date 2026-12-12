/* Match the original libtvbus SendBigRecord's 256-byte body fragments. */
#ifndef OPENTE3_TVBUS_FRAGMENT_H
#define OPENTE3_TVBUS_FRAGMENT_H
#include <stdint.h>
#include <stddef.h>
#include <string.h>

static uint32_t tvbus_frame_word(const uint8_t *p)
{ return (uint32_t)p[0]<<24|(uint32_t)p[1]<<16|(uint32_t)p[2]<<8|p[3]; }
static void tvbus_frame_put(uint8_t *p,uint32_t v)
{ p[0]=v>>24;p[1]=v>>16;p[2]=v>>8;p[3]=v; }

typedef int (*TvBusFrameEmit)(void*,const uint8_t*,size_t);
static int tvbus_emit_records(const void *data,size_t length,TvBusFrameEmit emit,void *context)
{
    const uint8_t *bytes=data;
    if(!bytes || !emit || !length || length>1024*1024)return 0;
    /* Validate the complete sequence before emitting any of a renewal pair. */
    for(size_t at=0;at<length;){
        if(length-at<24)return 0;
        uint32_t size=tvbus_frame_word(bytes+at+12);
        if(size>65536 || size>length-at-24)return 0;
        at+=24+size;
    }
    for(size_t at=0;at<length;){
        const uint8_t *record=bytes+at;uint32_t size=tvbus_frame_word(record+12);
        if(size<=256){if(!emit(context,record,24+size))return 0;}
        else {
            uint8_t packet[24+256];memcpy(packet,record,24);
            uint32_t flags=tvbus_frame_word(record+16);
            for(uint32_t offset=0;offset<size;){
                uint32_t part=size-offset;if(part>256)part=256;
                tvbus_frame_put(packet+12,part);
                tvbus_frame_put(packet+16,flags|((offset+part<size)?0x200:0));
                memcpy(packet+24,record+24+offset,part);
                if(!emit(context,packet,24+part))return 0;
                offset+=part;
            }
        }
        at+=24+size;
    }
    return 1;
}
#endif
