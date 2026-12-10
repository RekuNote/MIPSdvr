#ifndef OPENTE3_FIND_TORRENTS_H
#define OPENTE3_FIND_TORRENTS_H
#include <stdio.h>
#include <string.h>

#define FT_PLUGIN_ID "opente3FindTorrents"
#define FT_MAGIC "MIPSdvr Find Torrents 1\n"
#define FT_URI "x-tivo:flash:tivo_hdui?screenName=vod&entryPoint=torrentsRoot"
/* The same authored UiElement/action as the working original Apps route.
 * Its object, binding, button, listener and plugin are firmware GC objects. */
#define FT_JSON "{\"type\":\"uiElement\",\"uiElementId\":\"tivo:ue.1610612736\",\"displayName\":\"Torrents\",\"displayRank\":1100,\"displayArea\":\"findTvMoviesVideos\",\"buttonType\":\"simpleRotatingAd\",\"action\":{\"type\":\"uiNavigateAction\",\"uri\":\"" FT_URI "\"}}"

struct FTNative {
    void *(*creator)(void *controller);
    int (*contains)(void *creator, const char *name);
    void *(*data)(const char *json);
    void *(*button)(void *controller, const char *label, void *data);
    void *(*plugin)(void *controller, const char *name, void *button);
    int (*append)(void *controller, void *plugin);
};

/* Reject damaged/control-filled wire before calling any original factory. */
static int ft_label(FILE *file, char label[161])
{
    unsigned char wire[193];
    size_t count=fread(wire,1,sizeof wire,file), prefix=sizeof(FT_MAGIC)-1;
    if(ferror(file) || count<=prefix+1 || count>=sizeof wire ||
       memcmp(wire,FT_MAGIC,prefix) || wire[count-1]!='\n')return 0;
    size_t length=count-prefix-1;
    if(length>160)return 0;
    unsigned points=0;
    for(size_t i=0;i<length;){
        unsigned char first=wire[prefix+i++];unsigned value,more;
        if(first>=32 && first<127){points++;continue;}
        if(first>=0xc2 && first<=0xdf){value=first&31;more=1;}
        else if(first>=0xe0 && first<=0xef){value=first&15;more=2;}
        else if(first>=0xf0 && first<=0xf4){value=first&7;more=3;}
        else return 0;
        if(i+more>length)return 0;
        for(unsigned j=0;j<more;j++){
            unsigned char next=wire[prefix+i++];
            if((next&0xc0)!=0x80)return 0;
            value=(value<<6)|(next&63);
        }
        if((more==1 && value<0x80) || (more==2 && value<0x800) ||
           (more==3 && value<0x10000) || value>0x10ffff ||
           (value>=0xd800 && value<=0xdfff) || value==0x2028 || value==0x2029 ||
           (value>=0x80 && value<=0x9f))return 0;
        points++;
    }
    if(!points || points>40)return 0;
    memcpy(label,wire+prefix,length);label[length]=0;return 1;
}

static int ft_insert(void *controller,const char *label,const struct FTNative *api)
{
    void *creator=api->creator(controller);
    if(!creator)return 0; /* Original Find menu is absent/not ready. */
    int present=api->contains(creator,FT_PLUGIN_ID);
    if(present)return present>0?2:0; /* Unknown native layout fails closed. */
    void *data=api->data(FT_JSON);if(!data)return 0;
    void *button=api->button(controller,label,data);if(!button)return 0;
    void *plugin=api->plugin(controller,FT_PLUGIN_ID,button);if(!plugin)return 0;
    return api->append(controller,plugin)?1:0;
}
#endif
