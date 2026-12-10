/* Owned local-download offers use the Premiere's original broadband download
 * confirmation/task, instead of launching an external provider application. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
struct Text {int length;const char *data;};
#ifndef FW_ADDRESS
#define FW_ADDRESS(address) ((void *)(uintptr_t)(address))
#endif
#define FW_VALUE(address) (*(void **)FW_ADDRESS(address))
static void (*original_download)(void *,void *,void **);
static void (*original_watch)(void *,void *,void **);
static void (*original_app_start)(void *,void *);
static void (*original_version_rows)(void **,void *,void **);
static uintptr_t method(void *object,unsigned offset)
{uintptr_t value;memcpy(&value,(char *)*(void **)object+offset,sizeof value);return value;}
static int json_text(struct Text *out,const struct Text *json,const char *key)
{
    out->length=0;out->data=NULL;int depth=0;
    for(int i=0;i<json->length;i++){
        char c=json->data[i];
        if(c=='{' || c=='['){depth++;continue;}
        if(c=='}' || c==']'){depth--;continue;}
        if(c!='"')continue;
        int start=++i,escaped=0;
        while(i<json->length && json->data[i]!='"'){
            if(json->data[i]=='\\'){escaped=1;i++;}i++;
        }
        if(depth!=1 || escaped || i-start!=(int)strlen(key) || memcmp(json->data+start,key,i-start))continue;
        int p=i+1;
        while(p<json->length && (json->data[p]==' ' || json->data[p]=='\n' || json->data[p]=='\r' || json->data[p]=='\t'))p++;
        if(p>=json->length || json->data[p++]!=':')continue;
        while(p<json->length && (json->data[p]==' ' || json->data[p]=='\n' || json->data[p]=='\r' || json->data[p]=='\t'))p++;
        if(p>=json->length || json->data[p++]!='"')return 0;
        start=p;
        while(p<json->length && json->data[p]!='"' && json->data[p]!='\\')p++;
        if(p>=json->length || json->data[p]!='"')return 0;
        out->data=json->data+start;out->length=p-start;return 1;
    }
    return 0;
}
static int matches(struct Text *text,const char *literal)
{return text->data && text->length==(int)strlen(literal) && !memcmp(text->data,literal,text->length);}
static int serialize_offer(struct Text *json,void *offer)
{
    void *trio=NULL,*object=offer;
    json->data=NULL;json->length=0;
    ((void (*)(void **,void **))FW_ADDRESS(0x7c1350))(&trio,&object);
    if(!trio)return 0;
    ((void (*)(struct Text *,void **,int))FW_ADDRESS(0x251d848))(json,&trio,0);
    return json->data && json->length>=2 && json->length<=1048576;
}
static int offer_number(const struct Text *id,unsigned *value)
{
    if(!id->data || id->length<10 || id->length>20 || memcmp(id->data,"tivo:of.",8))return 0;
    *value=0;
    for(int i=8;i<id->length;i++){
        unsigned digit=(unsigned)(id->data[i]-'0');
        if(digit>9 || *value>214748364u)return 0;
        *value=*value*10+digit;
    }
    return 1;
}
static int owned_download(void *offer)
{
    struct Text source,transport,id,json={0};
    /* Trio's schema fields aren't Haxe reflection properties. Use the
     * firmware's own serializer, retaining its field names and enum values. */
    if(!serialize_offer(&json,offer))return 0;
    json_text(&source,&json,"sourceName");json_text(&transport,&json,"transportType");
    json_text(&id,&json,"offerId");
    if(!matches(&transport,"dod"))return 0;
    unsigned value;
    if(!offer_number(&id,&value))return 0;
    return (matches(&source,"Download to My Shows") && value>=0x70000000u && value<=0x7fffffffu) ||
           (matches(&source,"Download Torrent") && value>=0x60000000u && value<=0x6fffffffu);
}
static int torrent_download(void *offer)
{
    struct Text source,transport,id,json={0};unsigned number;
    return serialize_offer(&json,offer) && json_text(&source,&json,"sourceName") &&
        matches(&source,"Download Torrent") && json_text(&transport,&json,"transportType") &&
        matches(&transport,"dod") && json_text(&id,&json,"offerId") && offer_number(&id,&number) &&
        number>=0x60000000u && number<=0x6fffffffu;
}
static int version_label(void *offer,char *out,size_t capacity)
{
    struct Text source,transport,id,label,json={0};unsigned number;
    if(!serialize_offer(&json,offer))return 0;
    json_text(&source,&json,"sourceName");json_text(&transport,&json,"transportType");
    json_text(&id,&json,"offerId");json_text(&label,&json,"subtitle");
    if(!offer_number(&id,&number))return 0;
    int owned=matches(&transport,"ipVod") && number>=0x20000000u && number<0x40000000u;
    owned|=matches(&source,"Download to My Shows") && matches(&transport,"dod") &&
           number>=0x70000000u && number<=0x7fffffffu;
    owned|=matches(&source,"Download Torrent") && matches(&transport,"dod") &&
           number>=0x60000000u && number<=0x6fffffffu;
    if(!owned || !label.data || label.length<=9 || label.length>150 ||
       memcmp(label.data,"Version: ",9) || capacity<=(size_t)label.length-9)return 0;
    for(int i=9;i<label.length;i++)if((unsigned char)label.data[i]<32 || (unsigned char)label.data[i]>126)return 0;
    memcpy(out,label.data+9,label.length-9);out[label.length-9]=0;return 1;
}
/* A title's "Watch now" list (VodOfferMenuDelegate) prints only the provider
 * name, so every copy on one server was the same row. The row is narrow: show
 * the label through its file size, then the server when Python added one. */
