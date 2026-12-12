/* Original Premiere Nexus o32 ABI: compressed media hardware transport.
 * GetBuffer(pump, void **, size_t *), ReadComplete(pump, skip, bytes).
 * Verified with IDA's original libnexus wrappers and HPK callers.
 */
#ifndef OPENTE3_NEXUS_DECODE_H
#define OPENTE3_NEXUS_DECODE_H
#include <netinet/tcp.h>

#include "nexus_status.h"
static uint32_t decoder_status_words[16];
static struct Opente3StatusLease decoder_status_lease;
static pthread_mutex_t decoder_status_lock=PTHREAD_MUTEX_INITIALIZER;
static int decoder_status_fd=-1,decoder_control_fd=-1;
static pthread_mutex_t decoder_control_lock=PTHREAD_MUTEX_INITIALIZER;
static double decoder_status_at;
static struct Playpump *video_pump;
static uint32_t video_start_settings[11]; /* Kernel default: 44 bytes. */
static uint8_t video_trick_state[24]={[6]=3,[7]=0xe8,[18]=1}; /* Kernel defaults: rate1000, byte18=1. */
static uint32_t media_audio_running[2];
static struct Playpump *audio_pumps[2];
static uint32_t audio_trick_state[2][3]; /* Kernel 0x6ae00: 12 bytes. */
/* Preserve the original IP adapter clock behavior with native tuners off. */
static uint32_t legacy_stc_value[2],legacy_stc_decoded_at[2];
static uint8_t legacy_stc_frozen[2],legacy_stc_valid[2];
static pthread_t decoder_monitor;
static volatile int decoder_monitor_stop;
static int decoder_monitor_active;
/* Serialize ownership across the complete acquire/configure/ready sequence.
   Worker threads never retire a pump; every Start/Stop that can retire it
   holds this lock, so a returned pump cannot be closed by a concurrent API. */
static pthread_mutex_t decoder_lifecycle_lock=PTHREAD_MUTEX_INITIALIZER;
#ifndef OPENTE3_DECODER_PORT
#define OPENTE3_DECODER_PORT 11409
#define OPENTE3_DECODER_STATUS_PORT 11410
#endif
/* A late reply closes the Playpump connection, and the picture then stays
   frozen until the next keyframe. A busy two-core host needs well over 100 ms
   to answer; a stopped decoder still refuses the connection at once. */
#ifndef OPENTE3_DECODER_WAIT_MS
#define OPENTE3_DECODER_WAIT_MS 1000
#endif

static int decoder_connect(void)
{
 int fd=socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
 if(fd<0)return -1;
 struct sockaddr_in host={.sin_family=AF_INET,.sin_port=htons(OPENTE3_DECODER_PORT),.sin_addr.s_addr=htonl(0x0a000202)};
 if(connect(fd,(struct sockaddr*)&host,sizeof host) && errno!=EINPROGRESS){close(fd);return -1;}
 struct pollfd ready={.fd=fd,.events=POLLOUT};
 int error=0;socklen_t size=sizeof error;
 if(poll(&ready,1,OPENTE3_DECODER_WAIT_MS)<=0 || getsockopt(fd,SOL_SOCKET,SO_ERROR,&error,&size) || error){close(fd);return -1;}
 fcntl(fd,F_SETFL,fcntl(fd,F_GETFL)&~O_NONBLOCK);
 /* Header and compressed bytes are separate writes. Do not let Nagle's
    delayed-ACK interaction batch picture input across the user-mode network. */
 int no_delay=1;setsockopt(fd,IPPROTO_TCP,TCP_NODELAY,&no_delay,sizeof no_delay);
 struct timeval timeout={.tv_sec=OPENTE3_DECODER_WAIT_MS/1000,.tv_usec=OPENTE3_DECODER_WAIT_MS%1000*1000};
 setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof timeout);
 setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof timeout);
 return fd;
}
static int decoder_write(int fd,const void *data,size_t size)
{
 const uint8_t *p=data;
 while(size){ssize_t n=send(fd,p,size,MSG_NOSIGNAL);if(n<0 && errno==EINTR)continue;if(n<=0)return -1;p+=n;size-=n;}
 return 0;
}
static uint32_t decoder_token(struct Playpump *pump)
{return ((uint32_t)getpid()<<8)|(uint32_t)(pump-playpumps+1);}
static void decoder_status_bind(struct Playpump *pump)
{
 pthread_mutex_lock(&decoder_status_lock);
 opente3_status_bind(&decoder_status_lease,pump?decoder_token(pump):0,pump?pump->decoder_generation:0);
 memset(decoder_status_words,0,sizeof decoder_status_words);decoder_status_at=0;
 pthread_mutex_unlock(&decoder_status_lock);
}
static int decoder_packet(int fd,uint32_t op,uint32_t token,const void *data,unsigned size)
{
 uint32_t header[]={htonl(0x4f544e44),htonl(op),htonl(token),htonl(size)};
 return decoder_write(fd,header,sizeof header) || (size && decoder_write(fd,data,size));
}
/* OPEN acknowledgement registers this generation before another connection
   may control it. DATA retains its own lock/socket and bounded backpressure. */
