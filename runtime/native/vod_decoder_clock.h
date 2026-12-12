/* Original FFmpeg provider clock. LibraryStream carries absolute media PTS
 * with the same 1.4s MPEG-TS mux lead used by vod_resume.DecoderWitness.
 * Normalizing to the first observed picture loses a resumed seek's offset.
 * Keep the original emulator's full duration and seek coordinate system;
 * change only its first measured decoder anchor for this owned transport. */
#ifndef OPENTE3_VOD_DECODER_CLOCK_H
#define OPENTE3_VOD_DECODER_CLOCK_H
#include <stdint.h>
#include <string.h>
#include <limits.h>

enum { vod_mux_lead_pts90k=126000 };
static long long vod_decoder_clock(void *emulator,int active,
                                  long long (*original)(void *))
{
 int64_t before=-1,offset=0,duration=0;
 uint32_t output=0,mode=0;
 if(emulator && active){
  memcpy(&output,emulator,4);
  memcpy(&duration,(char*)emulator+8,8);
  memcpy(&before,(char*)emulator+16,8);
  memcpy(&offset,(char*)emulator+32,8);
  memcpy(&mode,(char*)emulator+52,4);
 }
 long long position=original(emulator);
 if(!emulator || !active || !output || duration<=0 || duration>604800000 ||
    (mode!=2 && mode!=3) || before!=-1 || offset || position<0)return position;
 int64_t anchor;
 memcpy(&anchor,(char*)emulator+16,8);
 if(anchor<vod_mux_lead_pts90k || anchor-vod_mux_lead_pts90k>(duration+1000)*90 ||
    position>LLONG_MAX-(anchor-vod_mux_lead_pts90k))return position;
 /* GetDecoderPts has now accepted a real HPK timestamp. Its next calls and
  * original GetPts/SetMode/SeekInternal all use this same absolute clock. */
 int64_t lead=vod_mux_lead_pts90k;
 memcpy((char*)emulator+16,&lead,8);
 return position+anchor-lead;
}
#endif