static int row_label(const char *full,char *out,size_t capacity)
{
    size_t used=0;int sized=0;
    while(*full){
        const char *end=strstr(full," / ");
        size_t length=end?(size_t)(end-full):strlen(full);
        if(sized && strncmp(full,"on ",3))break;
        if(used+length+2>capacity)return 0;
        if(used)out[used++]=' ';
        memcpy(out+used,full,length);used+=length;
        if(sized)break;
        sized=length>2 && full[length-1]=='B' && (full[length-2]==' ' || (length>3 && full[length-3]==' '));
        if(!end)break;
        full=end+3;
    }
    out[used]=0;return used>0;
}
typedef void *(*OfferNameFn)(struct Text *,void *,void **);
static OfferNameFn original_offer_name,original_vod_name;
static void *name_offer(OfferNameFn original,struct Text *out,void *delegate,void **offer)
{
    char full[160],label[160];
    void *result=original(out,delegate,offer);
    if(offer && *offer && version_label(*offer,full,sizeof full) && row_label(full,label,sizeof label))
        ((void (*)(struct Text *,const char *))FW_ADDRESS(0x3386e30))(out,label);
    return result;
}
static void *offer_name(struct Text *out,void *delegate,void **offer)
{return name_offer(original_offer_name,out,delegate,offer);}
static void *vod_name(struct Text *out,void *delegate,void **offer)
{return name_offer(original_vod_name,out,delegate,offer);}
static int array_length(void *array)
{int count;memcpy(&count,(char *)array+sizeof(void *),sizeof count);return count;}
static void array_get(void **out,void *array,int at)
{((void (*)(void **,void *,int))FW_ADDRESS(0x6a49fc))(out,array,at);}
static void array_new(void **out)
{((void (*)(void **,int,int))FW_ADDRESS(0x6a5bb0))(out,0,0);}
static void array_push(void *array,void **value)
{((void (*)(void *,void **))FW_ADDRESS(0x6a5138))(array,value);}
static void version_rows(void **out,void *controller,void **offers)
{
    int count=offers && *offers?array_length(*offers):0;
    char label[160];
    if(count<1 || count>200){original_version_rows(out,controller,offers);return;}
    /* The firmware normally combines a provider's HD/SD prices into one row.
     * Explicit library versions each retain their own offer and native row. */
    for(int i=0;i<count;i++){
        void *offer=NULL;array_get(&offer,*offers,i);
        if(!offer || !version_label(offer,label,sizeof label)){
            original_version_rows(out,controller,offers);return;
        }
    }
    void *volatile combined=NULL;array_new((void **)&combined);
    for(int i=0;i<count;i++){
        void *volatile offer=NULL,*volatile single=NULL,*volatile rows=NULL;
        array_get((void **)&offer,*offers,i);
        array_new((void **)&single);array_push((void *)single,(void **)&offer);
        original_version_rows((void **)&rows,controller,(void **)&single);
        if(!rows)continue;
        int row_count=array_length((void *)rows);
        if(row_count<0 || row_count>200){original_version_rows(out,controller,offers);return;}
        for(int j=0;j<row_count;j++){
            void *row=NULL;array_get(&row,(void *)rows,j);
            if(row && *(void **)row==FW_ADDRESS(0x4902828) &&
               version_label((void *)offer,label,sizeof label)){
                struct Text old={0},suffix={0},joined={0};char tail[176];
                memcpy(&old,(char *)row+sizeof(void *),sizeof old);
                if(old.data && old.length>0 && old.length<=500){
                    /* "Download from <server> - " filled the row before the
                     * version, so every download looked identical. Download
                     * rows name the version itself; Watch rows keep the server. */
                    int download=owned_download((void *)offer);
                    snprintf(tail,sizeof tail,download?"Download %s":" - %s",label);
                    ((void (*)(struct Text *,const char *))FW_ADDRESS(0x3386e30))(&suffix,tail);
                    if(download)joined=suffix;
                    else ((void (*)(struct Text *,const struct Text *,const struct Text *))FW_ADDRESS(0x3386918))(&joined,&old,&suffix);
                    memcpy((char *)row+sizeof(void *),&joined,sizeof joined);
                }
            }
            array_push((void *)combined,&row);
        }
    }
    *out=(void *)combined;
}
/* The original Get From highlight reads only cached PartnerInfo artwork.
 * Owned torrent releases carry their own art and swarm details instead. Feed
 * those into the firmware's existing image component and a stock caption;
 * retain its Render, image loading, font/theme lookup and list navigation. */
