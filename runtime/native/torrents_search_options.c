/* One original CheckboxTextButtonView in the original Search Options overlay.
 * Reuse the stock button, checkbox assets, layout, focus and commit/cancel.
 * Checked data slots only; no executable instructions or renderer change. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <netinet/in.h>
#include <unistd.h>

struct SearchText {int length;const char *data;};
#ifndef FW_ADDRESS
#define FW_ADDRESS(address) ((void *)(uintptr_t)(address))
#endif
static void (*original_search_post)(void *,void *);
static void (*original_search_open)(void *,void *,void **);
static void (*original_search_commit)(void **,void *);
static void (*original_button_view)(void **,void *,struct SearchText *,void *,void **);
static void (*original_checkbox_new)(void **,void **,void **);
static void *checkbox,*checkbox_button,*commit_button,*checkbox_group,*spinner;
static void *search_model;
static int making_checkbox,opened,chosen,roots;
extern int opente3_control_request(const char *path);

static uintptr_t smethod(void *object,unsigned offset)
{
    uintptr_t result;
    memcpy(&result,(void *)(*(uintptr_t *)object+offset),sizeof result);
    return result;
}
static void *sreal(void *object)
{return object?((void *(*)(void *))smethod(object,16))(object):NULL;}
static void root_search_controls(void)
{
    if(roots)return;
    void (*add)(void **)=(void *)0x333ca34;
    add(&checkbox);add(&checkbox_button);add(&commit_button);add(&checkbox_group);add(&spinner);add(&search_model);roots=1;
}
static int search_enabled(void)
{
    int fd=socket(AF_INET,SOCK_STREAM,0);if(fd<0)return 0;
    struct timeval timeout={3,0};
    setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof timeout);
    setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof timeout);
    struct sockaddr_in host;memset(&host,0,sizeof host);
    host.sin_family=AF_INET;host.sin_port=htons(11408);host.sin_addr.s_addr=htonl(0x0a000202);
    int enabled=0;
    if(!connect(fd,(struct sockaddr *)&host,sizeof host)){
        static const char request[]="GET /control/opente3/torrents-search-state HTTP/1.0\r\n\r\n";
        if(send(fd,request,sizeof request-1,0)==(ssize_t)(sizeof request-1)){
            char reply[4096];size_t used=0;ssize_t count;
            while(used<sizeof reply-1 && (count=recv(fd,reply+used,sizeof reply-1-used,0))>0)used+=(size_t)count;
            reply[used]=0;
            if(!strncmp(reply,"HTTP/1.0 200",12) || !strncmp(reply,"HTTP/1.1 200",12)){
                char *body=strstr(reply,"\r\n\r\n"),*value=body?strstr(body,"\"enabled\""):NULL;
                if(value && (value=strchr(value,':'))){
                    value++;while(*value==' ' || *value=='\t' || *value=='\r' || *value=='\n')value++;
                    enabled=!strncmp(value,"true",4);
                }
            }
        }
    }
    close(fd);return enabled;
}
static void draw_checkbox(void)
{
    if(!checkbox || *(uintptr_t *)checkbox!=0x49eb0a0)return;
    void *unused=NULL;
    ((void (*)(void **,void *))(chosen?0x2925678:0x2925638))(&unused,checkbox);
}
static void capture_checkbox(void **out,void **text,void **widget)
{
    original_checkbox_new(out,text,widget);
    if(making_checkbox && widget)checkbox=sreal(*widget);
}
static void checkbox_view(void **out,void *self,struct SearchText *label,void *width,void **format)
{
    if(!making_checkbox || !label || label->length!=16 || !label->data ||
       memcmp(label->data,"Include Torrents",16)){
        original_button_view(out,self,label,width,format);return;
    }
    struct {unsigned char null,value;} with_box={0,1};void *none=NULL;
    ((void (*)(void **,struct SearchText *,void *,void *,void **,void **))0x28cfb90)(
        out,label,&with_box,width,format,&none);
}
static void append_search_checkbox(void *out,void *view)
{
    root_search_controls();checkbox=checkbox_button=commit_button=checkbox_group=spinner=search_model=NULL;
    original_search_post(out,view);
    opened=chosen=search_enabled();
    struct SearchText label,yes,no;
    void *volatile control=NULL,*volatile values=NULL;
    void *unused=NULL,*none=NULL,*focus=NULL;
    void (*text)(struct SearchText *,const char *)=(void *)0x3386e30;
    text(&label,"Include Torrents:");text(&yes,"Yes");text(&no,"No");
    ((void (*)(void **,int,int))0x6b2f94)((void **)&values,0,0);
    ((void *(*)(void **,struct SearchText *))0x708ea8)((void **)&values,&yes);
    ((void *(*)(void **,struct SearchText *))0x708ea8)((void **)&values,&no);
    ((void (*)(void **,void *,struct SearchText *,void **))0x2ab8c68)((void **)&control,view,&label,&none);
    ((void (*)(void **,void *,void **,void **))smethod((void *)control,560))(&unused,(void *)control,(void **)&values,&none);
    ((void (*)(void *,int))smethod((void *)control,528))((void *)control,!opened);
    spinner=(void *)control;
    void *holder=sreal(((void **)view)[57]);
    if(holder)commit_button=sreal(((void **)holder)[1]);
    /* Match the original spoken/focus group used by stock overlay buttons. */
    ((void (*)(void **))0xc97b50)(&checkbox_group);
    void *source=(void *)control;
    ((void (*)(void **,void **))0xe0730c)(&focus,&source);
    if(checkbox_group && focus){
        ((void (*)(void **,void *,void **))smethod(checkbox_group,152))(&unused,checkbox_group,&focus);
        ((void (*)(void **,void *))smethod(checkbox_group,156))(&unused,checkbox_group);
    }
    fprintf(stderr,"OPENTE3_TORRENTS_SEARCH_OPTION shown=%d ready=%d\n",chosen,spinner && commit_button);
}
/* Both the native A action and SELECT reach this model's commitAndGoBack.
 * A closes the view before calling the model, so retain the rooted controls
 * until this shared commit or the next overlay replaces them. Cancel never
 * calls commitAndGoBack and therefore never persists the temporary choice. */
