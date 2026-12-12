/* Synthetic host fixture; no firmware or device/mount/service operations. */
#define _GNU_SOURCE
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/stat.h>
#define OPENTE3_VOD_RATING_FIXTURE
#include "../native/vod_rating.h"
static unsigned long kind(const void *object){unsigned long result;memcpy(&result,object,sizeof result);return result;}
static const char *utf8(const void *field){const char *result;memcpy(&result,field,sizeof result);return result;}
static void assign(void *field,const void *source){memcpy(field,source,sizeof(char*));}
static void ptr(void *object,unsigned offset,void *value){memcpy((char*)object+offset,&value,sizeof value);}
int main(void)
{
    unsigned char held[320]={0},old[320]={0},fresh[320]={0},program[320]={0},series[100]={0};
    *(unsigned long*)held=*(unsigned long*)fresh=0x299b4;
    *(unsigned long*)old=*(unsigned long*)program=0x299b1;*(unsigned long*)series=0x299b3;
    ptr(held,72,old);ptr(fresh,72,program);ptr(program,264,series);
    old[260]=77;program[260]=88;
    ptr(old,16,"");ptr(old,96,"Source description");ptr(program,16,"202");ptr(series,16,"0/201");ptr(series,64,"201");
    vod_rating_bind((void*)1,held,"11111111111111111111111111111111");
    assert(!strcmp(vod_rating_bound_identity((void*)1,held),"11111111111111111111111111111111"));
    assert(!vod_rating_bound_identity((void*)1,fresh));
    assert(vod_rating_merge_initial(held,fresh,kind,utf8,assign));
    assert(*(void**)(held+72)==old && *(void**)(old+264)==series && !*(void**)(program+264));
    assert(old[260]==77 && program[260]==88);
    assert(!strcmp(utf8(old+16),"202") && !strcmp(utf8(old+96),"Source description"));
    /* A real existing Series is never replaced, including during SetThumbs. */
    assert(!vod_rating_merge_initial(held,fresh,kind,utf8,assign));
    ptr(old,16,"");ptr(old,264,NULL);ptr(program,264,series);ptr(series,16,"201");
    assert(!vod_rating_merge_initial(held,fresh,kind,utf8,assign));
    char dir[]="/tmp/opente3-vod-rating-XXXXXX";assert(mkdtemp(dir));char db[256],proof[256];
    snprintf(db,sizeof db,"%s/UserDb.sqlite",dir);snprintf(proof,sizeof proof,"%s/fence",dir);
    FILE *file=fopen(db,"w");assert(file);fputs("private",file);fclose(file);
    struct stat64 info;assert(!stat64(db,&info));file=fopen(proof,"w");assert(file);
    fprintf(file,"OPENTE3_NATIVE_RATING 1 %016" PRIx64 "\nUserDb.sqlite %llu %llu %llu %llu\n",UINT64_C(123),
        (unsigned long long)info.st_ino,(unsigned long long)info.st_size,
        (unsigned long long)info.st_mtim.tv_sec*1000000000ULL+info.st_mtim.tv_nsec,
        (unsigned long long)info.st_ctim.tv_sec*1000000000ULL+info.st_ctim.tv_nsec);fclose(file);
    assert(vod_rating_fence(proof,dir,123));assert(!vod_rating_fence(proof,dir,124));
    file=fopen(db,"a");assert(file);fputs("changed",file);fclose(file);
    assert(!vod_rating_fence(proof,dir,123));
    assert(!unlink(db));assert(!symlink(proof,db));
    assert(!vod_rating_fence(proof,dir,123));
    assert(vod_rating_fnv((const unsigned char*)"a",1)==UINT64_C(12638187200555641996));
    assert(!unlink(db));assert(!unlink(proof));assert(!rmdir(dir));puts("VOD_RATING_INITIAL_MERGE_AND_FENCE_PASS");return 0;
}