struct PreviewNullInt {unsigned char empty,pad[3];int value;};
static void (*original_preview_highlight)(void *,void *,void **);
static int preview_count_value(const char *value,size_t length)
{
    if(length==1 && *value=='?')return 1;
    if(!length)return 0;
    for(size_t i=0;i<length;i++)if(value[i]<'0' || value[i]>'9')return 0;
    return 1;
}
static int preview_counts(const struct Text *json,char *out,size_t capacity)
{
    static const char key[]="description";
    int depth=0;
    for(int i=0;i<json->length;i++){
        char c=json->data[i];
        if(c=='{' || c=='['){depth++;continue;}
        if(c=='}' || c==']'){depth--;continue;}
        if(c!='"')continue;
        int start=++i,escaped=0;
        while(i<json->length && json->data[i]!='"'){
            if(json->data[i]=='\\'){escaped=1;i++;}i++;
        }
        if(depth!=1 || escaped || i-start!=(int)sizeof(key)-1 ||
           memcmp(json->data+start,key,sizeof(key)-1))continue;
        int p=i+1;
        while(p<json->length && strchr(" \r\n\t",json->data[p]))p++;
        if(p>=json->length || json->data[p++]!=':')return 0;
        while(p<json->length && strchr(" \r\n\t",json->data[p]))p++;
        if(p>=json->length || json->data[p++]!='"')return 0;
        size_t used=0;int lines=0;
        while(p<json->length && json->data[p]!='"'){
            c=json->data[p++];
            if(c=='\\'){
                if(p>=json->length)return 0;
                c=json->data[p++];
                if(c=='n')c='\n';
                else if(c=='r')continue;
                else if(c!='\\' && c!='"' && c!='/')return 0;
            }
            if(c=='\n' && ++lines==2)break;
            if(used+1>=capacity || (c!='\n' && ((unsigned char)c<32 || (unsigned char)c>126)))return 0;
            out[used++]=c;
        }
        out[used]=0;
        if(strncmp(out,"Seeders: ",9))return 0;
        char *second=strchr(out,'\n');
        if(!second || strncmp(second+1,"Leechers: ",10))return 0;
        return preview_count_value(out+9,(size_t)(second-out-9)) &&
               preview_count_value(second+11,strlen(second+11));
    }
    return 0;
}
/* Public offer JSON can omit imageUrl after Trio note conversion. The
 * host publishes the same artwork URL under the already-bound system-info
 * directory. Only a validated owned numeric offer ID becomes a filename. */
