/* Exercise the production owned-offer parser and task dispatch, substituting
 * only addresses of firmware services that cannot run on this host. */
#define _GNU_SOURCE
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static void *test_address(uintptr_t address);
#define FW_ADDRESS(address) test_address(address)
#define OPENTE3_DOWNLOAD_ROUTE_TEST 1
#ifndef OPENTE3_DOWNLOAD_ROUTE_SOURCE
#define OPENTE3_DOWNLOAD_ROUTE_SOURCE "download_route.c"
#endif
#include OPENTE3_DOWNLOAD_ROUTE_SOURCE
static unsigned char model_methods[256],factory_methods[256],download_methods[256];
static void *model[1]={model_methods},*factory[1]={factory_methods};
static void *download[1]={download_methods},*controller[24];
static int kind_value,download_command_value,watch_command_value,submit_command_value;
static void *kind=&kind_value,*download_command=&download_command_value;
static void *watch_command=&watch_command_value,*submit_command=&submit_command_value;
static void *active_command,*active_offer;
static int started,submitted,delegated,serialized,fail_factory,fail_task,fail_cast;
struct FakeArray {void *table;int count;void *values[200];};
struct FakeRow {void *table;struct Text text;void *offer;};
static void *allocations[2000];static int allocation_count,group_calls;
static void *allocate(size_t size)
{void *p=calloc(1,size);assert(p && allocation_count<2000);allocations[allocation_count++]=p;return p;}
static void new_array(void **out,int size,int reserve)
{assert(size==0 && reserve==0);*out=allocate(sizeof(struct FakeArray));}
static void get_array(void **out,void *value,int index)
{struct FakeArray *a=value;assert(index>=0 && index<a->count);*out=a->values[index];}
static void push_array(void *value,void **element)
{struct FakeArray *a=value;assert(a->count<200);a->values[a->count++]=*element;}
static void make_text(struct Text *out,const char *value)
{out->length=(int)strlen(value);char *p=allocate(out->length+1);memcpy(p,value,out->length+1);out->data=p;}
static void join_text(struct Text *out,const struct Text *a,const struct Text *b)
{char *p=allocate(a->length+b->length+1);memcpy(p,a->data,a->length);memcpy(p+a->length,b->data,b->length);out->length=a->length+b->length;out->data=p;}
static void stock_version_rows(void **out,void *self,void **offers)
{
    assert(self==controller);group_calls++;struct FakeArray *a=*offers;
    new_array(out,0,0);
    if(!a || !a->count)return;
    /* Model the original same-provider grouping. A singleton keeps its exact
     * action payload, while a multi-offer call would collapse the versions. */
    struct FakeRow *row=allocate(sizeof *row);row->table=(void *)0x4902828;
    make_text(&row->text,"Jellyfin (US)");row->offer=a->values[0];
    void *object=row;push_array(*out,&object);
}
static void put_method(void *table,unsigned offset,void *fn)
{memcpy((char *)table+offset,&fn,sizeof fn);}
static void get_command(void **out,void *self)
{assert(self==model);*out=active_command;}
static void get_offer(void **out,void *self)
{assert(self==model);*out=active_offer;}
static void as_trio(void **out,void **object)
{*out=*object;}
static void serialize(struct Text *out,void **object,int flags)
{assert(flags==0);serialized++;out->data=*object;out->length=(int)strlen(out->data);}
static void get_factory(void **out,void *self)
{assert(self==controller);*out=fail_factory?NULL:factory;}
static void create_task(void **out,void *self,void **type)
{assert(self==factory && *type==kind);*out=fail_task?NULL:download;}
static void as_download(void **out,void **task)
{assert(*task==download);*out=fail_cast?NULL:download;}
static void submit(void **out,void *self,void **command,void **trio)
{assert(self==download && *command==submit_command && *trio==active_offer);submitted++;*out=NULL;}
static void start(void *out,void *self,void **task)
{assert(self==controller && *task==download);started++;*(void **)out=download;}
static void fallback_app(void *out,void *self)
{assert(self==controller || !self);delegated++;*(void **)out=NULL;}
static void fallback_offer(void *out,void *self,void **offer)
{assert(self==controller && offer);delegated++;*(void **)out=NULL;}
/* Download submenu: a fake MenuBuilder and ProgramMenuDelegate. */
static unsigned char builder_methods[256],delegate_methods[512];
static void *builder[1]={builder_methods},*delegate[1]={delegate_methods};
static int width_value=420;static void *width_pointer=&width_value;
static int highlight_value,parent_value,callback_value,icon_value;
struct MenuRow {void *parent;char label[64];void *callback,*argument,*icon;unsigned char first[2],second[2];};
static struct MenuRow menu[16];static int menu_count,parents,parent_width;static char parent_label[32];
static const void *watch_rows[3];static int watch_row_count;
static void get_builder(void **out,void *self){assert(self==delegate);*out=builder;}
static void make_highlight(void **out,void *self){assert(self==delegate);*out=&highlight_value;}
static void offer_row(void *out,void *self,void **parent,struct Text *label,void **callback,void **argument,
                      unsigned char *first,unsigned char *second,void **icon)
{
    assert(out && self==builder && menu_count<16);struct MenuRow *row=&menu[menu_count++];
    row->parent=*parent;snprintf(row->label,sizeof row->label,"%.*s",label->length,label->data);
    row->callback=*callback;row->argument=*argument;row->icon=*icon;
    memcpy(row->first,first,2);memcpy(row->second,second,2);
}
static void make_parent(void **out,void *self,struct Text *label,void *options,void **highlight)
{
    assert(self==builder && *highlight==&highlight_value);parents++;
    snprintf(parent_label,sizeof parent_label,"%.*s",label->length,label->data);
    struct {unsigned char flag;unsigned char pad[3];int width;} *o=options;assert(o->flag==0);parent_width=o->width;
    *out=&parent_value;
}
static void stock_watch_now(void *out,void *self,void **data)
{
    assert(self==delegate && data);
    OfferRowFn add;memcpy(&add,builder_methods+180,sizeof add);
    static int watch_parent;struct Text label;unsigned char first[2]={0,0},second[2]={0,1};
    for(int i=0;i<watch_row_count;i++){
        void *callback=&callback_value,*argument=(void *)watch_rows[i],*icon=&icon_value,*parent=&watch_parent;
        make_text(&label,i==1?"Download from Jellyfin (US)":"Jellyfin (US)");
        unsigned char result[8];add(result,builder,&parent,&label,&callback,&argument,first,second,&icon);
    }
    (void)out;
}
static void *provider_name(struct Text *out,void *self,void **offer)
{(void)self;(void)offer;out->length=8;out->data="Provider";return out;}
static void *test_address(uintptr_t address)
{
    switch(address){
    case 0x7c1350:return (void *)as_trio;
    case 0x251d848:return (void *)serialize;
    case 0x2b25594:return (void *)get_factory;
    case 0xa33a40:return (void *)as_download;
    case 0x2b25770:return (void *)start;
    case 0x4d188c0:return &kind;
    case 0x4d15fb4:return &submit_command;
    case 0x4d4abe8:return &download_command;
    case 0x4d4abec:return &watch_command;
    case 0x6a49fc:return (void *)get_array;
    case 0x6a5bb0:return (void *)new_array;
    case 0x6a5138:return (void *)push_array;
    case 0x3386e30:return (void *)make_text;
    case 0x3386918:return (void *)join_text;
    case 0x4902828:return (void *)address;
    case 0x30a2160:return (void *)make_highlight;
    case 0x4acc140:return &width_pointer;
    default:assert(!"Unknown firmware address");return NULL;
    }
}
static const char owned[]="{\"type\":\"offer\",\"offerId\":\"tivo:of.1879048192\",\"sourceName\":\"Download to My Shows\",\"transportType\":\"dod\"}";
static void reset(void)
{
    memset(controller,0,sizeof controller);controller[17]=model;
    active_command=download_command;active_offer=(void *)owned;
    started=submitted=delegated=serialized=0;
    fail_factory=fail_task=fail_cast=0;kind=&kind_value;
}
static void quick(int success)
{
    void *out=(void *)1;route_app_start(&out,controller);
    assert(started==success && submitted==success && delegated==!success);
    assert(out==(success?(void *)download:NULL));
}
int main(void)
{
    put_method(model_methods,156,(void *)get_command);
    put_method(model_methods,172,(void *)get_offer);
    put_method(factory_methods,156,(void *)create_task);
    put_method(download_methods,196,(void *)submit);
    original_app_start=fallback_app;
    original_download=original_watch=fallback_offer;
    original_version_rows=stock_version_rows;
    reset();quick(1);
    reset();active_command=watch_command;quick(1);
    reset();active_command=&kind_value;quick(0);assert(serialized==0);
    reset();active_offer=NULL;quick(0);
    reset();controller[17]=NULL;quick(0);
    reset();kind=NULL;quick(0);
    reset();fail_factory=1;quick(0);
    reset();fail_task=1;quick(0);
    reset();fail_cast=1;quick(0);
    const char *foreign[]={
        "{\"offerId\":\"tivo:of.1879048192\",\"sourceName\":\"Download to My Shows\",\"transportType\":\"ipVod\"}",
        "{\"offerId\":\"tivo:of.1879048191\",\"sourceName\":\"Download to My Shows\",\"transportType\":\"dod\"}",
        "{\"offerId\":\"tivo:of.2147483648\",\"sourceName\":\"Download to My Shows\",\"transportType\":\"dod\"}",
        "{\"offerId\":\"tivo:of.1879048192x\",\"sourceName\":\"Download to My Shows\",\"transportType\":\"dod\"}",
        "{\"offerId\":\"tivo:of.1879048192\",\"sourceName\":\"Other provider\",\"transportType\":\"dod\"}",
        "{\"offerId\":\"tivo:of.1879048192\",\"nested\":{\"sourceName\":\"Download to My Shows\"},\"transportType\":\"dod\"}",
        "{\"offerId\":\"tivo:of.1879048192\",\"sourceName\":\"Download to My Show\\u0073\",\"transportType\":\"dod\"}"
    };
    for(unsigned i=0;i<sizeof foreign/sizeof *foreign;i++){
        reset();active_offer=(void *)foreign[i];quick(0);
    }
    reset();void *out=NULL;route_download(&out,controller,&active_offer);
    assert(started==1 && submitted==1 && delegated==0 && out==download);
    reset();route_watch(&out,controller,&active_offer);
    assert(started==1 && submitted==1 && delegated==0 && out==download);
    reset();active_offer=(void *)foreign[0];route_download(&out,controller,&active_offer);
    assert(started==0 && submitted==0 && delegated==1);
    const char *versions[]={
      "{\"offerId\":\"tivo:of.536870912\",\"transportType\":\"ipVod\",\"subtitle\":\"Version: 1080p / TS / 3.5 GB\"}",
      "{\"offerId\":\"tivo:of.1879048192\",\"sourceName\":\"Download to My Shows\",\"transportType\":\"dod\",\"subtitle\":\"Version: Blu-ray ISO / 40.5 GB\"}"
    };
    char label[160];
    assert(version_label((void *)versions[0],label,sizeof label) && !strcmp(label,"1080p / TS / 3.5 GB"));
    assert(version_label((void *)versions[1],label,sizeof label) && !strcmp(label,"Blu-ray ISO / 40.5 GB"));
    assert(!version_label((void *)foreign[0],label,sizeof label));
    assert(!version_label((void *)"{\"offerId\":\"tivo:of.536870911\",\"transportType\":\"ipVod\",\"subtitle\":\"Version: TS\"}",label,sizeof label));
    assert(!version_label((void *)versions[0],label,4));
    void *offers=NULL,*rows=NULL;new_array(&offers,0,0);
    void *first=(void *)versions[0],*second=(void *)versions[1];
    push_array(offers,&first);push_array(offers,&second);group_calls=0;
    version_rows(&rows,controller,&offers);
    struct FakeArray *result=rows;assert(result->count==2 && group_calls==2);
    struct FakeRow *r0=result->values[0],*r1=result->values[1];
    assert(r0->offer==first && r1->offer==second);
    assert(!strcmp(r0->text.data,"Jellyfin (US) - 1080p / TS / 3.5 GB"));
    assert(!strcmp(r1->text.data,"Download Blu-ray ISO / 40.5 GB"));
    ((struct FakeArray *)offers)->values[1]=(void *)foreign[0];group_calls=0;
    version_rows(&rows,controller,&offers);assert(group_calls==1 && ((struct FakeArray *)rows)->count==1);
    offers=NULL;group_calls=0;version_rows(&rows,controller,&offers);assert(group_calls==1);
    /* Download moves out of Watch now into its own sibling item. */
    put_method(delegate_methods,156,(void *)get_builder);
    put_method(builder_methods,160,(void *)make_parent);
    put_method(builder_methods,180,(void *)offer_row);
    original_add_watch_now=stock_watch_now;
    watch_rows[0]=versions[0];watch_rows[1]=owned;watch_rows[2]=foreign[0];watch_row_count=3;
    void *data=&kind_value,*unused=NULL;menu_count=parents=0;
    add_watch_now_and_download(&unused,delegate,&data);
    assert(menu_count==3 && parents==1 && !strcmp(parent_label,"Download") && parent_width==420);
    assert(menu[0].argument==versions[0] && menu[1].argument==foreign[0] && menu[0].parent==menu[1].parent);
    assert(menu[2].argument==owned && menu[2].parent==&parent_value);
    assert(!strcmp(menu[2].label,"Jellyfin (US)") && menu[2].callback==&callback_value);
    assert(menu[2].icon==&icon_value && menu[2].second[1]==1 && !active_stash);
    OfferRowFn restored;memcpy(&restored,builder_methods+180,sizeof restored);assert(restored==offer_row);
    /* No owned download: Watch now is unchanged and no extra item appears. */
    watch_rows[1]=versions[0];menu_count=parents=0;
    add_watch_now_and_download(&unused,delegate,&data);assert(menu_count==3 && parents==0);
    for(int i=0;i<allocation_count;i++)free(allocations[i]);
    static const char *const names[][2]={
      {"1h 42m / Blu-ray / 40.5 GB / 1080p / DTS 8 ch","1h 42m Blu-ray 40.5 GB"},
      {"24m / TS / 3.5 GB / on Server (UK) / 1080p","24m TS 3.5 GB on Server (UK)"},
      {"Directors Cut / 1h 30m / MKV / 700.0 MB","Directors Cut 1h 30m MKV 700.0 MB"},
      {"TS / 12 B / MP3","TS 12 B"},{"MKV","MKV"}};
    char text[160];
    for(size_t i=0;i<sizeof names/sizeof *names;i++)assert(row_label(names[i][0],text,sizeof text) && !strcmp(text,names[i][1]));
    assert(!row_label(names[0][0],text,12) && !row_label("",text,sizeof text));
    original_offer_name=original_vod_name=provider_name;
    struct Text name={0};void *offer=(void *)versions[0];
    assert(offer_name(&name,delegate,&offer)==&name && !strcmp(name.data,"1080p TS 3.5 GB"));
    assert(vod_name(&name,delegate,&offer)==&name && !strcmp(name.data,"1080p TS 3.5 GB"));
    offer=(void *)foreign[0];assert(offer_name(&name,delegate,&offer)==&name && !strcmp(name.data,"Provider"));
    offer=NULL;assert(offer_name(&name,delegate,&offer)==&name && !strcmp(name.data,"Provider"));
    puts("PASS: 48 production download dispatch, ownership, version identity and label cases");
    return 0;
}
