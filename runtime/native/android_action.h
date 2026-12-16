#ifndef OPENTIVO_ANDROID_ACTION_H
#define OPENTIVO_ANDROID_ACTION_H
#include <stddef.h>
#include <string.h>
/* Accept only an exact quoted application URI from this task's own JSON.
 * No path, percent escape, shell word, query or arbitrary host command. */
static int android_action_package(const char *data,size_t length,char *package,size_t capacity)
{
    static const char prefix[]="\"opentivo:android:";
    if(!data || !package || capacity<4 || length>65536)return 0;
    for(size_t i=0;i+sizeof(prefix)-1<length;i++){
        if(memcmp(data+i,prefix,sizeof(prefix)-1))continue;
        size_t begin=i+sizeof(prefix)-1,j=begin;int dot=0,segment_start=1;
        for(;j<length && data[j]!='\"';j++){
            unsigned char c=(unsigned char)data[j];
            if(j-begin>=capacity-1)return 0;
            if(c=='.'){
                if(segment_start)return 0;
                dot=1;segment_start=1;
            }else{
                if(!((c>='A'&&c<='Z')||(c>='a'&&c<='z')||(!segment_start&&(c=='_'||(c>='0'&&c<='9')))))return 0;
                segment_start=0;
            }
        }
        if(j==length || j==begin || !dot || data[begin]=='.' || data[j-1]=='.')return 0;
        memcpy(package,data+begin,j-begin);package[j-begin]=0;return 1;
    }
    return 0;
}
#endif