#ifndef OPENTE3_PREVIEW_DIRECTORY
#define OPENTE3_PREVIEW_DIRECTORY "/etc/opentivo-system-info/torrent-preview"
#endif
static int preview_image_file(char *out,size_t capacity,unsigned number)
{
    if(capacity<2 || number<0x60000000u || number>0x6fffffffu)return 0;
    char path[128];
    int length=snprintf(path,sizeof path,"%s/%u.tsv",OPENTE3_PREVIEW_DIRECTORY,number);
    if(length<0 || (size_t)length>=sizeof path)return 0;
    FILE *file=fopen(path,"r");if(!file)return 0;
    if(!fgets(out,(int)capacity,file)){fclose(file);return 0;}
    size_t used=strlen(out);
    fclose(file);
    /* The publisher always writes a newline atomically. Require it so a
     * short read or an oversized line cannot become a truncated URL. */
    if(!used || out[used-1]!='\n'){out[0]=0;return 0;}
    out[--used]=0;
    if(used && out[used-1]=='\r')out[--used]=0;
    if(used<=7){out[0]=0;return 0;}
    for(size_t i=0;i<used;i++)if((unsigned char)out[i]<32 || (unsigned char)out[i]>126){out[0]=0;return 0;}
    return !strncmp(out,"http://",7) || !strncmp(out,"https://",8);
}

static void *preview_real(void *object)
{return object?((void *(*)(void *))method(object,16))(object):NULL;}
static void torrent_preview_highlight(void *out,void *controller,void **offer)
{
    original_preview_highlight(out,controller,offer);
    void *view=NULL,*raw=NULL;
    ((void (*)(void **,void *))method(controller,436))(&view,controller);
    if(!view)return;
    ((void (*)(void **,void *))method(view,652))(&raw,view);
    void *volatile pane=preview_real(raw);
    if(!pane || *(void **)pane!=FW_ADDRESS(0x4a28028))return;
    struct Text json={0},source={0},transport={0},id={0},url={0};unsigned number=0;
    int owned=offer && *offer && serialize_offer(&json,*offer) &&
        json_text(&source,&json,"sourceName") && matches(&source,"Download Torrent") &&
        json_text(&transport,&json,"transportType") && matches(&transport,"dod") &&
        json_text(&id,&json,"offerId") && offer_number(&id,&number) &&
        number>=0x60000000u && number<=0x6fffffffu;
    char details[160]={0};
    int counts=owned && preview_counts(&json,details,sizeof details);
    struct Text text={0};
    ((void (*)(struct Text *,const char *))FW_ADDRESS(0x3386e30))(&text,counts?details:"");
    void *unused=NULL,*bounds=FW_VALUE(0x4d8bea8);
    char address[2048]={0};
    int image_present=owned && json_text(&url,&json,"imageUrl") && url.length>7 && url.length<(int)sizeof address;
    int image_file=0,image_applied=0;
    if(image_present){memcpy(address,url.data,(size_t)url.length);address[url.length]=0;}
    else if(owned){image_file=preview_image_file(address,sizeof address,number);image_present=image_file;}
    if(image_present && bounds){
        if(!strncmp(address,"http://",7) || !strncmp(address,"https://",8)){
            double width,height;memcpy(&width,(char *)bounds+16,8);memcpy(&height,(char *)bounds+8,8);
            if(width>0 && width<=1000 && height>0 && height<=1000){
                struct Text name={0};void *volatile image=NULL;
                struct PreviewNullInt w={0,{0},(int)width},h={0,{0},(int)height};
                ((void (*)(struct Text *,const char *))FW_ADDRESS(0x3386e30))(&name,address);
                ((void (*)(void **,struct Text *,void *,void *))FW_ADDRESS(0x327dfcc))((void **)&image,&name,&w,&h);
                if(image){
                    ((void (*)(void **,void *,void **))FW_ADDRESS(0x2e4b19c))(&unused,(void *)pane,(void **)&image);
                    image_applied=1;
                }
            }
        }
    }
    void *caption=NULL;memcpy(&caption,(char *)pane+164,sizeof caption);
    if(!caption && counts && bounds){
        void *volatile rectangle=NULL;void *none=NULL,*format=FW_VALUE(0x4d75f10);
        double width,height,x,y;
        memcpy(&width,(char *)bounds+16,8);memcpy(&height,(char *)bounds+8,8);
        memcpy(&x,(char *)bounds+24,8);memcpy(&y,(char *)bounds+32,8);
        if(format && width>0 && width<=1000 && height>0 && height<=1000){
            ((void (*)(void **,void **,void **,void **,void **))FW_ADDRESS(0x3278ff8))((void **)&rectangle,&none,&none,&none,&none);
            if(rectangle){
                y+=height+12; height=80;
                memcpy((char *)rectangle+8,&height,8);memcpy((char *)rectangle+16,&width,8);
                memcpy((char *)rectangle+24,&x,8);memcpy((char *)rectangle+32,&y,8);
                ((void (*)(void **,void *,void **,int,void **,struct Text *,void **))FW_ADDRESS(0x2e4a1bc))(
                    &unused,(void *)pane,(void **)&rectangle,2,&format,&text,&none);
                memcpy(&caption,(char *)pane+164,sizeof caption);
            }
        }
    }
    if(caption){
        struct Text result={0};
        ((void (*)(struct Text *,void *,struct Text *))FW_ADDRESS(0x2e45b58))(&result,(void *)pane,&text);
    }
    if(owned)fprintf(stderr,"OPENTE3_TORRENT_PREVIEW image_present=%d image_file=%d image_applied=%d counts=%d caption_present=%d\n",
                     image_present,image_file,image_applied,counts,!!caption);
}

