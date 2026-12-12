/* Attach a late original rating identity on the native UI thread only.
 * Never replace a held Showing/Program or refresh an existing Series. */
#ifndef OPENTE3_VOD_RATING_H
#define OPENTE3_VOD_RATING_H
#include <dirent.h>
#include <errno.h>
#include <inttypes.h>
#include <fcntl.h>

static uint64_t vod_rating_fnv(const unsigned char *bytes,size_t count)
{
    uint64_t value=UINT64_C(14695981039346656037);
    for(size_t i=0;i<count;++i)value=(value^bytes[i])*UINT64_C(1099511628211);
    return value;
}
static int vod_rating_userdb_name(const char *name)
{
    if(strncmp(name,"UserDb",6))return 0;
    name+=6;
    if(*name=='_'){++name;if(*name<'0'||*name>'9')return 0;while(*name>='0'&&*name<='9')++name;}
    if(strncmp(name,".sqlite",7))return 0;
    name+=7;
    return !*name || !strcmp(name,"-wal") || !strcmp(name,"-journal");
}
static int vod_rating_fence(const char *proof_path,const char *db_path,uint64_t hash)
{
    FILE *proof=fopen(proof_path,"r");if(!proof)return 0;
    char heading[32],name[96];unsigned version=0;uint64_t wanted=0;
    int valid=fscanf(proof,"%31s %u %" SCNx64,heading,&version,&wanted)==3 &&
        !strcmp(heading,"OPENTE3_NATIVE_RATING") && version==1 && wanted==hash;
    unsigned count=0;unsigned long long inode,size,mtime,ctime;
    while(valid){
        int fields=fscanf(proof," %95s %llu %llu %llu %llu",name,&inode,&size,&mtime,&ctime);
        if(fields==EOF)break;
        if(fields!=5 || !vod_rating_userdb_name(name) || ++count>64){valid=0;break;}
        char path[256];struct stat64 info;
        if(snprintf(path,sizeof path,"%s/%s",db_path,name)>=(int)sizeof path){valid=0;break;}
        /* Original libc exports __fxstat64; linux_user_disk.c supplies its
         * checked fstat64 wrapper. It does not export modern lstat64. */
        int descriptor=open(path,O_RDONLY|O_NOFOLLOW|O_NONBLOCK);
        if(descriptor<0){valid=0;break;}
        int failed=fstat64(descriptor,&info);close(descriptor);
        if(failed || !S_ISREG(info.st_mode) ||
           (uint64_t)info.st_ino!=inode || (uint64_t)info.st_size!=size ||
           (uint64_t)info.st_mtim.tv_sec*UINT64_C(1000000000)+info.st_mtim.tv_nsec!=mtime ||
           (uint64_t)info.st_ctim.tv_sec*UINT64_C(1000000000)+info.st_ctim.tv_nsec!=ctime){valid=0;break;}
    }
    fclose(proof);if(!valid || !count)return 0;
    /* A newly created WAL/journal/profile must also invalidate the proof. */
    DIR *directory=opendir(db_path);if(!directory)return 0;
    unsigned seen=0,total=0;struct dirent *entry;
    while((entry=readdir(directory))){if(++total>2048){valid=0;break;}if(vod_rating_userdb_name(entry->d_name))++seen;}
    closedir(directory);return valid && count==seen;
}
typedef unsigned long (*VodRatingKind)(const void*);
typedef const char *(*VodRatingUtf8)(const void*);
typedef void (*VodRatingAssign)(void*,const void*);
static struct {void *screen,*showing;char identity[33];} vod_rating_bound[8];
static unsigned vod_rating_next;
static void vod_rating_bind(void *screen,void *showing,const char *identity)
{
    if(!screen || !showing || !identity || strlen(identity)!=32)return;
    unsigned slot=8;
    for(unsigned i=0;i<8;++i)if(vod_rating_bound[i].screen==screen){slot=i;break;}
    if(slot==8)slot=vod_rating_next++%8;
    vod_rating_bound[slot].screen=screen;vod_rating_bound[slot].showing=showing;
    memcpy(vod_rating_bound[slot].identity,identity,33);
}
static const char *vod_rating_bound_identity(void *screen,void *showing)
{
    for(unsigned i=0;i<8;++i)if(vod_rating_bound[i].screen==screen && vod_rating_bound[i].showing==showing)
        return vod_rating_bound[i].identity;
    return NULL;
}
static int vod_rating_number(const char *name)
{
    if(!name || *name<'1'||*name>'9')return 0;
    uint64_t value=0;
    for(;*name;++name){if(*name<'0'||*name>'9')return 0;value=value*10+(*name-'0');if(value>=UINT64_C(2147483648))return 0;}
    return value!=0;
}
static int vod_rating_merge_initial(void *showing,void *fresh,VodRatingKind kind,VodRatingUtf8 utf8,VodRatingAssign assign)
{
    if(!showing || !fresh || kind(showing)!=0x299b4 || kind(fresh)!=0x299b4)return 0;
    void *old_program=*(void**)((uint8_t*)showing+72),*new_program=*(void**)((uint8_t*)fresh+72);
    if(!old_program || !new_program || kind(old_program)!=0x299b1 || kind(new_program)!=0x299b1)return 0;
    const char *old_name=utf8((uint8_t*)old_program+16);
    if(!old_name || *old_name || *(void**)((uint8_t*)old_program+264))return 0;
    void *series=*(void**)((uint8_t*)new_program+264);
    if(!series || kind(series)!=0x299b3 || !vod_rating_number(utf8((uint8_t*)new_program+16)))return 0;
    const char *name=utf8((uint8_t*)series+16),*server=utf8((uint8_t*)series+64);
    if(!name || strncmp(name,"0/",2) || !vod_rating_number(name+2) || !server || strcmp(name+2,server))return 0;
    /* Transfer exactly the native Series reference out of the temporary DTO.
     * Existing title/year/description, Program and Showing addresses survive. */
    assign((uint8_t*)old_program+16,(uint8_t*)new_program+16);
    *(void**)((uint8_t*)old_program+264)=series;
    *(void**)((uint8_t*)new_program+264)=NULL;
    return 1;
}

