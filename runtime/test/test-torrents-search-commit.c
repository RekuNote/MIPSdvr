/* Production shared commit route against local native-service fixtures. */
#define _GNU_SOURCE
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static void *test_address(uintptr_t address);
#define FW_ADDRESS(address) test_address(address)
#define OPENTE3_SEARCH_OPTIONS_TEST 1
#ifndef OPENTE3_SEARCH_OPTIONS_SOURCE
#define OPENTE3_SEARCH_OPTIONS_SOURCE "../native/torrents_search_options.c"
#endif
#include OPENTE3_SEARCH_OPTIONS_SOURCE

static unsigned char model_table[320],controller_table[480],spinner_table[540],interface_table[32];
static uintptr_t model,other_model,controller,spin,model_interface;
static int selected,host_preference,requests,stock_commits,stock_opens,request_ok,phase;
static void pointer(void *where,void *value){memcpy(where,&value,sizeof value);}
static int selected_index(void *self){assert(self==&spin);return selected;}
static void *real_model(void *self){assert(self==&model_interface);return &model;}
static void controller_model(void **out,void *self){assert(self==&controller);*out=&model_interface;}
static void stock_open(void *out,void *self,void **arguments)
{(void)out;(void)arguments;assert(self==&controller);stock_opens++;phase=1;}
static void stock_commit(void **out,void *self)
{assert(self==&model || self==&other_model);stock_commits++;phase=2;if(out)*out=self;}
int opente3_control_request(const char *path)
{
    assert(!strcmp(path,"/control/opente3/torrents-search-toggle"));
    assert(stock_commits==0);requests++;
    if(request_ok)host_preference=!host_preference;
    return request_ok;
}
static void *test_address(uintptr_t address)
{
    if(address==0x47648b8)return model_table;
    if(address==0x4764f00)return controller_table;
    assert(!"Unexpected new firmware address");return NULL;
}
static void setup(int preference,int choice)
{
    memset(model_table,0,sizeof model_table);memset(controller_table,0,sizeof controller_table);
    memset(spinner_table,0,sizeof spinner_table);memset(interface_table,0,sizeof interface_table);
    pointer(&model,model_table);pointer(&other_model,model_table);pointer(&controller,controller_table);
    pointer(&spin,spinner_table);pointer(&model_interface,interface_table);
    pointer(controller_table+456,(void *)controller_model);pointer(interface_table+16,(void *)real_model);
    pointer(spinner_table+524,(void *)selected_index);
    original_search_open=stock_open;original_search_commit=stock_commit;
    selected=choice;host_preference=opened=preference;requests=stock_commits=stock_opens=phase=0;request_ok=1;
    spinner=&spin;commit_button=(void *)0x55;search_model=NULL;
    capture_search_model(NULL,&controller,NULL);
    assert(stock_opens==1 && phase==1 && search_model==&model);
}
int main(void)
{
    void *out=NULL;
    /* A's native callback reaches the shared model without Button activation. */
    setup(0,0);commit_search_options(&out,&model);
    assert(host_preference==1 && requests==1 && stock_commits==1 && out==&model);
    assert(!spinner && !search_model && !commit_button);
    /* SELECT's common Button callback must not double-toggle the preference. */
    setup(1,1);assert(!opentivo_torrents_search_button(commit_button));
    assert(requests==0);commit_search_options(&out,&model);
    assert(host_preference==0 && requests==1 && stock_commits==1);
    /* Cancel invokes no model commit; reopening discards the temporary choice. */
    setup(0,0);assert(!opentivo_torrents_search_button((void *)0x66));
    assert(host_preference==0 && !requests && !stock_commits);
    setup(0,1);commit_search_options(&out,&model);
    assert(host_preference==0 && !requests && stock_commits==1);
    /* A different instance of the same class cannot persist this overlay. */
    setup(0,0);commit_search_options(&out,&other_model);
    assert(host_preference==0 && !requests && stock_commits==1 && search_model==&model);
    /* A failed host commit does not run the native search with unsaved options. */
    setup(0,0);request_ok=0;out=&model;commit_search_options(&out,&model);
    assert(!out && requests==1 && !stock_commits && host_preference==0 && spinner==&spin);
    setup(0,-1);commit_search_options(&out,&model);
    assert(!requests && stock_commits==1 && host_preference==0);
    puts("TORRENTS_SEARCH_SHARED_COMMIT_PASS");return 0;
}