/* "Get this show" > "Watch now" normally lists our download-to-My-Shows
 * offer groups beside the streaming ones. ProgramMenuDelegate::addWatchNowMenu
 * (tcdui 0x30a41dc, vtable slot 284) adds each group with the original
 * MenuBuilder slot 180. While it runs, owned download rows are held back; they
 * are then added with the same builder calls under a sibling "Download" item,
 * directly below "Watch now". Row callbacks (btnWatchNow), highlight callback
 * (onWatchNowHighlight) and labels are the firmware's own. */
struct OfferRow {
    struct Text label;void *callback;void *argument;
    unsigned char first[2],second[2];void *icon;
};
struct OfferStash {void *builder;int count;struct OfferRow rows[64];};
typedef void (*OfferRowFn)(void *,void *,void **,struct Text *,void **,void **,
                           unsigned char *,unsigned char *,void **);
static void (*original_add_watch_now)(void *,void *,void **);
static OfferRowFn original_offer_row;
static struct OfferStash *volatile active_stash;
static void stash_offer_row(void *out,void *builder,void **parent,struct Text *label,void **callback,
                            void **argument,unsigned char *first,unsigned char *second,void **icon)
{
    struct OfferStash *stash=active_stash;
    if(stash && builder==stash->builder && stash->count<64 && argument && *argument &&
       label && callback && first && second && icon && owned_download(*argument)){
        struct OfferRow *row=&stash->rows[stash->count++];
        row->label=*label;row->callback=*callback;row->argument=*argument;row->icon=*icon;
        struct Text json={0},source={0};char version[160];
        if(serialize_offer(&json,*argument) && json_text(&source,&json,"sourceName") &&
           matches(&source,"Download Torrent") && version_label(*argument,version,sizeof version)){
            ((void (*)(struct Text *,const char *))FW_ADDRESS(0x3386e30))(&row->label,version);
        }else{
        /* Under "Download", "Download from <server>" is cut off; keep the server. */
        static const char prefix[]="Download from ";const int skip=(int)sizeof prefix-1;
        if(label->data && label->length>skip && label->length<=160 &&
           !memcmp(label->data,prefix,(size_t)skip)){
            char server[161];memcpy(server,label->data+skip,(size_t)(label->length-skip));
            server[label->length-skip]=0;
            struct Text shorter={0};
            ((void (*)(struct Text *,const char *))FW_ADDRESS(0x3386e30))(&shorter,server);
            if(shorter.data && shorter.length>0)row->label=shorter;
        }
        }
        memcpy(row->first,first,2);memcpy(row->second,second,2);
        return;
    }
    original_offer_row(out,builder,parent,label,callback,argument,first,second,icon);
}
static void add_legacy_watch_now_and_download(void *out,void *delegate,void **data)
{
    void *builder=NULL;
    if(delegate)((void (*)(void **,void *))method(delegate,156))(&builder,delegate);
    void **slot=builder?(void **)((char *)*(void **)builder+180):NULL;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!slot || active_stash || !page ||
       mprotect((void *)((uintptr_t)slot&~(page-1)),page,PROT_READ|PROT_WRITE)){
        original_add_watch_now(out,delegate,data);return;
    }
    /* Local: hxcpp scans this stack conservatively, keeping the held closures,
     * labels and offers alive until they are added below. */
    struct OfferStash stash;memset(&stash,0,sizeof stash);stash.builder=builder;
    OfferRowFn previous,ours=stash_offer_row;memcpy(&previous,slot,sizeof previous);
    original_offer_row=previous;memcpy(slot,&ours,sizeof ours);active_stash=&stash;
    original_add_watch_now(out,delegate,data);
    active_stash=NULL;memcpy(slot,&previous,sizeof previous);
    if(!stash.count)return;
    struct Text label={0};void *parent=NULL,*highlight=NULL;
    struct {unsigned char flag;unsigned char pad[3];int width;} options={0,{0,0,0},0};
    void *width=FW_VALUE(0x4acc140);
    if(width)memcpy(&options.width,width,sizeof options.width);
    ((void (*)(struct Text *,const char *))FW_ADDRESS(0x3386e30))(&label,"Download");
    ((void (*)(void **,void *))FW_ADDRESS(0x30a2160))(&highlight,delegate);
    ((void (*)(void **,void *,struct Text *,void *,void **))method(builder,160))(
        &parent,builder,&label,&options,&highlight);
    if(!parent){
        fprintf(stderr,"OPENTE3_DOWNLOAD_MENU parent_unavailable=1 rows=%d\n",stash.count);
        return;
    }
    for(int i=0;i<stash.count;i++){
        struct OfferRow *row=&stash.rows[i];unsigned char result[8];
        previous(result,builder,&parent,&row->label,&row->callback,&row->argument,
                 row->first,row->second,&row->icon);
    }
    fprintf(stderr,"OPENTE3_DOWNLOAD_MENU rows=%d\n",stash.count);
}
/* ProgramMenuDelegate's quick Watch now popup has a four-row budget. Torrent
 * releases belong in the original full Get From chooser, reached directly
 * from a stock Download action. Filter before the stock menu is constructed,
 * so a torrent-only title never creates an empty Watch now parent. The two
 * getters are IProgramMenuData's ready-to-watch and full offer arrays; keep
 * all other providers (including completed Jellyfin downloads) untouched. */
