/* Exercise the production scoped getter with original firmware services
 * represented by local stubs; no device, network, or runtime is opened. */
#define _GNU_SOURCE
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static void *test_address(uintptr_t address);
#define FW_ADDRESS(address) test_address(address)
#define OPENTE3_TORRENT_LIST_TEST 1
#ifndef OPENTE3_TORRENT_LIST_SOURCE
#define OPENTE3_TORRENT_LIST_SOURCE "../native/torrents_browse_list.c"
#endif
#include OPENTE3_TORRENT_LIST_SOURCE

static char model[104],text_enum[32];
static int model_table,enum_table,ordinary_type,wrong_table;
static void *enum_slot;
static const char *current_json;
static int original_calls,serialize_calls,get_mix_calls,fail_cast,phase;
static char controller[16],main_iface[16],middle_iface[16],middle_table[32];
static int controller_table,main_table,preview_calls,main_calls,preview_result;
static void *main_reference,*middle_reference,*model_reference;
static char analyzer[16],args_iface[16],args_table[164],mapping_object[40],fields_object[16],fields_table[168];
static int analyzer_table,original_pane,mix_pane,child_mix;
static int fallback_calls,mix_pane_calls,no_args,no_selected,no_mapping,no_child,no_mix,no_pane;
static char text_model[24];static int text_model_table,text_calls,text_result;
static int stock_show_text(void *model)
{assert(!model || model==text_model);text_calls++;return text_result;}
static void get_arguments(void **out,void *model)
{assert(model==text_model);*out=torrent_list_pointer(model,8);}
static void stock_pane(void **out,void *self,void **arguments)
{(void)self;(void)arguments;fallback_calls++;if(out)*out=&original_pane;}
static void as_arguments(void **out,void **arguments)
{assert(arguments && *arguments==args_iface);*out=no_args?NULL:args_iface;}
static void selected_object(void **out,void *self)
{assert(self==args_iface);phase=2;*out=no_selected?NULL:(void *)current_json;}
static void as_mapping(void **out,void **selected)
{assert(phase==4 && *selected==current_json);*out=no_mapping?NULL:mapping_object;}
static void mapping_field(void **out,void *self,int field)
{assert(self==fields_object && field==475);*out=no_child?NULL:&child_mix;}
static void as_mix(void **out,void **child)
{assert(*child==&child_mix);*out=no_mix?NULL:&child_mix;}
static void create_mix_pane(void **out,void *self,void **mix,void **args)
{assert(self==analyzer && *mix==&child_mix && *args==args_iface);mix_pane_calls++;*out=no_pane?NULL:&mix_pane;}
static int stock_preview(void *self,void **highlight)
{assert(!self || self==controller);(void)highlight;preview_calls++;phase=1;return preview_result;}
static void get_main(void **out,void *self)
{assert(self==controller && phase==1);main_calls++;*out=main_reference;}
static void get_middle(void **out,void *self)
{assert(self==main_iface && phase==1);*out=middle_reference;}
static void *real_model(void *self)
{assert(self==middle_iface && phase==1);return model_reference;}
static void stock_type(void **out,void *self)
{assert(self==model);original_calls++;phase=1;*out=&ordinary_type;}
static void get_mix(void **out,void *self)
{assert(self==model && phase==1);get_mix_calls++;phase=2;*out=(void *)current_json;}
static void as_trio(void **out,void **object)
{assert(phase==2);phase=3;*out=fail_cast?NULL:*object;}
static void serialize(struct TorrentListText *out,void **object,int flags)
{assert(phase==3 && !flags);phase=4;serialize_calls++;out->data=*object;out->length=(int)strlen(*object);}
static void *test_address(uintptr_t address)
{
    switch(address){
    case 0x48d43f0:return &model_table;
    case 0x48d4338:return &enum_table;
    case 0x4d49330:return &enum_slot;
    case 0x1f31c60:return (void *)get_mix;
    case 0x7c1350:return (void *)as_trio;
    case 0x251d848:return (void *)serialize;
    case 0x48cdd60:return &controller_table;
    case 0x48cdb28:return &main_table;
    case 0x1ee36d0:return (void *)get_main;
    case 0x1ede13c:return (void *)get_middle;
    case 0x4a0de60:return &analyzer_table;
    case 0x2c26458:return (void *)as_arguments;
    case 0xb91a34:return (void *)as_mapping;
    case 0x811918:return (void *)as_mix;
    case 0x2cd50b8:return (void *)create_mix_pane;
    case 0x4a191f0:return &text_model_table;
    case 0x2ddc34c:return (void *)get_arguments;
    default:assert(!"Unexpected firmware address");return NULL;
    }
}
static void put_pointer(void *target,void *pointer)
{memcpy(target,&pointer,sizeof pointer);}
static void check(const char *json,int owned)
{
    current_json=json;void *out=NULL;int before=original_calls;
    torrent_browse_list_type(&out,model);
    assert(original_calls==before+1);
    assert(out==(owned?(void *)text_enum:(void *)&ordinary_type));
}
static void check_preview(const char *json,int expected)
{
    current_json=json;void *highlight=&ordinary_type;int before=preview_calls;
    assert(torrent_browse_has_preview(controller,&highlight)==expected);
    assert(preview_calls==before+1);
}
static void check_pane(const char *json,int owned)
{
    current_json=json;void *out=NULL,*arguments=args_iface;
    int before=fallback_calls;
    torrent_browse_preview_pane(&out,analyzer,&arguments);
    assert(out==(owned?(void *)&mix_pane:(void *)&original_pane));
    assert(fallback_calls==before+!owned);
}
static void check_text(const char *json,int expected)
{
    current_json=json;int before=text_calls;
    assert(torrent_mix_show_text(text_model)==expected);
    assert(text_calls==before+1);
}
int main(void)
{
    original_torrent_list_type=stock_type;
    put_pointer(model,&model_table);put_pointer(text_enum,&enum_table);enum_slot=text_enum;
    int index=3;memcpy(text_enum+16,&index,sizeof index);
    check("{\"mixId\":\"tivo:mx.1610612738\"}",1);
    check("{\"mixId\":\"tivo:mx.1610612739\",\"title\":\"Finished\"}",1);
    check("{\"mixId\":\"tivo:mx.1610612737\"}",0); /* Search */
    check("{\"mixId\":\"tivo:mx.1610612736\"}",0); /* Root */
    check("{\"mixId\":\"tivo:mx.536870978\"}",0); /* Normal library title */
    check("{\"mixId\":\"tivo:mx.16106127380\"}",0);
    check("{\"childMix\":{\"mixId\":\"tivo:mx.1610612738\"}}",0);
    check("{\"mixId\":\"tivo:mx.161061273\\u0038\"}",0);
    check("{\"description\":\"} escaped \\\" value\",\"mixId\":\"tivo:mx.1610612738\"}",1);
    check("{\"mixId\":null}",0);
    check("{}",0);
    current_json=NULL;void *out=NULL;torrent_browse_list_type(&out,model);assert(out==&ordinary_type);
    fail_cast=1;check("{\"mixId\":\"tivo:mx.1610612738\"}",0);fail_cast=0;
    enum_slot=NULL;check("{\"mixId\":\"tivo:mx.1610612738\"}",0);enum_slot=text_enum;
    put_pointer(text_enum,&wrong_table);check("{\"mixId\":\"tivo:mx.1610612738\"}",0);
    put_pointer(text_enum,&enum_table);index=9;memcpy(text_enum+16,&index,sizeof index);
    check("{\"mixId\":\"tivo:mx.1610612738\"}",0);
    index=3;memcpy(text_enum+16,&index,sizeof index);
    int before=get_mix_calls;put_pointer(model,&wrong_table);
    check("{\"mixId\":\"tivo:mx.1610612738\"}",0);assert(get_mix_calls==before);
    assert(original_calls==17 && serialize_calls>10);
    put_pointer(model,&model_table);
    original_torrent_has_preview=stock_preview;
    put_pointer(controller,&controller_table);put_pointer(main_iface,&main_table);
    put_pointer(middle_iface,middle_table);put_pointer(middle_table+16,(void *)real_model);
    main_reference=main_iface;middle_reference=middle_iface;model_reference=model;
    check_preview("{\"mixId\":\"tivo:mx.1610612738\"}",1);
    check_preview("{\"mixId\":\"tivo:mx.1610612739\"}",1);
    check_preview("{\"mixId\":\"tivo:mx.1610612736\"}",0);
    check_preview("{\"mixId\":\"tivo:mx.1610612737\"}",0);
    check_preview("{\"mixId\":\"tivo:mx.536870978\"}",0);
    check_preview("{\"mixId\":\"tivo:mx.16106127380\"}",0);
    check_preview("{\"childMix\":{\"mixId\":\"tivo:mx.1610612738\"}}",0);
    before=main_calls;preview_result=7;
    check_preview("{\"mixId\":\"tivo:mx.1610612738\"}",7);
    assert(main_calls==before);preview_result=0;
    put_pointer(controller,&wrong_table);before=main_calls;
    check_preview("{\"mixId\":\"tivo:mx.1610612738\"}",0);assert(main_calls==before);
    put_pointer(controller,&controller_table);
    main_reference=NULL;check_preview("{\"mixId\":\"tivo:mx.1610612738\"}",0);main_reference=main_iface;
    put_pointer(main_iface,&wrong_table);check_preview("{\"mixId\":\"tivo:mx.1610612738\"}",0);
    put_pointer(main_iface,&main_table);
    middle_reference=NULL;check_preview("{\"mixId\":\"tivo:mx.1610612738\"}",0);middle_reference=middle_iface;
    model_reference=NULL;check_preview("{\"mixId\":\"tivo:mx.1610612738\"}",0);model_reference=model;
    put_pointer(model,&wrong_table);check_preview("{\"mixId\":\"tivo:mx.1610612738\"}",0);
    put_pointer(model,&model_table);
    fail_cast=1;check_preview("{\"mixId\":\"tivo:mx.1610612738\"}",0);fail_cast=0;
    current_json=NULL;check_preview(NULL,0);
    void *highlight=NULL;before=main_calls;
    assert(!torrent_browse_has_preview(controller,&highlight));
    assert(!torrent_browse_has_preview(controller,NULL));
    assert(!torrent_browse_has_preview(NULL,&highlight));
    assert(main_calls==before && preview_calls==19);
    original_torrent_preview_pane=stock_pane;
    put_pointer(analyzer,&analyzer_table);put_pointer(args_iface,args_table);
    put_pointer(args_table+152,(void *)selected_object);
    put_pointer(mapping_object+20,fields_object);put_pointer(fields_object,fields_table);
    put_pointer(fields_table+156,(void *)mapping_field);
    static const char owned_mapping[]="{\"type\":\"mixMapping\",\"parentMixId\":\"tivo:mx.1610612738\",\"childMixId\":\"tivo:mx.536870978\"}";
    check_pane(owned_mapping,1);
    check_pane("{\"type\":\"mixMapping\",\"parentMixId\":\"tivo:mx.1610612739\"}",1);
    check_pane("{\"type\":\"mixMapping\",\"parentMixId\":\"tivo:mx.1610612736\"}",0);
    check_pane("{\"type\":\"mixMapping\",\"parentMixId\":\"tivo:mx.1610612737\"}",0);
    check_pane("{\"type\":\"mixMapping\",\"parentMixId\":\"tivo:mx.536870978\"}",0);
    check_pane("{\"type\":\"mixMapping\",\"parentMixId\":\"tivo:mx.16106127380\"}",0);
    check_pane("{\"type\":\"mix\",\"parentMixId\":\"tivo:mx.1610612738\"}",0);
    check_pane("{\"type\":\"mixMapping\",\"childMix\":{\"parentMixId\":\"tivo:mx.1610612738\"}}",0);
    check_pane("{\"type\":\"mixMapping\",\"parentMixId\":\"tivo:mx.161061273\\u0038\"}",0);
    no_args=1;check_pane(owned_mapping,0);no_args=0;
    no_selected=1;check_pane(owned_mapping,0);no_selected=0;
    fail_cast=1;check_pane(owned_mapping,0);fail_cast=0;
    no_mapping=1;check_pane(owned_mapping,0);no_mapping=0;
    put_pointer(mapping_object+20,NULL);check_pane(owned_mapping,0);put_pointer(mapping_object+20,fields_object);
    no_child=1;check_pane(owned_mapping,0);no_child=0;
    no_mix=1;check_pane(owned_mapping,0);no_mix=0;
    no_pane=1;check_pane(owned_mapping,0);no_pane=0;
    put_pointer(analyzer,&wrong_table);check_pane(owned_mapping,0);put_pointer(analyzer,&analyzer_table);
    void *arguments=NULL;out=NULL;torrent_browse_preview_pane(&out,analyzer,&arguments);assert(out==&original_pane);
    assert(fallback_calls==17 && mix_pane_calls==3);
    original_torrent_mix_show_text=stock_show_text;
    put_pointer(text_model,&text_model_table);put_pointer(text_model+8,args_iface);
    check_text(owned_mapping,1);
    check_text("{\"type\":\"mixMapping\",\"parentMixId\":\"tivo:mx.1610612739\"}",1);
    check_text("{\"type\":\"mixMapping\",\"parentMixId\":\"tivo:mx.1610612736\"}",0);
    check_text("{\"type\":\"mixMapping\",\"parentMixId\":\"tivo:mx.1610612737\"}",0);
    check_text("{\"type\":\"mixMapping\",\"parentMixId\":\"tivo:mx.536870978\"}",0);
    check_text("{\"type\":\"mixMapping\",\"parentMixId\":\"tivo:mx.16106127380\"}",0);
    check_text("{\"type\":\"mix\",\"parentMixId\":\"tivo:mx.1610612738\"}",0);
    check_text("{\"type\":\"mixMapping\",\"childMix\":{\"parentMixId\":\"tivo:mx.1610612738\"}}",0);
    text_result=7;check_text(owned_mapping,7);text_result=0;
    put_pointer(text_model,&wrong_table);check_text(owned_mapping,0);put_pointer(text_model,&text_model_table);
    put_pointer(text_model+8,NULL);check_text(owned_mapping,0);put_pointer(text_model+8,args_iface);
    no_selected=1;check_text(owned_mapping,0);no_selected=0;
    fail_cast=1;check_text(owned_mapping,0);fail_cast=0;
    assert(!torrent_mix_show_text(NULL));
    assert(text_calls==14);
    puts("Torrent native list/preview/art-pane/text scope/fallback fixture passed.");return 0;
}