static void capture_search_model(void *out,void *controller,void **arguments)
{
    original_search_open(out,controller,arguments);
    if(controller && *(uintptr_t *)controller==(uintptr_t)FW_ADDRESS(0x4764f00) && spinner){
        void *model=NULL;
        ((void (*)(void **,void *))smethod(controller,456))(&model,controller);
        model=sreal(model);
        if(model && *(uintptr_t *)model==(uintptr_t)FW_ADDRESS(0x47648b8))search_model=model;
    }
}
static void commit_search_options(void **out,void *model)
{
    if(model==search_model && model &&
       *(uintptr_t *)model==(uintptr_t)FW_ADDRESS(0x47648b8) && spinner){
        int selected=((int (*)(void *))smethod(spinner,524))(spinner);
        if((selected==0 || selected==1) && (selected==0)!=opened){
            if(!opente3_control_request("/control/opente3/torrents-search-toggle")){
                if(out)*out=NULL;
                return;
            }
            opened=selected==0;fprintf(stderr,"OPENTE3_TORRENTS_SEARCH_OPTION saved=%d\n",opened);
        }
        spinner=commit_button=search_model=NULL;
    }
    original_search_commit(out,model);
}
/* Keep the common Button adapter ABI. Persistence belongs to the proven
 * model commit boundary rather than one particular activation route. */
__attribute__((visibility("hidden"))) int opentivo_torrents_search_button(void *button)
{
    (void)button;
    return 0;
}
#ifndef OPENTE3_SEARCH_OPTIONS_TEST
__attribute__((constructor)) static void install_torrents_search_options(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore6search28SearchOptionsOverlayView_obj5__newEN2hx9ObjectPtrINS4_9ArrayBaseEEENS4_4NullIbEE")!=0xf2bbe4 ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6applib7widgets21ButtonViewFactory_obj28createCheckboxTextButtonViewE6StringN2hx4NullIbEENS6_IiEENS5_9ObjectPtrINS1_4util19NamedTextFormat_objEEENS9_INS2_19ICheckboxWidget_objEEE")!=0x28cfb90)return;
    uintptr_t slots[]={0x4762f64,0x4764fb0,0x4764990};
    uintptr_t originals[]={0xf2c188,0xf401e0,0xf3c168};
    for(unsigned i=0;i<3;i++)if(*(uintptr_t *)slots[i]!=originals[i])return;
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    for(unsigned i=0;i<3;i++)if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
    original_search_post=(void *)originals[0];
    original_search_open=(void *)originals[1];
    original_search_commit=(void *)originals[2];
    *(uintptr_t *)slots[0]=(uintptr_t)append_search_checkbox;
    *(uintptr_t *)slots[1]=(uintptr_t)capture_search_model;
    *(uintptr_t *)slots[2]=(uintptr_t)commit_search_options;
    fprintf(stderr,"OPENTE3_TORRENTS_SEARCH_CHECKBOX installed=1\n");
}
#endif
