/* Exercise exact native factory/attachment orchestration with ABI stubs. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static void *test_address(uintptr_t address);
static uintptr_t test_method(void *object,unsigned offset);
static int central_guide_write(int genre);
#define OPENTE3_GUIDE_REQUEST_WRITE(genre) central_guide_write(genre)
#define OPENTE3_CENTRAL_LAYOUT_TEST
#define FW_ADDRESS(address) test_address(address)
#define OPENTE3_LAYOUT_METHOD(object,offset) test_method(object,offset)
#include "../native/central_layout.c"
static void *controller[80],*view[64],*view_interface[8],*rebound_view[64],*rebound_interface[8],*widget[40],*widget_interface[8],*title_interface[8],*title_text[4];
/* Original ELF table words, independent of production hook declarations. */
static struct {uintptr_t slot;uint32_t value;} guard_words[]={
 {0x48ba21c,0x1e19400},{0x48ba25c,0x1e1426c},{0x48ba27c,0x1e11494},{0x48ba2ac,0x1e10b98},
 {0x48ba328,0x1e14814},{0x48ba32c,0x1e198c0},{0x48ba330,0x1e15110},{0x48ba334,0x1e11b28},
 {0x4210388,0x1dca668},{0x48b74bc,0x1dca668},{0x48ba344,0x1e17a8c},
 {0x48ba34c,0x1e17b30},{0x48ba33c,0x1e117ec},
 {0x48b74b8,0x2ad61b4},{0x48b7254,0x1dd0a3c},
 {0x48ba158,0x1e183fc},
 {0x49e89cc,0x324edbc},{0x49e89d0,0x324ed74},{0x49e89f4,0x324eb60},{0x49e8a2c,0x3251354},{0x4a767e8,0x3279474},
 {0x2819c48,0x8c590158},{0x49e9178,0x29067ac},{0x29067c4,0x8c5900b8},
 {0x324ed88,0xaca7000c},{0x324ed8c,0xaca60008},
 {0x48ba2b0,0x1e12c98},{0x48ba2b4,0x1e12cb8},{0x48ba2c0,0x1e181a8}
};
static uint32_t bounds_got_words[35];
static unsigned button_count,array_count,attached,attach_calls,data_count;
static int guide_item,clicked_genre,pending_genre=-1;static unsigned guide_launches,guide_requests;
static int central_guide_write(int genre){guide_requests++;pending_genre=guide_request_genre(genre)?genre:-1;return pending_genre>=0;}
static int guide_genre(void *self){assert(self==&guide_item);return clicked_genre;}
static void *activate_guide(void **out,void *self,void **item){assert(self==controller && *item==&guide_item);guide_launches++;*out=(void*)43;return (void*)47;}
static unsigned catch_id=104,demand_id=101,guide_id=100;static char json_seen[16][768];
static int buttons[16],plugins[3],array;
static unsigned guide_items[4]={0,10,10,0},guide_builds,guide_attaches;
static double title_x=7,native_title_x=7,ordinary_x,last_y;
static int ordinary_text;static unsigned title_calls,freeze_calls,position_calls,layout_x_calls;
struct FixtureRectangle {uintptr_t vtable;double height,width,x,y;};
static struct FixtureRectangle rectangle={0x4a76750,40,80,17,23},rectangle_copy,zero_rectangle={0x4a76750,0,0,0,0};
static void *zero_pointer=&zero_rectangle;static unsigned clone_calls,bounds_calls;
static int descriptors[2],gates[2],gate_writes,key_value,map_value,original_calls;
static void *map_pointer=&map_value,*none_pointer=(void*)123;
static void text(struct LayoutText *out,const char *value){out->length=(int)strlen(value);out->data=value;}
static void parse(void **out,struct LayoutText *value,int mode){assert(!mode && data_count<16);snprintf(json_seen[data_count],768,"%.*s",value->length,value->data);*out=&buttons[data_count++];}
static void bind(void **out,void **trio,struct LayoutText *empty,void **null){assert(!empty->length && !*null);*out=*trio;}
static void highlighter(void **out,void *self){assert(self==controller);*out=(void*)1;}
static void listener(void **out,void *self){assert(self==controller);*out=(void*)2;}
static void button(void **out,void *self,void **highlight,struct LayoutText *label,void **data,void **action) {
 assert(self==controller && *highlight==(void*)1 && *action==(void*)2 && label->length>0 && *data);*out=&buttons[button_count++];
}
static void new_array(void **out,int a,int b){assert(!a && !b);array_count=0;*out=&array;}
static void component(void **out,void **value){*out=*value;}
static int append(void *self,void **value){assert(self==&array && *value);return ++array_count;}
static void plugin(void **out,void *self,struct LayoutText *name,void **items) {
 assert(self==controller);
 if(!strcmp(name->data,"TvGuideSubMenu")){assert(*items==guide_items && guide_items[1]==10);*out=&plugins[2];return;}
 assert(*items==&array);
 if(!strcmp(name->data,"CatchUpSubMenu")){assert(array_count==7);*out=&plugins[0];}
 else {assert(!strcmp(name->data,"OnDemandSubMenu") && array_count==5);*out=&plugins[1];}
}
static void *real(void *self){
 if(self==view_interface)return view;
 if(self==rebound_interface)return rebound_view;
 if(self==widget_interface)return widget;
 assert(self==title_interface);return title_text;
}
static void get_view(void **out,void *self){assert(self==controller);*out=view_interface;}
static void guide(void **out,void *self){assert(self==controller);guide_builds++;*out=guide_items;}
static void attach(void **out,void *self,unsigned menu,void **value){
 assert((self==view_interface || self==rebound_interface) && *value);attached=menu;attach_calls++;*out=NULL;
 if(menu==100){assert(*value==&plugins[2]);guide_attaches++;}
}
static void *append_title(void **out,void *self,struct LayoutText *title,void **area){
 assert(self && title && area && title_x==native_title_x);title_calls++;
 ((void**)self)[45]=widget_interface;*out=(void*)23;return (void*)29;
}
static void *freeze_view(void **out,void *self){assert(self==view && title_x==native_title_x);freeze_calls++;*out=(void*)31;return (void*)37;}
static double get_x(void *self){assert(self==title_text);return title_x;}
static double set_x(void *self,double x){
 assert(self==title_text || self==&ordinary_text);
 if(self==title_text)title_x=x;else ordinary_x=x;return x;
}
static void *set_layout_x(void **out,void *self,double x){
 /* Actual Component+184 writes x directly, without dispatching set_x. */
 if(self==title_text)title_x=x;else {assert(self==&ordinary_text);ordinary_x=x;}
 layout_x_calls++;*out=(void*)59;return (void*)61;
}
static void *hbox_child_x(void **out,void *interface,double x){
 /* Exact original ITextComponent+344 unwraps into concrete+184. */
 void *self=real(interface);
 return ((void*(*)(void**,void*,double))test_method(self,184))(out,self,x);
}
static void *set_position(void **out,void *self,double x,double y){
 set_x(self,x);last_y=y;position_calls++;*out=(void*)41;return (void*)43;
}
static void *clone_rectangle(void **out,void *self){
 assert(self==&rectangle || self==&zero_rectangle);rectangle_copy=*(struct FixtureRectangle*)self;
 clone_calls++;*out=&rectangle_copy;return out;
}
static void *set_bounds(void **out,void *self,void **area){
 struct FixtureRectangle *r=*area;assert(r);bounds_calls++;
 /* Exact original setBounds performs a direct x write, bypassing set_x and
  * setPosition, so those two hooks alone cannot pass this fixture. */
 if(self==title_text)title_x=r->x;else {assert(self==&ordinary_text);ordinary_x=r->x;}
 last_y=r->y;assert((r->width==80 && r->height==40) || (!r->width && !r->height));*out=(void*)47;return (void*)53;
}
static void build_descriptors(void **out,void *self){assert(self==controller);original_calls++;*out=NULL;}
static void box(void **out,int key){key_value=key;*out=&key_value;}
static void descriptor_get(void **out,void *self,void **key){assert(self==map_pointer && *key==&key_value);*out=key_value==104?&descriptors[0]:&descriptors[1];}
static void requirement(void **out,void **value){assert(*value==none_pointer);*out=*value;}
static void set_field(void *self,struct LayoutText *field,void **value,int properties) {
 assert(!properties && !strcmp(field->data,"requirement") && *value==none_pointer);
 gates[self==&descriptors[0]?0:1]=1;gate_writes++;
}
static uintptr_t test_method(void *object,unsigned offset) {
 if(object==&guide_item && offset==156)return (uintptr_t)guide_genre;
 if((object==view_interface || object==rebound_interface || object==widget_interface || object==title_interface) && offset==16)return (uintptr_t)real;
 if(object==controller && offset==716)return (uintptr_t)get_view;
 if((object==view_interface || object==rebound_interface) && offset==892)return (uintptr_t)attach;
 if(object==controller && offset==880)return (uintptr_t)guide;
 if(object==title_text && offset==172)return (uintptr_t)get_x;
 if(object==title_text && offset==180)return (uintptr_t)layout_title_set_x;
 if(object==title_text && offset==184)return (uintptr_t)layout_title_layout_x;
 if(object==title_text && offset==220)return (uintptr_t)layout_title_position;
 if((object==&rectangle || object==&zero_rectangle) && offset==152)return (uintptr_t)clone_rectangle;
 if(object==map_pointer && offset==156)return (uintptr_t)descriptor_get;
 assert(0);return 0;
}
static void *test_address(uintptr_t address) {
 for(unsigned i=0;i<sizeof layout_bounds_got_slots/sizeof *layout_bounds_got_slots;i++)
  if(address==layout_bounds_got_slots[i])return bounds_got_words+i;
 for(unsigned i=0;i<sizeof guard_words/sizeof *guard_words;i++)
  if(address==guard_words[i].slot)return &guard_words[i].value;
 switch(address) {
 case 0x3386e30:return text;case 0x251ea50:return parse;case 0x249ec10:return bind;
 case 0x1e10b98:return highlighter;case 0x1e06b38:return listener;case 0x1e1426c:return button;
 case 0x93b584:return new_array;case 0xa4bf08:return component;case 0x93a984:return append;case 0x1e11494:return plugin;
 case 0x4d45b64:return &catch_id;case 0x4d45be8:return &demand_id;
 case 0x4d45c1c:return &guide_id;
 case 0x1e183fc:return activate_guide;
 case 0x2ad61b4:return append_title;case 0x1dd0a3c:return freeze_view;
 case 0x32480c0:return get_x;case 0x324edbc:return set_x;
 case 0x324ed74:return set_layout_x;
 case 0x324eb60:return set_position;
 case 0x3251354:return set_bounds;case 0x3279474:return clone_rectangle;case 0x4da3b88:return &zero_pointer;
 case 0x1dca668:return build_descriptors;case 0x4d43830:return &map_pointer;case 0x4d94da4:return &none_pointer;
 case 0x337d258:return box;case 0xa31f48:return requirement;case 0x3333ef0:return set_field;
 default:assert(0);return NULL;
 }
}
int main(void) {
 for(unsigned i=0;i<35;i++)bounds_got_words[i]=0x3251354;
 assert(layout_guards_valid());
 for(unsigned i=0;i<35;i++) {
  bounds_got_words[i]^=4;assert(!layout_guards_valid());bounds_got_words[i]^=4;
 }
 assert(layout_hooks[0].slot==0x48ba328 && layout_hooks[0].replacement==(uintptr_t)layout_demand);
 assert(layout_hooks[1].slot==0x48ba32c && layout_hooks[1].replacement==(uintptr_t)layout_catch);
 for(unsigned i=0;i<sizeof guard_words/sizeof *guard_words;i++) {
  uint32_t before=guard_words[i].value;guard_words[i].value^=4;
  if(guard_words[i].slot!=0x48ba330 && guard_words[i].slot!=0x48ba334)assert(!layout_guards_valid());
  else assert(layout_guards_valid()); /* Neighbouring methods stay untouched. */
  guard_words[i].value=before;
 }
 controller[0]=(void*)0x48b9f50;view[0]=(void*)0x48b71b8;void *out=NULL;
 void *clicked=&guide_item;int selections[]={10,253,254,15};
 for(unsigned i=0;i<4;i++) {
  clicked_genre=selections[i];assert(layout_guide_activate(&out,controller,&clicked)==(void*)47 && out==(void*)43);
  assert(pending_genre==selections[i]);
 }
 clicked_genre=-1;layout_guide_activate(&out,controller,&clicked);assert(pending_genre==-1);
 controller[0]=(void*)1;layout_guide_activate(&out,controller,&clicked);controller[0]=(void*)0x48b9f50;
 assert(guide_launches==6 && guide_requests==5);
 layout_catch(&out,controller);assert(controller[27]==&plugins[0] && attached==104 && button_count==7);
 assert(strstr(json_seen[0],"screenName=search&partnerId=tivo:pt.2147483000&entryPoint=opente3CatchUpSearch"));
 const char *catch_entries[]={"opente3CatchUpTrending","opente3CatchUpChannels","opente3CatchUpLast7Days","opente3CatchUp","opente3CatchUpGenres","opente3CatchUpContinue"};
 for(unsigned i=0;i<6;i++)assert(strstr(json_seen[i+1],catch_entries[i]));
 layout_demand(&out,controller);assert(controller[26]==&plugins[1] && attached==101 && button_count==12);
 assert(strstr(json_seen[7],"entryPoint=opente3OnDemand"));assert(strstr(json_seen[8],"entryPoint=opente3Movies"));
 for(unsigned i=0;i<data_count;i++)assert(strstr(json_seen[i],"\"type\":\"uiNavigateAction\"") && (i==0 || !strstr(json_seen[i],"partnerId")));
 layout_catch(&out,controller);layout_demand(&out,controller);assert(button_count==12 && attach_calls==5);
 /* Native ComposingMenuCreator appends a wrapper on EVERY attachment. The
  * two UK factories and repeated calls must share just one Guide attachment. */
 assert(controller[25]==&plugins[2] && guide_builds==1 && guide_attaches==1);
 layout_guide(controller,view_interface);layout_guide(controller,view_interface);
 assert(guide_builds==1 && guide_attaches==1);
 /* Rebinding Home does not accumulate. Freeze restores the shared title
  * text before another screen uses it; neither branding nor meter moves. */
 widget[0]=(void*)0x49f6a98;widget[36]=title_interface;
 struct LayoutText home={4,"Home"},panel_title={12,"TiVo Central"},other={8,"My Shows"};void *area=NULL;
 assert(layout_title(&out,view,&home,&area)==(void*)29 && out==(void*)23 && title_x==57);
 /* The stored native panel title need not equal the rendered Home label. */
 assert(layout_title(&out,view,&panel_title,&area)==(void*)29 && title_x==57);
 void *bounds=&rectangle;native_title_x=17;
 assert(layout_title_bounds(&out,title_text,&bounds)==(void*)53 && out==(void*)47 && title_x==67 && last_y==23);
 assert(bounds==&rectangle && rectangle.x==17 && rectangle_copy.width==80 && rectangle_copy.height==40);
 assert(layout_title_bounds(&out,title_text,&bounds)==(void*)53 && title_x==67 && rectangle.x==17 && clone_calls==2);
 assert(layout_title_bounds(&out,&ordinary_text,&bounds)==(void*)53 && ordinary_x==17 && title_x==67 && clone_calls==2);
 assert(bounds_calls==3);
 void *empty_bounds=NULL;native_title_x=0;
 assert(layout_title_bounds(&out,title_text,&empty_bounds)==(void*)53 && title_x==50 && last_y==0);
 assert(empty_bounds==&zero_rectangle && !zero_rectangle.x && clone_calls==3 && bounds_calls==4);
 /* Reproduce the ACTUAL late HBox pass: baseline child x0 was overwriting
  * Home's property-set offset. Widget19 + container131 + child50 =200 at
  * 720p, hence the requested x300 at 1920. Repeated passes cannot drift. */
 native_title_x=0;
 assert(hbox_child_x(&out,title_interface,0)==(void*)61 && out==(void*)59 && title_x==50);
 assert(hbox_child_x(&out,title_interface,0)==(void*)61 && title_x==50);
 assert(19+131+title_x==200);
 assert(layout_title_layout_x(&out,&ordinary_text,9)==(void*)61 && ordinary_x==9 && title_x==50);
 native_title_x=7;
 /* Later native layouts use absolute coordinates. Repeated x/position
  * setters must preserve the offset once, and keep y/other text untouched. */
 assert(layout_title_set_x(title_text,7)==57 && title_x==57);
 assert(layout_title_set_x(title_text,7)==57 && title_x==57);
 native_title_x=13;
 assert(layout_title_position(&out,title_text,13,19)==(void*)43 && out==(void*)41 && title_x==63 && last_y==19);
 assert(layout_title_position(&out,title_text,13,23)==(void*)43 && title_x==63 && last_y==23);
 assert(layout_title_set_x(&ordinary_text,11)==11 && ordinary_x==11 && title_x==63);
 assert(layout_title_position(&out,&ordinary_text,17,29)==(void*)43 && ordinary_x==17 && last_y==29 && title_x==63);
 assert(layout_freeze(&out,view)==(void*)37 && out==(void*)31 && title_x==13 && !layout_title_text);
 assert(layout_title_set_x(title_text,13)==13 && title_x==13);
 assert(layout_title_position(&out,title_text,13,31)==(void*)43 && title_x==13 && last_y==31);
 assert(hbox_child_x(&out,title_interface,13)==(void*)61 && title_x==13); /* Other screen after freeze. */
 view[0]=(void*)0x48b0000;
 assert(layout_title(&out,view,&other,&area)==(void*)29 && title_x==13);
 view[0]=(void*)0x48b71b8;
 widget[0]=(void*)1;assert(layout_title(&out,view,&home,&area)==(void*)29 && title_x==13);
 assert(title_calls==4 && freeze_calls==1 && position_calls==4);
 assert(layout_x_calls==4);
 /* A replacement concrete Central view still needs the cached plugin;
  * later calls for that same replacement must not append it again. */
 rebound_view[0]=(void*)0x48b71b8;
 layout_guide(controller,rebound_interface);layout_guide(controller,rebound_interface);
 assert(guide_builds==1 && guide_attaches==2);
 /* An unavailable or malformed original Guide array cannot attach a broad
  * fallback. A subsequent valid native response can populate the cache. */
 controller[25]=NULL;unsigned before=guide_attaches;
 guide_items[1]=0;layout_guide(controller,view_interface);assert(!controller[25] && guide_attaches==before);
 guide_items[1]=65;layout_guide(controller,view_interface);assert(!controller[25] && guide_attaches==before);
 guide_items[1]=10;layout_guide(controller,view_interface);assert(controller[25]==&plugins[2] && guide_attaches==before+1);
 layout_focus(&out,controller);assert(!out);
 layout_descriptors(&out,controller);assert(original_calls==1 && gate_writes==2 && gates[0] && gates[1]);
 assert(layout_patch_bounds_got()==35);
 for(unsigned i=0;i<35;i++)assert(bounds_got_words[i]==(uint32_t)(uintptr_t)layout_title_bounds);
 puts("UK Home guards, three native submenus, cached Guide callbacks and isolated title lifecycle passed");return 0;
}