typedef void (*DataOffersFn)(void **,void *);
typedef void (*DataActionFn)(void *,void *,void **);
struct DataOfferFilter {
    void *data;int torrents;
    DataOffersFn ready,all;
};
static struct DataOfferFilter *volatile active_data_filter;
static void filtered_data_offers(void **out,void *data,int all)
{
    struct DataOfferFilter *filter=active_data_filter;
    DataOffersFn original=all?filter->all:filter->ready;
    original(out,data);
    if(data!=filter->data || !*out)return;
    int count=array_length(*out);
    if(count<0 || count>200)return;
    void *volatile selected=NULL;array_new((void **)&selected);
    for(int i=0;i<count;i++){
        void *offer=NULL;array_get(&offer,*out,i);
        int torrent=offer && torrent_download(offer);
        if(torrent==filter->torrents)array_push((void *)selected,&offer);
    }
    *out=(void *)selected;
}
static void filtered_ready_offers(void **out,void *data){filtered_data_offers(out,data,0);}
static void filtered_all_offers(void **out,void *data){filtered_data_offers(out,data,1);}
static int filter_data_action(DataActionFn action,void *out,void *delegate,void **data,int torrents)
{
    if(!data || !*data || active_data_filter)return 0;
    void **ready=(void **)((char *)*(void **)*data+164);
    void **all=(void **)((char *)*(void **)*data+224);
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(!page || mprotect((void *)((uintptr_t)ready&~(page-1)),page,PROT_READ|PROT_WRITE) ||
       mprotect((void *)((uintptr_t)all&~(page-1)),page,PROT_READ|PROT_WRITE))return 0;
    struct DataOfferFilter filter={*data,torrents,NULL,NULL};
    memcpy(&filter.ready,ready,sizeof filter.ready);memcpy(&filter.all,all,sizeof filter.all);
    DataOffersFn ready_hook=filtered_ready_offers,all_hook=filtered_all_offers;
    active_data_filter=&filter;
    memcpy(ready,&ready_hook,sizeof ready_hook);memcpy(all,&all_hook,sizeof all_hook);
    action(out,delegate,data);
    memcpy(ready,&filter.ready,sizeof filter.ready);memcpy(all,&filter.all,sizeof filter.all);
    active_data_filter=NULL;
    return 1;
}
static int torrent_offer_count(void **data)
{
    void *offers=NULL;if(!data || !*data)return 0;
    ((DataOffersFn)method(*data,224))(&offers,*data);
    int count=offers?array_length(offers):0,found=0;
    if(count<0 || count>200)return 0;
    for(int i=0;i<count;i++){
        void *offer=NULL;array_get(&offer,offers,i);
        if(offer && torrent_download(offer))found++;
    }
    return found;
}
/* hx::CreateMemberFunction1 creates the firmware-owned GC-traced closure.
 * Its argument is converted by the same IProgramMenuData cast used by the
 * original getFrom thunk (0x30a2e1c), then the original getFrom method retains
 * the native title, task lifecycle, screen, rows, icons and navigation. */
