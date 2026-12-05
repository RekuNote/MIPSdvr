#ifndef OPENTE3_NEXUS_YUYV_H
#define OPENTE3_NEXUS_YUYV_H
#include <stdint.h>
static inline unsigned int nexus_clip8(int value) {
    return value<0 ? 0 : value>255 ? 255 : (unsigned int)value;
}
static inline uint32_t nexus_yuyv_pixel(const uint8_t *pair, unsigned int odd) {
    const int y=(int)pair[odd ? 2 : 0]-16, u=(int)pair[1]-128, v=(int)pair[3]-128;
    return UINT32_C(0xff000000) | nexus_clip8((298*y+409*v+128)>>8)<<16 |
        nexus_clip8((298*y-100*u-208*v+128)>>8)<<8 | nexus_clip8((298*y+516*u+128)>>8);
}
static inline void nexus_yuyv_write(uint8_t *pair,unsigned int odd,uint32_t color) {
    const int r=(color>>16)&255,g=(color>>8)&255,b=color&255;
    unsigned int u=nexus_clip8(((-38*r-74*g+112*b+128)>>8)+128);
    unsigned int v=nexus_clip8(((112*r-94*g-18*b+128)>>8)+128);
    pair[odd ? 2 : 0]=(uint8_t)nexus_clip8(((66*r+129*g+25*b+128)>>8)+16);
    if(odd) { u=(pair[1]+u+1)/2; v=(pair[3]+v+1)/2; }
    pair[1]=(uint8_t)u;pair[3]=(uint8_t)v;
}
static inline void nexus_argb_to_yuyv(uint8_t *destination,unsigned int destination_pitch,
                                    const uint8_t *source,unsigned int source_pitch,
                                    unsigned int width,unsigned int height) {
    /* Full, unscaled, disjoint surfaces. Constant odd/even arguments let the
       compiler eliminate per-pixel format/operation dispatch and branches. */
    for(unsigned int y=0;y<height;y++) {
        const uint32_t *src=(const uint32_t *)(source+y*source_pitch);
        uint8_t *dst=destination+y*destination_pitch;
        for(unsigned int x=0;x<width;x+=2) {
            nexus_yuyv_write(dst+x*2,0,src[x]);
            nexus_yuyv_write(dst+x*2,1,src[x+1]);
        }
    }
}
#endif
