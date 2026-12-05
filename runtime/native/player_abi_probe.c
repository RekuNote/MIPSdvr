/* Isolated diagnostic of original IDL factories; never starts playback. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
int Openteplayer_Init(void *unused)
{
    (void)unused;
    typedef int (*Platform)(void*);
    typedef int (*Output)(const void*,void*);
    Platform platform=dlsym(RTLD_DEFAULT,"HPK_GetPlatform_1v9");
    Output output=dlsym(RTLD_DEFAULT,"HPK_PlatformGetOutput_1v9");
    uintptr_t board[2]={0},display[2]={0};Dl_info location={0};
    if(platform && output){
        dladdr(platform,&location);fprintf(stderr,"HPK_PLATFORM wrapper=%p file=%s\n",platform,location.dli_fname);
        int status=platform(board);fprintf(stderr,"HPK_PLATFORM status=%#x object=%#lx ops=%#lx\n",status,(unsigned long)board[0],(unsigned long)board[1]);
        status=output(board,display);fprintf(stderr,"HPK_OUTPUT status=%#x object=%#lx ops=%#lx\n",status,(unsigned long)display[0],(unsigned long)display[1]);
        if(!status && display[0]){
            uintptr_t *original=(uintptr_t*)display[0];uintptr_t *methods=(uintptr_t*)original[13];
            if(methods && dladdr((void*)methods[1],&location))fprintf(stderr,"HPK_ORIGINAL_CONFIG file=%s offset=%#lx object=%#lx\n",location.dli_fname,(unsigned long)(methods[1]-(uintptr_t)location.dli_fbase),(unsigned long)original[12]);
        }
        typedef int (*Query)(void*,uint32_t,void**);
        typedef int (*Configure)(void*,void*,void*,void*,unsigned,void*);
        uint32_t *interface=dlsym(RTLD_DEFAULT,"HPK_INTERFACE_ID__HPK_TsOutput");void **stream=NULL;
        if(!status && interface){
            status=((Query*)(display[1]))[0]((void*)display[0],*interface,(void**)&stream);
            fprintf(stderr,"HPK_TS_OUTPUT query=%#x interface=%#x ops=%p\n",status,*interface,stream);
            if(!status && dladdr(stream[1],&location))fprintf(stderr,"HPK_CONFIG_METHOD file=%s offset=%#lx\n",location.dli_fname,(unsigned long)((uintptr_t)stream[1]-(uintptr_t)location.dli_fbase));
            void *library=dlopen("/lib/libmediautil.so",RTLD_LAZY);
            void *setup=library?dlsym(library,"_ZN20TvMediaUtilHpkOutput5SetupEjbb"):NULL;
            if(!status && setup && dladdr(setup,&location)){
                uint32_t first[8],second[12];
                memcpy(first,(char*)location.dli_fbase+0x7e74,sizeof(first));
                memcpy(second,(char*)location.dli_fbase+0x7e44,sizeof(second));
                struct List{uint32_t count;void *items;} groups[]={{4,first},{6,second}},root={2,groups};
                uintptr_t decoder[2]={0};
                status=((Configure*)stream)[1]((void*)display[0],&root,NULL,NULL,0,decoder);
                fprintf(stderr,"HPK_TS_OUTPUT configure=%#x decoder=%#lx,%#lx\n",status,(unsigned long)decoder[0],(unsigned long)decoder[1]);
                unsigned char private_output[1024]={0};
                typedef int (*Setup)(void*,unsigned,unsigned char,unsigned char);
                status=((Setup)setup)(private_output,0,1,0);
                fprintf(stderr,"HPK_FULL_SETUP_ONE status=%#x\n",status);
            }
        }
    }
    typedef void (*Create)(void**,void*,unsigned long);
    typedef void *(*Pool)(void);
    typedef void (*Assign)(void*,const char*);
    Create create=dlsym(RTLD_DEFAULT,"_ZN14TvIdlStructTmk6CreateEP10TmkMempoolm");
    Pool pool=dlsym(RTLD_DEFAULT,"_ZN7TmkInit14GetMainMempoolEv");
    Assign assign=dlsym(RTLD_DEFAULT,"_ZN9TmkStringaSEPKc");
    if(!create || !pool || !assign)return 1;
    void *object=NULL;create(&object,pool(),0x2a305);
    fprintf(stderr,"ABI_PROBE object=%p pool=%p assign=%p\n",object,pool(),assign);
    for(unsigned i=0;i<12 && object;i++)fprintf(stderr,"word%u=%#x ",i,((uint32_t*)object)[i]);
    fputs("\n",stderr);fflush(stderr);
    if(object)assign((char*)object+16,"ipasset://ffmpeg?url=http%3A%2F%2F10.0.2.2%3A11408%2Flive%2Ftest.ts&format=ts&protocol=http&duration=0");
    fputs("ABI_PROBE_ASSIGN_OK\n",stderr);return 0;
}
