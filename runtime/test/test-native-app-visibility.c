#include <assert.h>
#include <stdio.h>
#include "../native/native_app_visibility.h"
static int backs,output,task;
static void go_back(void *out,void *self){assert(out==&output && self==&task);backs++;}
static void check(const char *json,int hidden)
{
    int before=backs;
    assert(native_app_refuse_retired(json,strlen(json),&output,&task,go_back)==hidden);
    assert(backs==before+hidden);
}
int main(void)
{
    check("{\"type\":\"uiNavigate\",\"uri\":\"x-tivo:netflix:netflix\"}",1);
    check("{\"uri\" : \"x-tivo:vudu:vudu\"}",1);
    check("{\"uri\":\"x-tivo:web:tvstore\"}",1);check("{\"uri\":\"opentivo:netflix\"}",1);
    check("{\"uri\":\"opentivo:youtube\"}",0);
    check("{\"uri\":\"opentivo:android:org.example.netflix\"}",0);
    check("{\"metadata\":{\"uri\":\"x-tivo:netflix:netflix\"},\"uri\":\"opentivo:android:org.example\"}",0);
    check("{\"title\":\"x-tivo:netflix:netflix\",\"uri\":\"opentivo:youtube\"}",0);
    check("{\"uri\":\"x-tivo:flash:tivo_hdui?screenName=vod\"}",0);
    check("{\"uri\":\"x-tivo:classicui:playback\"}",0);
    check("{\"uri\":\"x-tivo:vudu:vudu-other\"}",0);
    check("{\"uri\":\"unfinished",0);
    assert(!native_app_retired_action(NULL,0));assert(!native_app_retired_action("{}",65537));
    assert(backs==4);puts("retired actions use original back once; custom apps and native playback unchanged");return 0;
}
