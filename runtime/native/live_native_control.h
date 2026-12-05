/* Premiere 20.7.4d native Live TV control dispatch. This selects the original
 * WatchProxy path only after the associated output actually became LIVE_TV.
 * A retained WatchProxy alone does not prove that an IP player has stopped.
 */
#ifndef OPENTE3_LIVE_NATIVE_CONTROL_H
#define OPENTE3_LIVE_NATIVE_CONTROL_H
#include <stdint.h>
#include <string.h>

struct LiveNativeControlOps {
 unsigned long (*kind)(const void*);
 void (*get_output)(void**,void*,void*);
 void (*release)(void*);
 void (*perform)(void*,void*);
};

static int live_native_control(void *session,void *request,int experiment,
 int authorized,const struct LiveNativeControlOps *ops)
{
 if(!session || !request || !experiment || !authorized || !ops ||
    !ops->kind || !ops->get_output || !ops->release || !ops->perform)return 0;
 unsigned long type=ops->kind(request);
 /* HandleEvent 0x1fcb074 sends only these IDLs through PerformTrickplay. */
 if(!((type>=0x17001 && type<=0x17004) || type==0x29f49))return 0;
 void *proxy=NULL,*guts=NULL,*output=NULL;
 memcpy(&proxy,(uint8_t*)session+40,sizeof proxy);
 if(!proxy)return 0;
 uint32_t reason;
 memcpy(&reason,(uint8_t*)proxy+28,sizeof reason);
 /* HandlePlayLive opens reason2; the base proxy constructor stores +28. */
 if(reason!=2)return 0;
 memcpy(&guts,(uint8_t*)proxy+12,sizeof guts);
 if(!guts)return 0;
 /* GetOutputStateOfProxy 0x1f65e5c returns an owned ref. Its lookup verifies
    association with this exact proxy, rather than assuming the MAIN output. */
 ops->get_output(&output,guts,proxy);
 if(!output)return 0;
 uint32_t video_type;
 /* OutputState::SetOutputStatus 0x1fe8ca0 stores TvVideoPlayerType at +64. */
 memcpy(&video_type,(uint8_t*)output+64,sizeof video_type);
 ops->release(output);
 if(video_type!=1)return 0; /* Original enum LIVE_TV=1, IP_STREAM=7. */
 /* Exact original HandleEvent fallback target 0x20081f8. It reacquires the
    output under the firmware's own lock and applies native capabilities. */
 ops->perform(proxy,request);
 return 1;
}
#endif
