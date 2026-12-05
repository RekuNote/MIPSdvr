/* Opaque request-generation proofs only. The host decides whether a natural
 * episode completion is authorized; no URLs, titles or credentials enter here. */
#ifndef OPENTE3_VOD_AUTOPLAY_H
#define OPENTE3_VOD_AUTOPLAY_H
static int autoplay_pair(const char *path,char owner[33],char identity[33])
{
    FILE *file=fopen(path,"r");if(!file)return 0;
    int valid=fscanf(file,"%32[0-9a-f] %32[0-9a-f]",owner,identity)==2;
    fclose(file);return valid && strlen(owner)==32 && strlen(identity)==32;
}
static void autoplay_event(const char *path,const char *owner,const char *identity)
{
    char temporary[128];snprintf(temporary,sizeof temporary,"%s.XXXXXX",path);
    int fd=mkstemp(temporary);if(fd<0)return;
    FILE *file=fdopen(fd,"w");if(!file){close(fd);unlink(temporary);return;}
    int valid=fprintf(file,"%s %s\n",owner,identity)>0;
    if(fclose(file))valid=0;
    if(!valid || rename(temporary,path))unlink(temporary);
}
static int autoplay_enabled(void)
{
    static __thread time_t checked;
    static __thread int present;
    time_t now=time(NULL);
    if(now!=checked){checked=now;present=!access("/run/opente3-autoplay-enabled",R_OK);}
    return present && jellyfin_vod_active();
}
static void autoplay_packet(void *context,int result)
{
    static __thread struct {void *context;char owner[33],identity[33];int emitted;} entries[4];
    static __thread unsigned replace;
    if(!autoplay_enabled())return;
    char owner[33]={0},identity[33]={0};
    if(!autoplay_pair("/run/opente3-autoplay-request",owner,identity))return;
    unsigned index=0;while(index<4 && entries[index].context!=context)index++;
    if(result==0) {
        if(index==4){index=replace++%4;memset(&entries[index],0,sizeof entries[index]);entries[index].context=context;}
        if(strcmp(entries[index].owner,owner))entries[index].emitted=0;
        memcpy(entries[index].owner,owner,33);memcpy(entries[index].identity,identity,33);
    } else if(result==-541478725 && index<4 && !entries[index].emitted &&
              !strcmp(entries[index].owner,owner) && !strcmp(entries[index].identity,identity)) {
        /* AVERROR_EOF, not a timeout/interruption/buffer submission error. The
         * host also requires clean producer EOF and an actually displayed tail. */
        autoplay_event("/run/opente3-autoplay-eos",owner,identity);entries[index].emitted=1;
    }
}
static void autoplay_user_input(void)
{
    if(!autoplay_enabled())return;
    char owner[33]={0},identity[33]={0};
    if(autoplay_pair("/run/opente3-autoplay-request",owner,identity))
        autoplay_event("/run/opente3-autoplay-key",owner,identity);
}
static int autoplay_next_vod(const char *identity)
{
    char next[33]={0},owner[33]={0};unsigned long long expiry=0;
    FILE *file=fopen("/run/opente3-autoplay-next","r");if(!file)return 0;
    int valid=fscanf(file,"%32[0-9a-f] %llu %32[0-9a-f]",next,&expiry,owner)==3;fclose(file);
    time_t now=time(NULL);
    if(!valid || strlen(next)!=32 || strlen(owner)!=32 || strcmp(next,identity) || now<=0 ||
       expiry<(unsigned long long)now || expiry-(unsigned long long)now>10)return 0;
    unlink("/run/opente3-autoplay-next");return 1;
}
#endif