static int decoder_open(struct Playpump *pump)
{
 if(pump->decoder_fd>=0)return 0;
 pump->decoder_fd=decoder_connect();
 uint32_t registration[]={htonl(pump->capacity),htonl(pump->decoder_generation)},status=1;
 if(pump->decoder_fd<0 || decoder_packet(pump->decoder_fd,1,decoder_token(pump),registration,sizeof registration)
    || recv(pump->decoder_fd,&status,4,MSG_WAITALL)!=4 || status){
  if(pump->decoder_fd>=0)close(pump->decoder_fd);
  pump->decoder_fd=-1;return -1;
 }
 return 0;
}
static int decoder_control(struct Playpump *pump,unsigned op,const void *data,unsigned size)
{
 /* Controls must not wait for a DATA write or a full compressed input FIFO.
    The generation prevents a delayed old CLOSE/RATE affecting a reused slot. */
 if(size>32)return -1;
 if(pump->decoder_fd<0){
  pthread_mutex_lock(&pump->transport_lock);
  int opened=decoder_open(pump);
  pthread_mutex_unlock(&pump->transport_lock);
  if(opened)return -1;
 }
 uint32_t packet[10]={htonl(op),htonl(pump->decoder_generation)},status=1;
 if(size)memcpy(packet+2,data,size);
 pthread_mutex_lock(&decoder_control_lock);
 if(decoder_control_fd<0)decoder_control_fd=decoder_connect();
 int result=decoder_control_fd<0 || decoder_packet(decoder_control_fd,13,decoder_token(pump),packet,8+size)
     || recv(decoder_control_fd,&status,4,MSG_WAITALL)!=4 || status;
 if(result && decoder_control_fd>=0){close(decoder_control_fd);decoder_control_fd=-1;}
 pthread_mutex_unlock(&decoder_control_lock);
 return result;
}
static int decoder_send(struct Playpump *pump,unsigned op,const void *data,unsigned size,int reply)
{
 /* A seek/flush stops the pump while paused DATA can be blocked on a full
    host FIFO. Pump Stop/Start must use the authenticated control connection
    too; sending either behind DATA prevents the reset that releases it. */
 if(op==4 || op==5 || op==7 || op==8 || op==9 || op==10 || op==11 || op==12 || op==14){
  int restart_status=video_pump==pump && (op==7 || op==8 || op==9);
  if(restart_status)decoder_status_bind(NULL);
  int result=decoder_control(pump,op,data,size);
  if(restart_status && !result && op==8)decoder_status_bind(pump);
  if(result)fprintf(stderr,"OPENTE3_DECODER_TRANSPORT_FAILED token=%u op=%u result=%d\n",decoder_token(pump),op,result);
  return result;
 }
 pthread_mutex_lock(&pump->transport_lock);
 int result=decoder_open(pump);
 if(!result)result=decoder_packet(pump->decoder_fd,op,decoder_token(pump),data,size);
 if(!result && reply){uint32_t status;result=recv(pump->decoder_fd,&status,4,MSG_WAITALL)!=4 || status;}
 if(result)fprintf(stderr,"OPENTE3_DECODER_TRANSPORT_FAILED token=%u op=%u errno=%d\n",decoder_token(pump),op,errno);
 if(result && pump->decoder_fd>=0){close(pump->decoder_fd);pump->decoder_fd=-1;}
 pthread_mutex_unlock(&pump->transport_lock);
 return result;
}
static void decoder_close(struct Playpump *pump)
{
 if(pump->decoder_fd>=0)decoder_send(pump,7,NULL,0,0);
 /* CLOSE releases the host FIFO; wait for any concurrent bounded DATA
    write before the caller destroys this pump's transport mutex/buffer. */
 pthread_mutex_lock(&pump->transport_lock);
 if(pump->decoder_fd>=0){close(pump->decoder_fd);pump->decoder_fd=-1;}
 pthread_mutex_unlock(&pump->transport_lock);
 if(video_pump==pump){decoder_status_bind(NULL);video_pump=NULL;}
 for(unsigned i=0;i<2;i++)if(audio_pumps[i]==pump)audio_pumps[i]=NULL;
}
static void decoder_window(const void *settings,unsigned size)
{
 pthread_mutex_lock(&decoder_control_lock);
 if(decoder_control_fd<0)decoder_control_fd=decoder_connect();
 if(decoder_control_fd>=0 && decoder_packet(decoder_control_fd,6,(uint32_t)getpid()<<8,settings,size)){
  close(decoder_control_fd);decoder_control_fd=-1;
 }
 pthread_mutex_unlock(&decoder_control_lock);
}
static void decoder_window_inputs(unsigned mask)
{
 uint32_t data=htonl(mask);
 pthread_mutex_lock(&decoder_control_lock);
 if(decoder_control_fd<0)decoder_control_fd=decoder_connect();
 if(decoder_control_fd>=0 && decoder_packet(decoder_control_fd,18,(uint32_t)getpid()<<8,&data,sizeof data)){
  close(decoder_control_fd);decoder_control_fd=-1;
 }
 pthread_mutex_unlock(&decoder_control_lock);
}
static void decoder_channel_change_mode(unsigned mode)
{
 uint32_t data=htonl(mode);
 pthread_mutex_lock(&decoder_control_lock);
 if(decoder_control_fd<0)decoder_control_fd=decoder_connect();
 if(decoder_control_fd>=0 && decoder_packet(decoder_control_fd,19,(uint32_t)getpid()<<8,&data,sizeof data)){
  close(decoder_control_fd);decoder_control_fd=-1;
 }
 pthread_mutex_unlock(&decoder_control_lock);
}
static int decoder_queue(struct Playpump *pump,unsigned *queued,uint64_t *played)
{
 *queued=0;*played=0;
 if(pump->decoder_fd<0)return 0;
 uint32_t generation=htonl(pump->decoder_generation),status[4];
 pthread_mutex_lock(&decoder_control_lock);
 if(decoder_control_fd<0)decoder_control_fd=decoder_connect();
 int result=decoder_control_fd<0 || decoder_packet(decoder_control_fd,17,decoder_token(pump),&generation,4)
     || recv(decoder_control_fd,status,sizeof status,MSG_WAITALL)!=sizeof status || status[0];
 if(result && decoder_control_fd>=0){close(decoder_control_fd);decoder_control_fd=-1;}
 if(!result){*queued=ntohl(status[1]);*played=((uint64_t)ntohl(status[2])<<32)|ntohl(status[3]);}
 pthread_mutex_unlock(&decoder_control_lock);
 return result;
}
static void decoder_poll_status(uint32_t output[16])
{
 pthread_mutex_lock(&decoder_status_lock);
 if(decoder_status_fd<0){
  decoder_status_fd=socket(AF_INET,SOCK_DGRAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
  if(decoder_status_fd<0)goto done;
  struct sockaddr_in host={.sin_family=AF_INET,.sin_port=htons(OPENTE3_DECODER_STATUS_PORT),.sin_addr.s_addr=htonl(0x0a000202)};
  if(connect(decoder_status_fd,(struct sockaddr*)&host,sizeof host)){close(decoder_status_fd);decoder_status_fd=-1;goto done;}
 }
 uint32_t reply[21];ssize_t got;
 while((got=recv(decoder_status_fd,reply,sizeof reply,MSG_DONTWAIT))>0){
  if(got!=20*4)continue;
  for(unsigned i=0;i<20;i++)reply[i]=ntohl(reply[i]);
  opente3_status_accept(&decoder_status_lease,reply,20,decoder_status_words);
 }
 double now=pcm_now();
 if(decoder_status_lease.token && now-decoder_status_at>=.02){
  const uint32_t query[]={htonl(0x4f545651),htonl(2),htonl(decoder_status_lease.token),
    htonl(decoder_status_lease.generation),htonl(decoder_status_lease.fence)};
  send(decoder_status_fd,query,sizeof query,MSG_DONTWAIT);decoder_status_at=now;
 }
done:
 memcpy(output,decoder_status_words,sizeof decoder_status_words);
 pthread_mutex_unlock(&decoder_status_lock);
}
static struct Playpump *decoder_pid(uintptr_t channel,unsigned *pid)
{
 if(channel<pid_channel_base || channel>=pid_channel_base+playpump_count*pid_channels_per_pump)return NULL;
 unsigned at=channel-pid_channel_base,index=at/pid_channels_per_pump,slot=at%pid_channels_per_pump;
 struct Playpump *pump=get_playpump(playpump_base+index);
 if(!pump || !(pump->pid_used&(1u<<slot)))return NULL;
 if(pid)*pid=pump->pids[slot];
 return pump;
}
static void decoder_monitor_end(void);
static void opente3_live_before_close(struct Playpump *pump)
{
 if(video_pump==pump)decoder_monitor_end();
}
#include "nexus_live.h"
static void *decoder_monitor_run(void *unused)
{
 (void)unused;int notified=0,picture_notified=0;uint32_t previous[6]={0};
 while(!decoder_monitor_stop){
  uint32_t decoded_status[16];decoder_poll_status(decoded_status);
  uint32_t current[]={decoded_status[13],decoded_status[3],decoded_status[4],
                      decoded_status[5],decoded_status[6],decoded_status[15]};
  if(video_pump && decoded_status[13]==decoder_token(video_pump) && (decoded_status[2]&8)
     && (!notified || memcmp(previous,current,sizeof current))){
   /* HPK init 0x79ab4: callback +0x20 is the queued stream-info
      change notifier (0x72bd0 -> 0x66858). Nexus callback thunk 0xa3cf4
      takes its context as a single argument and queues the HPK handler. */
   uint32_t *callback=(uint32_t*)(video_settings+0x20);
   if(callback[0] && callback[1])((void(*)(void*))(uintptr_t)callback[0])((void*)(uintptr_t)callback[1]);
   notified=1;memcpy(previous,current,sizeof current);
  }
  if(video_pump && decoded_status[13]==decoder_token(video_pump) && (decoded_status[2]&8) && !picture_notified){
   /* StartVideoDecoderLocked 0x63138 registers +0x50 -> 0x62104,
      queued param 1. Its native event 229 completes first-picture/preroll.
      +0x14 instead points to 0x77698 and must not be used for stream info. */
   uint32_t *callback=(uint32_t*)(video_settings+0x50);
   if(callback[0] && callback[1])((void(*)(void*))(uintptr_t)callback[0])((void*)(uintptr_t)callback[1]);
   picture_notified=1;
  }
  usleep(20000);
 }
 return NULL;
}
static void decoder_monitor_end(void)
{
 if(decoder_monitor_active){decoder_monitor_stop=1;pthread_join(decoder_monitor,NULL);decoder_monitor_active=0;}
}
static int decoder_trick(struct Playpump *pump)
{
 uint32_t state[6];
 for(unsigned i=0;i<6;i++){uint32_t value;memcpy(&value,video_trick_state+i*4,4);state[i]=htonl(value);}
 return decoder_send(pump,14,state,sizeof state,0);
}
int NEXUS_Playpump_Start(uintptr_t handle)
{
 struct Playpump *pump=get_playpump(handle);if(!pump)return invalid_parameter;
 if(decoder_send(pump,8,NULL,0,0))return unsupported;
 pthread_mutex_lock(&playpump_callback_lock);
 pump->running=1;pump->submitted=0;playpump_register_ready(pump);
 pthread_mutex_unlock(&playpump_callback_lock);
 playpump_data_ready(pump);return 0;
}
int NEXUS_Playpump_GetBuffer(uintptr_t handle,void **buffer,unsigned *size)
{
 struct Playpump *pump=get_playpump(handle);if(!pump || !buffer || !size)return invalid_parameter;
 *buffer=NULL;*size=0;
 /* HPK completes and pads whole transport packets within each writable span.
    Keep its final packet together rather than splitting it at a 64 KiB edge. */
 unsigned available=pump->capacity>65536?65536:pump->capacity;
 available-=available%188u;
 if(!available)return invalid_parameter;
 unsigned queued;uint64_t played;
 if(decoder_queue(pump,&queued,&played))return unsupported;
 unsigned threshold=playpump_ready_threshold(pump->capacity);
 if(queued>=threshold){
   *buffer=NULL;*size=0;playpump_wait_for_space(pump);return 0;}
 *buffer=pump->buffer;*size=available;
 return 0;
}
int NEXUS_Playpump_ReadComplete(uintptr_t handle,unsigned skip,unsigned size)
{
 struct Playpump *pump=get_playpump(handle);
 if(!pump || skip>pump->capacity || size>pump->capacity-skip)return invalid_parameter;
 unsigned sent=0;
 while(sent<size){unsigned part=size-sent;if(part>65536)part=65536;
  if(decoder_send(pump,16,(uint8_t*)pump->buffer+skip+sent,part,1))return unsupported;
  sent+=part;
 }
 pump->submitted+=size;
 pthread_mutex_lock(&playpump_callback_lock);
 playpump_ready_consumed(&playpump_readiness[pump-playpumps]);
 pthread_mutex_unlock(&playpump_callback_lock);
 playpump_data_ready(pump);return 0;
}
void NEXUS_VideoDecoder_GetDefaultStartSettings(void *settings)
{
 /* Original bcm kernel 0x4b64c: memset(44), word +4 = 2. */
 memset(settings,0,44);((uint32_t*)settings)[1]=2;
}
static int decoder_video_start(uintptr_t decoder,const uint32_t *settings)
{
 if(decoder!=video_decoder_handle || !settings)return invalid_parameter;
 decoder_monitor_end();
 unsigned pid=0;struct Playpump *pump=decoder_pid(settings[0],&pid);
 int live=!pump;
 if(live)pump=opente3_live_decoder_acquire(settings[0],&pid,0);
 else opente3_live_decoder_release(0);
 if(!pump)return invalid_parameter;
 decoder_status_bind(pump);
 uint32_t start[]={htonl(pid),htonl(settings[1])};
 if(decoder_send(pump,3,start,sizeof start,1)) {
  decoder_status_bind(NULL);
  if(live){decoder_send(pump,4,NULL,0,0);opente3_live_decoder_release(0);}
  return unsupported;
 }
 /* A UDP query can race the separate TCP Start acknowledgement. Advance
    the fence again after acceptance so no pre-Start reply can survive it. */
 decoder_status_bind(pump);
 memcpy(video_start_settings,settings,sizeof video_start_settings);video_pump=pump;
 /* HPK can set trick state before Start, while no pump owns the decoder. */
 if(decoder_trick(pump) || (live && opente3_live_decoder_started(0,pid,settings[1]))) {
  decoder_status_bind(NULL);
  decoder_send(pump,4,NULL,0,0);video_pump=NULL;
  if(live)opente3_live_decoder_release(0);
  return unsupported;
 }
 decoder_monitor_stop=0;
 if(!pthread_create(&decoder_monitor,NULL,decoder_monitor_run,NULL))decoder_monitor_active=1;
 fprintf(stderr,"OPENTE3_VIDEO_DECODER_STARTED pid=%u codec=%u\n",pid,settings[1]);
 return 0;
}
int NEXUS_VideoDecoder_Start(uintptr_t decoder,const uint32_t *settings)
{
 pthread_mutex_lock(&decoder_lifecycle_lock);
 int result=decoder_video_start(decoder,settings);
 pthread_mutex_unlock(&decoder_lifecycle_lock);
 return result;
}
static void decoder_video_stop(uintptr_t decoder)
{
 if(decoder==video_decoder_handle){
  decoder_monitor_end();
  decoder_status_bind(NULL);
  if(video_pump){decoder_send(video_pump,4,NULL,0,0);video_pump=NULL;}
  opente3_live_decoder_release(0);
 }
}
void NEXUS_VideoDecoder_Stop(uintptr_t decoder)
{
 pthread_mutex_lock(&decoder_lifecycle_lock);
 decoder_video_stop(decoder);
 pthread_mutex_unlock(&decoder_lifecycle_lock);
}
int NEXUS_VideoDecoder_GetStatus(uintptr_t decoder,void *output)
{
 if(decoder!=video_decoder_handle || !output)return invalid_parameter;
 /* Original kernel 0x4b794 clears 148 bytes. PTS is a 45kHz counter at
    +56, PTS type +64 (3 = invalid); HPK 0x5f43c doubles it to 90kHz. */
 uint32_t decoded_status[16];decoder_poll_status(decoded_status);memset(output,0,148);uint8_t *s=output;uint32_t *words=output;
 /* This handle identifies the single physical decoder shared by the native
    output lease. Its picture status belongs to the input actually decoding,
    even if another lease holder just configured an empty Playpump. */
 unsigned flags=video_pump?decoded_status[2]:0;
 s[0]=!!(flags&1);words[1]=flags&2?decoded_status[9]:0;
 words[14]=(uint32_t)((((uint64_t)decoded_status[7]<<32)|decoded_status[8])/2);
 words[16]=flags&2?0:3;s[53]=!!(flags&2);
 return 0;
}
int NEXUS_VideoDecoder_GetStreamInformation(uintptr_t decoder,void *output)
{
 if(decoder!=video_decoder_handle || !output)return invalid_parameter;
 uint32_t decoded_status[16];decoder_poll_status(decoded_status);memset(output,0,68);
 if(!(decoded_status[2]&2))return unsupported;
 uint32_t *s=output;s[0]=decoded_status[3];s[1]=decoded_status[4];
 /* HPK 0x66858: dimensions +0/+4, aspect +24, frame rate +32.
    Enumeration verified with HPK 0x52b50/0x52dac. */
 double fps=decoded_status[6]?(double)decoded_status[5]/decoded_status[6]:0;
 const double rates[]={0,23.976,24,25,29.97,30,50,59.94,60};
 s[6]=decoded_status[15]?decoded_status[15]:1;
 for(unsigned i=1;i<9;i++)if(fps>rates[i]-.02 && fps<rates[i]+.02){s[8]=i;break;}
 ((uint8_t*)output)[49]=1;
 return 0;
}
void NEXUS_AudioDecoder_GetDefaultStartSettings(void *settings)
{
 /* Original kernel 0x626c4: 20 bytes, codec 7, byte 17 enabled. */
 memset(settings,0,20);((uint32_t*)settings)[1]=7;((uint8_t*)settings)[17]=1;
}
static int decoder_audio_start(uintptr_t decoder,const uint32_t *settings)
{
 if(decoder<audio_decoder_handle || decoder>=audio_decoder_handle+2 || !settings)return invalid_parameter;
 unsigned owner=1+(unsigned)(decoder-audio_decoder_handle);
 unsigned pid=0;struct Playpump *pump=decoder_pid(settings[0],&pid);
 int live=!pump;
 if(live)pump=opente3_live_decoder_acquire(settings[0],&pid,owner);
 else opente3_live_decoder_release(owner);
 if(!pump)return invalid_parameter;
 uint32_t data=htonl(pid);
 if(decoder_send(pump,10,&data,4,0) ||
    (live && opente3_live_decoder_started(owner,pid,settings[1]))) {
  if(live)opente3_live_decoder_release(owner);
  return unsupported;
 }
 media_audio_running[decoder-audio_decoder_handle]=1;
 audio_pumps[decoder-audio_decoder_handle]=pump;
 fprintf(stderr,"OPENTE3_AUDIO_DECODER_STARTED pid=%u codec=%u\n",pid,settings[1]);
 return 0;
}
int NEXUS_AudioDecoder_Start(uintptr_t decoder,const uint32_t *settings)
{
 pthread_mutex_lock(&decoder_lifecycle_lock);
 int result=decoder_audio_start(decoder,settings);
 pthread_mutex_unlock(&decoder_lifecycle_lock);
 return result;
}
static void decoder_audio_stop(uintptr_t decoder)
{
 if(decoder<audio_decoder_handle || decoder>=audio_decoder_handle+2)return;
 unsigned at=decoder-audio_decoder_handle;
 media_audio_running[at]=0;
 if(audio_pumps[at]){uint32_t disabled=htonl(0xffffffffu);decoder_send(audio_pumps[at],10,&disabled,4,0);}
 audio_pumps[at]=NULL;
 opente3_live_decoder_release(1+at);
}
void NEXUS_AudioDecoder_Stop(uintptr_t decoder)
{
 pthread_mutex_lock(&decoder_lifecycle_lock);
 decoder_audio_stop(decoder);
 pthread_mutex_unlock(&decoder_lifecycle_lock);
}
static int decoder_audio_advance(uintptr_t decoder,uint32_t pts45k)
{
 if(decoder<audio_decoder_handle || decoder>=audio_decoder_handle+2)return invalid_parameter;
 struct Playpump *pump=audio_pumps[decoder-audio_decoder_handle];
 /* No active transport means there is no queued audio to discard. */
 if(!pump)return 0;
 uint32_t target=htonl(pts45k);
 return decoder_send(pump,11,&target,4,0)?unsupported:0;
}
int NEXUS_AudioDecoder_Advance(uintptr_t decoder,uint32_t pts45k)
{
 pthread_mutex_lock(&decoder_lifecycle_lock);
 int result=decoder_audio_advance(decoder,pts45k);
 pthread_mutex_unlock(&decoder_lifecycle_lock);
 return result;
}
static int decoder_video_frame_advance(uintptr_t decoder)
{
 if(decoder!=video_decoder_handle || !video_pump)return invalid_parameter;
 return decoder_send(video_pump,12,NULL,0,0)?unsupported:0;
}
int NEXUS_VideoDecoder_FrameAdvance(uintptr_t decoder)
{
 pthread_mutex_lock(&decoder_lifecycle_lock);
 int result=decoder_video_frame_advance(decoder);
 pthread_mutex_unlock(&decoder_lifecycle_lock);
 return result;
}
int NEXUS_AudioDecoder_GetTrickState(uintptr_t decoder,void *output)
{
 if(decoder<audio_decoder_handle || decoder>=audio_decoder_handle+2 || !output)return invalid_parameter;
 memcpy(output,audio_trick_state[decoder-audio_decoder_handle],12);return 0;
}
int NEXUS_AudioDecoder_SetTrickState(uintptr_t decoder,const void *input)
{
 if(decoder<audio_decoder_handle || decoder>=audio_decoder_handle+2 || !input)return invalid_parameter;
 memcpy(audio_trick_state[decoder-audio_decoder_handle],input,12);return 0;
}
#include "nexus_clock.h"
static struct Opente3ClockObservation opente3_clock_observe(void)
{
 uint32_t decoded_status[16];decoder_poll_status(decoded_status);
 struct Opente3ClockObservation observation={
  .monotonic_seconds=pcm_now(),
  .pts45=(uint32_t)((((uint64_t)decoded_status[7]<<32)|decoded_status[8])/2),
  .generation=video_pump?video_pump->decoder_generation:0,
  .decoded_valid=video_pump && (decoded_status[2]&8) &&
                 decoded_status[13]==decoder_token(video_pump)
 };
 return observation;
}
static int decoder_stc_freeze(uintptr_t channel,int frozen)
{
 if(channel<stc_handle || channel>=stc_handle+2)return invalid_parameter;
 unsigned at=(unsigned)(channel-stc_handle);
 if(opente3_nexus_clock_native()) {
  int result=opente3_stc_clock_freeze(at,frozen,opente3_clock_observe());
  if(result)return result;
 } else {
  uint32_t decoded_status[16];decoder_poll_status(decoded_status);
  uint32_t pts=(uint32_t)((((uint64_t)decoded_status[7]<<32)|decoded_status[8])/2);
  if(frozen && !legacy_stc_frozen[at] && legacy_stc_valid[at])
   legacy_stc_value[at]+=pts-legacy_stc_decoded_at[at];
  legacy_stc_decoded_at[at]=pts;legacy_stc_frozen[at]=!!frozen;
 }
 /* A frozen preroll clock permits the first decoded picture, then waits. */
 if(video_pump){uint32_t speed=htonl(frozen?0:1000);decoder_send(video_pump,5,&speed,4,0);}
 return 0;
}
int NEXUS_StcChannel_Freeze(uintptr_t channel,int frozen)
{
 pthread_mutex_lock(&decoder_lifecycle_lock);
 int result=decoder_stc_freeze(channel,frozen);
 pthread_mutex_unlock(&decoder_lifecycle_lock);
 return result;
}
int NEXUS_StcChannel_SetStc(uintptr_t channel,uint32_t value)
{
 if(channel<stc_handle || channel>=stc_handle+2)return invalid_parameter;
 if(!opente3_nexus_clock_native()) {
  unsigned at=(unsigned)(channel-stc_handle);uint32_t decoded_status[16];decoder_poll_status(decoded_status);
  legacy_stc_value[at]=value;legacy_stc_valid[at]=1;
  legacy_stc_decoded_at[at]=(uint32_t)((((uint64_t)decoded_status[7]<<32)|decoded_status[8])/2);
  return 0;
 }
 return opente3_stc_clock_set((unsigned)(channel-stc_handle),value,opente3_clock_observe());
}
void NEXUS_StcChannel_GetStc(uintptr_t channel,uint32_t *value)
{
 if(channel<stc_handle || channel>=stc_handle+2 || !value)return;
 if(!opente3_nexus_clock_native()) {
  unsigned at=(unsigned)(channel-stc_handle);uint32_t decoded_status[16];decoder_poll_status(decoded_status);
  uint32_t pts=(uint32_t)((((uint64_t)decoded_status[7]<<32)|decoded_status[8])/2);
  *value=legacy_stc_valid[at]?legacy_stc_value[at]+(legacy_stc_frozen[at]?0:pts-legacy_stc_decoded_at[at]):pts;
  return;
 }
 (void)opente3_stc_clock_get((unsigned)(channel-stc_handle),opente3_clock_observe(),value);
}
int NEXUS_StcChannel_GetStatus(uintptr_t channel,uint32_t *status)
{
 /* Kernel 0x24550 clears and fills one word: current clock source. */
 if(channel<stc_handle || channel>=stc_handle+2 || !status)return invalid_parameter;
 *status=stc_settings[channel-stc_handle][4];return 0;
}
void NEXUS_StcChannel_GetSettings(uintptr_t channel,void *settings)
{if(channel>=stc_handle && channel<stc_handle+2 && settings)memcpy(settings,stc_settings[channel-stc_handle],0x34);}
int NEXUS_StcChannel_SetSettings(uintptr_t channel,const void *settings)
{
 if(channel<stc_handle || channel>=stc_handle+2 || !settings)return invalid_parameter;
 memcpy(stc_settings[channel-stc_handle],settings,0x34);return 0;
}
int NEXUS_AudioDecoder_GetStatus(uintptr_t decoder,void *output)
{
 if(decoder<audio_decoder_handle || decoder>=audio_decoder_handle+2 || !output)return invalid_parameter;
 /* Kernel 0x6385c: 96 bytes, audio PTS +68, type +72. */
 uint32_t decoded_status[16];decoder_poll_status(decoded_status);memset(output,0,96);uint32_t *s=output;
 ((uint8_t*)output)[0]=!!media_audio_running[decoder-audio_decoder_handle];
 s[17]=(uint32_t)((((uint64_t)decoded_status[11]<<32)|decoded_status[12])/2);
 s[18]=decoded_status[11]||decoded_status[12]?0:3;
 return 0;
}
int NEXUS_VideoDecoder_GetTrickState(uintptr_t decoder,void *settings)
{if(decoder!=video_decoder_handle || !settings)return invalid_parameter;memcpy(settings,video_trick_state,sizeof video_trick_state);return 0;}
static int decoder_video_trick_state(uintptr_t decoder,const void *settings)
{
 if(decoder!=video_decoder_handle || !settings)return invalid_parameter;
 memcpy(video_trick_state,settings,sizeof video_trick_state);
 if(video_pump){
  if(decoder_trick(video_pump))return unsupported;
 }
 return 0;
}
int NEXUS_VideoDecoder_SetTrickState(uintptr_t decoder,const void *settings)
{
 pthread_mutex_lock(&decoder_lifecycle_lock);
 int result=decoder_video_trick_state(decoder,settings);
 pthread_mutex_unlock(&decoder_lifecycle_lock);
 return result;
}
#endif