static void *download_choices_callback(void **out,void *delegate,void **argument)
{
    void *volatile data=NULL;void *unused=NULL;
    ((void (*)(void **,void **))FW_ADDRESS(0x3014ebc))((void **)&data,argument);
    if(data && torrent_offer_count((void **)&data))
        filter_data_action((DataActionFn)FW_ADDRESS(0x30a37e8),&unused,delegate,(void **)&data,1);
    *out=NULL;return out;
}
static void add_watch_now_and_download(void *out,void *delegate,void **data)
{
    int torrents=torrent_offer_count(data);
    if(!torrents){add_legacy_watch_now_and_download(out,delegate,data);return;}
    /* Never fall through to the torrent-bearing Watch now list on a failed
     * filter. The Download action below can still be offered safely. */
    filter_data_action(add_legacy_watch_now_and_download,out,delegate,data,0);
    void *builder=NULL;
    ((void (*)(void **,void *))method(delegate,156))(&builder,delegate);
    if(!builder)return;
    struct Text label={0},help={0};void *volatile callback=NULL,*volatile argument=NULL;
    void *submenu=NULL,*icon=NULL;unsigned char result[8]={0};
    ((void (*)(struct Text *,const char *))FW_ADDRESS(0x3386e30))(&label,"Download");
    ((void (*)(void **,void *,void *))FW_ADDRESS(0x33809b8))(
        (void **)&callback,delegate,(void *)download_choices_callback);
    ((void (*)(void **,void **))FW_ADDRESS(0x30a61f8))((void **)&argument,data);
    ((void (*)(void *,void *,struct Text *,void **,void **,void **,struct Text *,void **))method(builder,152))(
        result,builder,&label,(void **)&callback,(void **)&argument,&submenu,&help,&icon);
    fprintf(stderr,"OPENTE3_TORRENT_DOWNLOAD_MENU full_chooser=1 versions=%d\n",torrents);
}
static int route_owned(void *out,void *controller,void **offer)
{
    if(offer && *offer && owned_download(*offer)){
        void *volatile factory=NULL,*volatile task=NULL,*volatile download=NULL;
        void *kind=FW_VALUE(0x4d188c0),*trio=NULL,*unused=NULL;
        if(!kind)return 0;
        ((void (*)(void **,void *))FW_ADDRESS(0x2b25594))((void **)&factory,controller);
        if(!factory)return 0;
        ((void (*)(void **,void *,void **))method((void *)factory,156))((void **)&task,(void *)factory,&kind);
        if(!task)return 0;
        ((void (*)(void **,void **))FW_ADDRESS(0xa33a40))((void **)&download,(void **)&task);
        if(download){
            void *command=FW_VALUE(0x4d15fb4);
            ((void (*)(void **,void **))FW_ADDRESS(0x7c1350))(&trio,offer);
            ((void (*)(void **,void *,void **,void **))method((void *)download,196))(
                &unused,(void *)download,&command,&trio);
            /* Starting the native child here preserves Get From as its parent.
             * The outer Actions task is already running this utility child,
             * so its idle-state-only goBroadbandDownloadEpisode is inapplicable. */
            ((void (*)(void *,void *,void **))FW_ADDRESS(0x2b25770))(out,controller,(void **)&task);
            fprintf(stderr,"OPENTE3_LOCAL_DOWNLOAD native_task_started=1\n");
            return 1;
        }
        fprintf(stderr,"OPENTE3_LOCAL_DOWNLOAD native_task_unavailable=1\n");
    }
    return 0;
}
static void route_download(void *out,void *controller,void **offer)
{
    if(route_owned(out,controller,offer))return;
    original_download(out,controller,offer);
}
static void route_watch(void *out,void *controller,void **offer)
{
    if(route_owned(out,controller,offer))return;
    original_watch(out,controller,offer);
}
static void route_app_start(void *out,void *controller)
{
    /* Watch-now's partner popup starts AppLaunch directly, before the Get
     * From utility callbacks above. Keep the original child-task lifecycle,
     * but use its stock local download task for our explicit DOD offers. */
    void *model=controller?((void **)controller)[17]:NULL;
    if(model){
        void *command=NULL,*offer=NULL;
        ((void (*)(void **,void *))method(model,156))(&command,model);
        if(command && (command==FW_VALUE(0x4d4abe8) || command==FW_VALUE(0x4d4abec))){
            ((void (*)(void **,void *))method(model,172))(&offer,model);
            if(route_owned(out,controller,&offer))return;
        }
    }
    original_app_start(out,controller);
}
#ifndef OPENTE3_DOWNLOAD_ROUTE_TEST
__attribute__((constructor)) static void install_local_download_route(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore9applaunch18AppLaunchModel_obj5__newEN2hx9ObjectPtrINS0_4core4trio7mindrpc12IContext_objEEE")!=0x1fbfbf8 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4iris9framework18TaskController_obj24get_parentTaskControllerEv")!=0x2b243e0 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4iris9framework18TaskController_obj12startSubTaskEN2hx9ObjectPtrINS2_19ITaskController_objEEE")!=0x2b25770 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core4trio14TrioObject_obj9serializeEN2hx9ObjectPtrINS2_15ITrioObject_objEEEi")!=0x251d848 ||
       *(uintptr_t *)0x49072b4!=0x2130fec || *(uintptr_t *)0x49072bc!=0x21318b8 ||
       *(uintptr_t *)0x48e5448!=0x1fb9504 || *(uintptr_t *)0x4902604!=0x20fff90)return;
    original_download=(void *)0x2130fec;original_watch=(void *)0x21318b8;
    original_app_start=(void *)0x1fb9504;
    original_version_rows=(void *)0x20fff90;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    if(mprotect((void *)(0x49072b4&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    if(mprotect((void *)(0x48e5448&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    if(mprotect((void *)(0x4902604&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    *(uintptr_t *)0x49072b4=(uintptr_t)route_download;
    *(uintptr_t *)0x49072bc=(uintptr_t)route_watch;
    *(uintptr_t *)0x48e5448=(uintptr_t)route_app_start;
    *(uintptr_t *)0x4902604=(uintptr_t)version_rows;
    int download_menu=0;
    /* ProgramMenuDelegate vtable 0x4a527b0: slot 284 addWatchNowMenu. */
    if(*(uintptr_t *)(0x4a527b0+284)==0x30a41dc && *(uintptr_t *)(0x4a527b0+288)==0x30a3924 &&
       !mprotect((void *)((0x4a527b0+284)&~(page-1)),page,PROT_READ|PROT_WRITE)){
        original_add_watch_now=(void *)0x30a41dc;
        *(uintptr_t *)(0x4a527b0+284)=(uintptr_t)add_watch_now_and_download;
        download_menu=1;
    }
    int named_rows=0;
    /* VodOfferMenuDelegate: getVodNameForOffer, getPartnerDisplayNameForOffer. */
    if(*(uintptr_t *)0x4a42004==0x2fcfbe4 && *(uintptr_t *)0x4a42008==0x2fcecb8 &&
       !mprotect((void *)(0x4a42004&~(page-1)),page,PROT_READ|PROT_WRITE)){
        original_vod_name=(OfferNameFn)0x2fcfbe4;original_offer_name=(OfferNameFn)0x2fcecb8;
        *(uintptr_t *)0x4a42004=(uintptr_t)vod_name;*(uintptr_t *)0x4a42008=(uintptr_t)offer_name;
        named_rows=1;
    }
    int torrent_preview=0;
    if(*(uintptr_t *)(0x4902460+488)==0x20fe1bc &&
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo4core6locale14ImageAsset_obj5__newE6StringN2hx4NullIiEES7_")==0x327dfcc &&
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN6openfl4geom13Rectangle_obj5__newE7DynamicS2_S2_S2_")==0x3278ff8 &&
       !mprotect((void *)((0x4902460+488)&~(page-1)),page,PROT_READ|PROT_WRITE)){
        original_preview_highlight=(void *)0x20fe1bc;
        *(uintptr_t *)(0x4902460+488)=(uintptr_t)torrent_preview_highlight;
        torrent_preview=1;
    }
    fprintf(stderr,"OPENTE3_LOCAL_DOWNLOAD installed=1 quick_menu=1 version_rows=1 download_menu=%d named_rows=%d torrent_preview=%d\n",download_menu,named_rows,torrent_preview);
}
#endif
