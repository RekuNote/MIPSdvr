/* Candidate host reader: libbluray playlists through parent-served block reads.
 * No HTTP code, credentials, URLs, player controls, decoder or output files.
 * Public API declarations: private unmodified VideoLAN 1.3.4 header beside us.
 * Build on Linux; host architecture, not the Premiere MIPS ABI.
 */
#define _GNU_SOURCE
#include "bluray-1.3.4.h"
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <inttypes.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <unistd.h>

enum { REQUEST=1,META=2,SAMPLE=3,FINAL=4,READY=5,DATA=10,FAILED=11,START=12 };
static int io_failed;
static unsigned block_callbacks;
static int streaming;
static int exact_read(void *buffer,size_t size)
{
    unsigned char *out=buffer;
    while(size){ssize_t count=read(STDIN_FILENO,out,size);if(count<0&&errno==EINTR)continue;if(count<=0)return 0;out+=count;size-=(size_t)count;}return 1;
}
static int exact_write(const void *buffer,size_t size)
{
    const unsigned char *in=buffer;
    while(size){ssize_t count=write(STDOUT_FILENO,in,size);if(count<0&&errno==EINTR)continue;if(count<=0)return 0;in+=count;size-=(size_t)count;}return 1;
}
static int frame(uint32_t type,const void *data,uint32_t length)
{uint32_t header[2]={htonl(type),htonl(length)};return exact_write(header,sizeof header)&&exact_write(data,length);}
static int finish(const char *reason,int success)
{
    char result[256];int count=snprintf(result,sizeof result,"{\"success\":%s,\"reason\":\"%s\",\"io_failed\":%s}",success?"true":"false",reason,io_failed?"true":"false");
    if(count>0&&(size_t)count<sizeof result)frame(FINAL,result,(uint32_t)count);
    return success?0:2;
}
static int read_blocks(void *handle,void *buffer,int lba,int blocks)
{
    (void)handle;
    if(io_failed)return 0;
    if(!streaming&&++block_callbacks>4096){io_failed=1;return 0;}
    if(lba<0||blocks<=0||blocks>2048){io_failed=1;return 0;}
    uint32_t request[2]={htonl((uint32_t)lba),htonl((uint32_t)blocks)},reply[2];
    if(!frame(REQUEST,request,sizeof request)||!exact_read(reply,sizeof reply)){io_failed=1;return 0;}
    uint32_t type=ntohl(reply[0]),length=ntohl(reply[1]);
    if(type==FAILED&&length==4){uint32_t ignored;exact_read(&ignored,sizeof ignored);io_failed=1;return 0;}
    if(type!=DATA||length!=(uint32_t)blocks*2048u||!exact_read(buffer,length)){io_failed=1;return 0;}
    return blocks;
}
static int constrain(void)
{
    if(getuid()!=1000||geteuid()!=1000||getgid()!=1000)return 0;
    struct rlimit core={0,0},memory={256u*1024u*1024u,256u*1024u*1024u},cpu;
    if(getrlimit(RLIMIT_CPU,&cpu)||cpu.rlim_max!=RLIM_INFINITY)return 0;
    cpu.rlim_cur=3; /* Index-only soft limit, lifted after a verified selection. */
    if(setrlimit(RLIMIT_CORE,&core)||setrlimit(RLIMIT_AS,&memory)||setrlimit(RLIMIT_CPU,&cpu)||setpriority(PRIO_PROCESS,0,19))return 0;
    if(syscall(SYS_ioprio_set,1,0,3u<<13)<0)return 0;
    cpu_set_t available,chosen;CPU_ZERO(&available);CPU_ZERO(&chosen);
    if(sched_getaffinity(0,sizeof available,&available))return 0;
    int found=-1;for(int cpu_index=0;cpu_index<CPU_SETSIZE;cpu_index++)if(CPU_ISSET(cpu_index,&available))found=cpu_index;
    if(found<0)return 0;
    CPU_SET(found,&chosen);
    return sched_setaffinity(0,sizeof chosen,&chosen)==0;
}
static int same_streams(const BLURAY_STREAM_INFO *a,const BLURAY_STREAM_INFO *b,unsigned count)
{
    if(count&&(!a||!b))return 0;
    for(unsigned i=0;i<count;i++)if(!a[i].pid||a[i].pid>8191||a[i].pid!=b[i].pid||a[i].coding_type!=b[i].coding_type||memcmp(a[i].lang,b[i].lang,3))return 0;
    return 1;
}
static int streams_json(char *buffer,size_t capacity,int used,const char *key,const BLURAY_STREAM_INFO *streams,unsigned count)
{
    if(count>64||(count&&!streams)||used<0||(size_t)used>=capacity-128)return -1;
    used+=snprintf(buffer+used,capacity-(size_t)used,",\"%s\":[",key);
    for(unsigned i=0;i<count;i++){
        if(!streams[i].pid||streams[i].pid>8191||(size_t)used>=capacity-160)return -1;
        char lang[4]="und";int valid=1;for(unsigned j=0;j<3;j++)if(streams[i].lang[j]<'a'||streams[i].lang[j]>'z')valid=0;
        if(valid)memcpy(lang,streams[i].lang,3);
        used+=snprintf(buffer+used,capacity-(size_t)used,"%s{\"pid\":%u,\"coding_type\":%u,\"lang\":\"%s\"}",i?",":"",streams[i].pid,streams[i].coding_type,lang);
    }
    if((size_t)used>=capacity-2)return -1;
    used+=snprintf(buffer+used,capacity-(size_t)used,"]");return used;
}
#define IMPORT(name) __typeof__(&name) p_##name=(__typeof__(&name))dlsym(library,#name);if(!p_##name){dlclose(library);return finish("missing_library_symbol",0);}
int main(int argc,char **argv)
{
    signal(SIGPIPE,SIG_IGN);alarm(22);
    pid_t parent=getppid();if(prctl(PR_SET_PDEATHSIG,SIGKILL)||getppid()!=parent)return finish("parent_lifetime_failure",0);
    if(!constrain())return finish("child_constraint_failure",0);
    if(argc!=3)return finish("invalid_expected_duration",0);
    char *end=NULL;errno=0;uint64_t expected_ticks=strtoull(argv[1],&end,10);
    if(errno||!end||*end||expected_ticks>UINT64_C(10000000000000000))return finish("invalid_expected_duration",0);
    errno=0;uint64_t start_ms=strtoull(argv[2],&end,10);
    if(errno||!end||*end||start_ms>UINT64_C(1000000000000))return finish("invalid_seek",0);
    void *library=dlopen("libbluray.so.2",RTLD_NOW|RTLD_LOCAL);
    if(!library)return finish("missing_libbluray_so2",0);
    IMPORT(bd_get_version);IMPORT(bd_init);IMPORT(bd_open_stream);IMPORT(bd_close);IMPORT(bd_get_disc_info);
    IMPORT(bd_get_titles);IMPORT(bd_get_main_title);IMPORT(bd_get_title_info);IMPORT(bd_free_title_info);IMPORT(bd_select_title);IMPORT(bd_read);IMPORT(bd_seek_time);IMPORT(bd_tell_time);
    int major=0,minor=0,micro=0;p_bd_get_version(&major,&minor,&micro);
    /* Pin the inspected public struct ABI; do not guess newer/older layouts. */
    if(major!=1||minor!=3||micro!=4){dlclose(library);return finish("unsupported_library_version",0);}
    BLURAY *disc=p_bd_init();if(!disc){dlclose(library);return finish("initialization_failed",0);}
    int success=0;const char *reason="open_failed";BLURAY_TITLE_INFO *info=NULL;
    if(!p_bd_open_stream(disc,NULL,read_blocks))goto done;
    const BLURAY_DISC_INFO *disc_info=p_bd_get_disc_info(disc);
    if(!disc_info||!disc_info->bluray_detected){reason="bluray_not_detected";goto done;}
    if((disc_info->aacs_detected&&!disc_info->aacs_handled)||(disc_info->bdplus_detected&&!disc_info->bdplus_handled)){reason="unhandled_encryption";goto done;}
    uint32_t titles=p_bd_get_titles(disc,TITLES_RELEVANT,0);
    if(!titles||titles>4096){reason="title_count_unavailable_or_bound";goto done;}
    int main_title=p_bd_get_main_title(disc);
    if(main_title<0||(uint32_t)main_title>=titles){reason="main_title_unavailable";goto done;}
    info=p_bd_get_title_info(disc,(uint32_t)main_title,0);
    if(!info||!info->duration||!info->clip_count||!info->clips||info->clip_count>4096||info->playlist>99999){reason="title_info_unavailable_or_bound";goto done;}
    BLURAY_CLIP_INFO *first=&info->clips[0];
    for(uint32_t i=0;i<info->clip_count;i++){
        BLURAY_CLIP_INFO *clip=&info->clips[i];
        if(clip->video_stream_count!=first->video_stream_count||clip->audio_stream_count!=first->audio_stream_count||clip->pg_stream_count!=first->pg_stream_count||
           !same_streams(first->video_streams,clip->video_streams,first->video_stream_count)||!same_streams(first->audio_streams,clip->audio_streams,first->audio_stream_count)||!same_streams(first->pg_streams,clip->pg_streams,first->pg_stream_count)){
            reason="changing_playlist_stream_map";goto done;
        }
    }
    uint64_t expected90k=expected_ticks*9u/1000u,difference=expected90k>info->duration?expected90k-info->duration:info->duration-expected90k;
    uint64_t tolerance=expected90k/200u;if(tolerance<180000)tolerance=180000;
    int matches=expected_ticks>0&&difference<=tolerance;
    char metadata[32768];int used=snprintf(metadata,sizeof metadata,"{\"version\":[%d,%d,%d],\"uid\":%u,\"gid\":%u,\"nice\":19,\"ionice_class\":3,\"cpu_count\":1,\"title_count\":%u,\"main_title_index\":%d,\"playlist\":%u,\"duration90k\":%" PRIu64 ",\"clip_count\":%u,\"angle_count\":%u,\"chapter_count\":%u,\"expected_ticks\":%" PRIu64 ",\"duration_matches_metadata\":%s,\"difference90k\":%" PRIu64 ",\"clips\":[",major,minor,micro,(unsigned)getuid(),(unsigned)getgid(),titles,main_title,info->playlist,info->duration,info->clip_count,info->angle_count,info->chapter_count,expected_ticks,matches?"true":"false",difference);
    for(uint32_t index=0;info->clips&&index<info->clip_count&&index<64;index++){
        BLURAY_CLIP_INFO *clip=&info->clips[index];int valid=clip->clip_id[5]==0;
        for(unsigned digit=0;digit<5;digit++)if(clip->clip_id[digit]<'0'||clip->clip_id[digit]>'9')valid=0;
        if(used<0||(size_t)used>=sizeof metadata-256){reason="metadata_bound";goto done;}
        used+=snprintf(metadata+used,sizeof metadata-(size_t)used,"%s{\"id\":\"%s\",\"in90k\":%" PRIu64 ",\"out90k\":%" PRIu64 ",\"start90k\":%" PRIu64 "}",index?",":"",valid?clip->clip_id:"invalid",clip->in_time,clip->out_time,clip->start_time);
    }
    if(used<0||(size_t)used>=sizeof metadata-64){reason="metadata_bound";goto done;}
    used+=snprintf(metadata+used,sizeof metadata-(size_t)used,"]");
    used=streams_json(metadata,sizeof metadata,used,"video",first->video_streams,first->video_stream_count);
    used=streams_json(metadata,sizeof metadata,used,"audio",first->audio_streams,first->audio_stream_count);
    used=streams_json(metadata,sizeof metadata,used,"pg",first->pg_streams,first->pg_stream_count);
    if(used<0||(size_t)used>=sizeof metadata-2){reason="metadata_bound";goto done;}
    used+=snprintf(metadata+used,sizeof metadata-(size_t)used,"}");
    if(!frame(META,metadata,(uint32_t)used)){reason="parent_closed";goto done;}
    if(!expected_ticks){reason="metadata_duration_unavailable";goto done;}
    if(!matches){reason="metadata_duration_mismatch";goto done;}
    if(p_bd_select_title(disc,(uint32_t)main_title)<=0){reason="title_selection_failed";goto done;}
    if(start_ms>=info->duration/90u){reason="seek_past_title";goto done;}
    if(start_ms&&p_bd_seek_time(disc,start_ms*90u)<0){reason="title_seek_failed";goto done;}
    char state[192];int length=snprintf(state,sizeof state,"{\"requested_start_ms\":%" PRIu64 ",\"actual_seek90k\":%" PRIu64 "}",start_ms,p_bd_tell_time(disc));
    if(!frame(READY,state,(uint32_t)length)){reason="parent_closed";goto done;}
    alarm(30);uint32_t command[2];
    if(!exact_read(command,sizeof command)||ntohl(command[0])!=START||ntohl(command[1])!=0){reason="parent_closed_before_start";goto done;}
    struct rlimit cpu;if(getrlimit(RLIMIT_CPU,&cpu)){reason="stream_constraint_failure";goto done;}cpu.rlim_cur=cpu.rlim_max;
    if(setrlimit(RLIMIT_CPU,&cpu)){reason="stream_constraint_failure";goto done;}
    streaming=1;alarm(0);
    unsigned char sample[256*1024];
    for(;;){
        int count=p_bd_read(disc,sample,sizeof sample);
        if(count<0||count>(int)sizeof sample||io_failed){reason="selected_title_read_failed";break;}
        if(!count){
            uint64_t position=p_bd_tell_time(disc);
            if(position<info->duration&&info->duration-position>450000u){reason="premature_title_eof";break;}
            success=1;reason="clean_eof";break;
        }
        if(!frame(SAMPLE,sample,(uint32_t)count)){reason="parent_closed";break;}
    }
done:
    if(info)p_bd_free_title_info(info);
    p_bd_close(disc);dlclose(library);
    return finish(reason,success);
}