#ifndef OPENTE3_VOD_RATING_FIXTURE
static void vod_rating_before_key(void *screen,void *event)
{
    if(!screen || !event)return;
    void *showing=*(void**)((uint8_t*)screen+808);
    if(!showing)return;
    const char *bound=vod_rating_bound_identity(screen,showing);if(!bound)return;
    void *program=*(void**)((uint8_t*)showing+72);
    if(!program || *(void**)((uint8_t*)program+264))return;
    int (*key_code)(const void*)=(int(*)(const void*))dlsym(RTLD_DEFAULT,"_ZNK10SiKeyEvent10GetKeyCodeEv");
    int key=key_code?key_code(event):-1;if(key!=7 && key!=8)return;
    VodRatingUtf8 utf8=(VodRatingUtf8)firmware_symbol("/lib/libtmk.so","_ZNK9TmkString4Utf8Ev");
    const char *old_name=utf8?utf8((uint8_t*)program+16):NULL;
    if(!old_name || *old_name)return;
    char identity[33]={0};FILE *active=fopen("/run/opente3-vod-active","r");
    if(active){fscanf(active,"%32[0-9a-f]",identity);fclose(active);}
    if(strlen(identity)!=32 || strcmp(identity,bound))return;
    char path[160],proof[160];snprintf(path,sizeof path,"/etc/opente3-jellyfin-vod/%s.idl",identity);
    snprintf(proof,sizeof proof,"/etc/opente3-jellyfin-vod/%s.rating",identity);
    FILE *file=fopen(path,"rb");if(!file)return;
    unsigned char *bytes=malloc(65537);size_t count=bytes?fread(bytes,1,65537,file):0;fclose(file);
    uint64_t wire_hash=count && count<=65536?vod_rating_fnv(bytes,count):0;
    if(!count || count>65536 || !vod_rating_fence(proof,"/db",wire_hash)){free(bytes);return;}
    unsigned (*unmarshal)(void*,const void*,unsigned long,void**)=(void*)firmware_symbol("/lib/libtvbustmk.so","_ZN12TvMarshalTmk14UnmarshalEventEP10TmkMempoolPKvmR3refI14TvIdlStructTmkE");
    VodRatingKind kind=(VodRatingKind)firmware_symbol("/lib/libtvbustmk.so","_ZNK14TvIdlStructTmk11IdlStructIdEv");
    VodRatingAssign assign=(VodRatingAssign)firmware_symbol("/lib/libtmk.so","_ZN9TmkStringaSERKS_");
    void (*release)(void*)=(void*)firmware_symbol("/lib/libtmk.so","_ZN7TmkCore7DownRefEv");
    void *fresh=NULL;unsigned status=1;
    if(unmarshal && kind && assign && release)status=unmarshal(*(void**)((uint8_t*)screen+4),bytes,count,&fresh);
    free(bytes);
    if(!status && fresh){
        /* Recheck the same stat fence after unmarshalling, before touching the
         * original object. No database content is read on this key path. */
        if(vod_rating_fence(proof,"/db",wire_hash) &&
           vod_rating_merge_initial(showing,fresh,kind,utf8,assign))fprintf(stderr,"OPENTE3_VOD_NATIVE_RATING_ATTACHED\n");
    }
    if(fresh && release)release(fresh);
}
#endif
#endif
