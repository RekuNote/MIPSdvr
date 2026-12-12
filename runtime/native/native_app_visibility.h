/* Retired app actions may survive in an already resolved native menu row. */
#ifndef OPENTE3_NATIVE_APP_VISIBILITY_H
#define OPENTE3_NATIVE_APP_VISIBILITY_H
#include <stddef.h>
#include <string.h>
static int native_app_retired_uri(const char *uri,size_t length)
{
    const char *retired[]={"x-tivo:netflix:netflix","x-tivo:vudu:vudu",
                           "x-tivo:web:tvstore","opentivo:netflix"};
    for(unsigned i=0;i<sizeof retired/sizeof *retired;i++)
        if(strlen(retired[i])==length && !memcmp(uri,retired[i],length))return 1;
    return 0;
}
static int native_app_json_space(char value)
{return value==' ' || value=='\t' || value=='\r' || value=='\n';}
static int native_app_retired_action(const char *json,size_t length)
{
    if(!json || !length || length>65536)return 0;
    unsigned depth=0;
    for(size_t i=0;i<length;i++) {
        if(json[i]=='{' || json[i]=='['){depth++;continue;}
        if(json[i]=='}' || json[i]==']'){if(depth)depth--;continue;}
        if(json[i]!='"')continue;
        size_t start=++i;int escaped=0;
        for(;i<length;i++) {
            if(json[i]=='\\'){escaped=1;if(++i>=length)return 0;continue;}
            if(json[i]=='"')break;
        }
        if(i>=length)return 0;
        /* UiNavigate's own uri, not a title or nested app metadata field. */
        if(depth!=1 || escaped || i-start!=3 || memcmp(json+start,"uri",3))continue;
        size_t at=i+1;
        while(at<length && native_app_json_space(json[at]))at++;
        if(at>=length || json[at++]!=':')continue;
        while(at<length && native_app_json_space(json[at]))at++;
        if(at>=length || json[at++]!='"')continue;
        start=at;
        while(at<length && json[at]!='"' && json[at]!='\\')at++;
        return at<length && json[at]=='"' && native_app_retired_uri(json+start,at-start);
    }
    return 0;
}
static int native_app_refuse_retired(const char *json,size_t length,void *out,void *self,
                                      void (*go_back)(void *,void *))
{
    if(!go_back || !native_app_retired_action(json,length))return 0;
    go_back(out,self);return 1;
}
#endif
