/* Premiere's original UK Central layout: native buttons, fonts, highlighter,
 * list plugin and Browse navigation. No replacement rendering. The unused
 * UK IDs are enabled by the session ResCentral resource. Replace only their
 * retired partner-list attachment with original MenuListPlugin objects.
 * Button construction follows the validated find_torrents.c boundary.
 */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "guide_filter_request.h"
#ifndef OPENTE3_CENTRAL_LAYOUT_TEST
#include <dlfcn.h>
#include <sys/mman.h>
#include <unistd.h>
#endif
#ifndef FW_ADDRESS
#define FW_ADDRESS(address) ((void *)(uintptr_t)(address))
#endif
struct LayoutText {int length;const char *data;};
struct LayoutRoute {const char *label,*entry;};
static const struct LayoutRoute catch_routes[]={
 {"Search","search"},{"Trending","opente3CatchUpTrending"},
 {"Channels","opente3CatchUpChannels"},{"Last 7 Days","opente3CatchUpLast7Days"},
 {"All","opente3CatchUp"},{"Genres","opente3CatchUpGenres"},
 {"Continue Watching","opente3CatchUpContinue"}
};
static const struct LayoutRoute demand_routes[]={
 {"Browse TV & Movies","opente3OnDemand"},
 {"Movies","opente3Movies"},{"TV Shows","opente3TVShows"},
 {"Recently Added","opente3RecentlyAdded"},{"Top Rated","opente3TopRated"}
};
static uintptr_t layout_method(void *object,unsigned offset) {
#ifdef OPENTE3_LAYOUT_METHOD
 return OPENTE3_LAYOUT_METHOD(object,offset);
#else
 return object?(*(uintptr_t**)object)[offset/4]:0;
#endif
}
static void *layout_real(void *object) {
 return object?((void *(*)(void *))layout_method(object,16))(object):NULL;
}
static void *layout_guide_activate(void **out,void *self,void **item) {
 if(self && *(uintptr_t*)self==0x48b9f50u && item && *item) {
  int genre=((int(*)(void*))layout_method(*item,156))(*item);
  if(guide_request_write(genre))fprintf(stderr,"OPENTE3_CENTRAL_GUIDE_CATEGORY genre=%d\n",genre);
 }
 return ((void*(*)(void**,void*,void**))FW_ADDRESS(0x1e183fc))(out,self,item);
}
/* PanelScreenView reuses two GC-rooted StaticTitleWidgets across screens.
 * Move only Home's mTitleText, and undo it before the native Central freeze
 * releases that shared widget. The branding logo and disk meter are peers. */
static void *layout_title_text,*layout_title_owner;
static double layout_title_x;
/* Native title/container layout may reposition the text after attachment.
 * setPosition writes x directly, so retain both original setter boundaries.
 * Only the currently attached Central title gets the offset; freeze restores
 * the latest native coordinate before this shared widget changes owners. */
static double layout_title_coordinate(void *text,double x) {
 if(text==layout_title_text && layout_title_owner) {
  layout_title_x=x;return x+50.0;
 }
 return x;
}
static double layout_title_set_x(void *text,double x) {
 return ((double(*)(void*,double))FW_ADDRESS(0x324edbc))(text,layout_title_coordinate(text,x));
}
/* HBox::doLayout places its title child through ITextComponent+344, whose
 * original delegate calls concrete+184. That layout setter directly writes
 * x, bypassing the property setter, setPosition and setBounds. Its ABI is
 * (output, self, double), unlike the double-returning property setter. */
static void *layout_title_layout_x(void **out,void *text,double x) {
 int owned=text==layout_title_text && layout_title_owner;
 void *result=((void*(*)(void**,void*,double))FW_ADDRESS(0x324ed74))(
  out,text,layout_title_coordinate(text,x));
 if(owned) {
  static unsigned seen;
  if(seen++<4)fprintf(stderr,"OPENTE3_CENTRAL_HOME_LAYOUT_X offset_x=50\n");
 }
 return result;
}
static void *layout_title_position(void **out,void *text,double x,double y) {
 return ((void*(*)(void**,void*,double,double))FW_ADDRESS(0x324eb60))(
  out,text,layout_title_coordinate(text,x),y);
}
static void *layout_title_bounds(void **out,void *text,void **area) {
 /* Original setBounds writes x directly and bypasses both setters above.
  * Clone its native Rectangle, change only x, and let the original layout
  * install the complete bounds. Never modify a caller's shared rectangle. */
 if(text==layout_title_text && layout_title_owner && area) {
  if(!*area)*area=*(void**)FW_ADDRESS(0x4da3b88);
  void *rectangle=*area;
  if(rectangle && *(uintptr_t*)rectangle==0x4a76750u &&
     layout_method(rectangle,152)==(uintptr_t)FW_ADDRESS(0x3279474)) {
   void *volatile copy=NULL;
   ((void*(*)(void**,void*))FW_ADDRESS(0x3279474))((void**)&copy,rectangle);
   if(copy) {
    double x;memcpy(&x,(char*)rectangle+24,sizeof x);
    x=layout_title_coordinate(text,x);memcpy((char*)copy+24,&x,sizeof x);
    static unsigned seen;
    if(seen++<4)fprintf(stderr,"OPENTE3_CENTRAL_HOME_BOUNDS offset_x=50\n");
    return ((void*(*)(void**,void*,void**))FW_ADDRESS(0x3251354))(out,text,(void**)&copy);
   }
  }
 }
 return ((void*(*)(void**,void*,void**))FW_ADDRESS(0x3251354))(out,text,area);
}
static void layout_title_restore(void *owner) {
 if(!layout_title_text || (owner && owner!=layout_title_owner))return;
 ((double(*)(void*,double))FW_ADDRESS(0x324edbc))(layout_title_text,layout_title_x);
 layout_title_text=NULL;layout_title_owner=NULL;
}
static void *layout_title(void **out,void *self,struct LayoutText *title,void **area) {
 layout_title_restore(NULL);
 void *result=((void*(*)(void**,void*,struct LayoutText*,void**))FW_ADDRESS(0x2ad61b4))(out,self,title,area);
 /* preTransition passes the stored mPanelTitle, not the resource's rendered
  * Home label. The home_live install gate and exact Central view identify
  * this layout independently of localization or the title binding value. */
 if(!self || *(uintptr_t*)self!=0x48b71b8u)return result;
 void *widget=layout_real(((void**)self)[45]);
 if(!widget || *(uintptr_t*)widget!=0x49f6a98u)return result;
 /* Original TitleWidget::__Field("mTitleText") reads its interface at +144.
  * Component's original x accessors operate on its unwrapped text child. */
 void *text=layout_real(((void**)widget)[36]);
 if(!text || layout_method(text,172)!=(uintptr_t)FW_ADDRESS(0x32480c0) ||
    layout_method(text,180)!=(uintptr_t)layout_title_set_x ||
    layout_method(text,184)!=(uintptr_t)layout_title_layout_x ||
    layout_method(text,220)!=(uintptr_t)layout_title_position)return result;
 layout_title_x=((double(*)(void*))FW_ADDRESS(0x32480c0))(text);
 layout_title_text=text;layout_title_owner=self;
 ((double(*)(void*,double))FW_ADDRESS(0x324edbc))(text,layout_title_x+50.0);
 fprintf(stderr,"OPENTE3_CENTRAL_HOME_TITLE offset_x=50\n");
 return result;
}
static void *layout_freeze(void **out,void *self) {
 layout_title_restore(self);
 return ((void*(*)(void**,void*))FW_ADDRESS(0x1dd0a3c))(out,self);
}
static void *layout_data(const char *entry) {
 char json[768],uri[256];
 int uri_length=!strcmp(entry,"search")?snprintf(uri,sizeof uri,
  "x-tivo:flash:tivo_hdui?screenName=search&partnerId=tivo:pt.2147483000&entryPoint=opente3CatchUpSearch"):
  snprintf(uri,sizeof uri,"x-tivo:flash:tivo_hdui?screenName=vod&entryPoint=%s",entry);
 if(uri_length<0 || (unsigned)uri_length>=sizeof uri)return NULL;
 int length=snprintf(json,sizeof json,
  "{\"type\":\"uiElement\",\"uiElementId\":\"tivo:ue.1610612740\","
  "\"displayName\":\"On Demand\",\"displayRank\":1,\"displayArea\":\"findTvMoviesVideos\","
  "\"buttonType\":\"simpleRotatingAd\",\"action\":{\"type\":\"uiNavigateAction\","
  "\"uri\":\"%s\"}}",uri);
 if(length<0 || (unsigned)length>=sizeof json)return NULL;
 struct LayoutText text={0},empty={0};void *volatile trio=NULL,*volatile binding=NULL;void *null=NULL;
 ((void(*)(struct LayoutText*,const char*))FW_ADDRESS(0x3386e30))(&text,json);
 ((void(*)(void**,struct LayoutText*,int))FW_ADDRESS(0x251ea50))((void**)&trio,&text,0);
 if(!trio)return NULL;
 ((void(*)(struct LayoutText*,const char*))FW_ADDRESS(0x3386e30))(&empty,"");
 ((void(*)(void**,void**,struct LayoutText*,void**))FW_ADDRESS(0x249ec10))((void**)&binding,(void**)&trio,&empty,&null);
 return binding;
}
static void *layout_button(void *controller,const struct LayoutRoute *route) {
 void *volatile data=layout_data(route->entry),*volatile highlighter=NULL,*volatile listener=NULL,*volatile button=NULL;
 struct LayoutText label={0};if(!data)return NULL;
 ((void(*)(void**,void*))FW_ADDRESS(0x1e10b98))((void**)&highlighter,controller);
 ((void(*)(void**,void*))FW_ADDRESS(0x1e06b38))((void**)&listener,controller);
 if(!highlighter || !listener)return NULL;
 ((void(*)(struct LayoutText*,const char*))FW_ADDRESS(0x3386e30))(&label,route->label);
 ((void(*)(void**,void*,void**,struct LayoutText*,void**,void**))FW_ADDRESS(0x1e1426c))(
  (void**)&button,controller,(void**)&highlighter,&label,(void**)&data,(void**)&listener);
 return button;
}
/* ComposingMenuCreator::appendPlugin (0x2835050) always appends a wrapper;
 * it does not deduplicate a repeated native plugin. Both UK catalog attach
 * factories visit this helper. Attach Guide once to a concrete view, while
 * allowing a new view or replacement plugin to acquire its own attachment.
 * These identities are comparison-only; the original controller/view graph
 * retains the objects through its existing GC-marked fields. */
static void *layout_guide_controller,*layout_guide_view,*layout_guide_plugin;
static void layout_guide(void *controller,void *view) {
 void **saved=(void**)controller+25;
 void *real_view=layout_real(view);
 if(!real_view)return;
 if(*saved && layout_guide_controller==controller && layout_guide_view==real_view &&
    layout_guide_plugin==*saved)return;
 if(!*saved) {
  /* Premiere's regional branch never invokes attachTvGuideSubMenu here.
   * Reuse its exact resource/parser/button path, including Guide listeners,
   * before attaching through the same native interface as the other menus. */
  void *volatile items=NULL,*volatile plugin=NULL;
  ((void(*)(void**,void*))layout_method(controller,880))((void**)&items,controller);
  if(!items)return;
  unsigned count=((unsigned*)items)[1];if(!count || count>64)return;
  struct LayoutText name={0};
  ((void(*)(struct LayoutText*,const char*))FW_ADDRESS(0x3386e30))(&name,"TvGuideSubMenu");
  ((void(*)(void**,void*,struct LayoutText*,void**))FW_ADDRESS(0x1e11494))((void**)&plugin,controller,&name,(void**)&items);
  if(!plugin)return;
  *saved=plugin;
  fprintf(stderr,"OPENTE3_CENTRAL_GUIDE native_items=%u\n",count);
 }
 void *unused=NULL;
 ((void(*)(void**,void*,unsigned,void**))layout_method(view,892))(&unused,view,
  *(unsigned*)FW_ADDRESS(0x4d45c1c),saved);
 layout_guide_controller=controller;layout_guide_view=real_view;layout_guide_plugin=*saved;
}
static void layout_attach(void **out,void *controller,int catch_up) {
 *out=NULL;if(!controller || *(uintptr_t*)controller!=0x48b9f50u)return;
 void *volatile view=NULL;
 ((void(*)(void**,void*))layout_method(controller,716))((void**)&view,controller);
 /* get_view returns ICentralScreenView. Its attachPluginToSubMenu slot is
  * +892 on that interface, not on the concrete CentralScreenView table.
  * Keep the interface for dispatch; unwrap only to validate its owner. */
 void *real_view=layout_real(view);
 if(!real_view || *(uintptr_t*)real_view!=0x48b71b8u)return;
 layout_guide(controller,view);
 void **saved=(void**)controller+(catch_up?27:26);
 if(!*saved) {
  const struct LayoutRoute *routes=catch_up?catch_routes:demand_routes;
  unsigned count=catch_up?sizeof catch_routes/sizeof *catch_routes:sizeof demand_routes/sizeof *demand_routes;
  void *volatile array=NULL,*volatile component=NULL,*volatile button=NULL,*volatile plugin=NULL;
  ((void(*)(void**,int,int))FW_ADDRESS(0x93b584))((void**)&array,0,0);
  if(!array)return;
  for(unsigned i=0;i<count;i++) {
   button=layout_button(controller,routes+i);if(!button)return;
   ((void(*)(void**,void**))FW_ADDRESS(0xa4bf08))((void**)&component,(void**)&button);
   if(!component)return;
   ((int(*)(void*,void**))FW_ADDRESS(0x93a984))(array,(void**)&component);
  }
  struct LayoutText name={0};
  ((void(*)(struct LayoutText*,const char*))FW_ADDRESS(0x3386e30))(&name,catch_up?"CatchUpSubMenu":"OnDemandSubMenu");
  ((void(*)(void**,void*,struct LayoutText*,void**))FW_ADDRESS(0x1e11494))((void**)&plugin,controller,&name,(void**)&array);
  if(!plugin)return;
  *saved=plugin; /* Original GC-marked controller fields retain native graph. */
 }
 unsigned menu_id=catch_up?*(unsigned*)FW_ADDRESS(0x4d45b64):*(unsigned*)FW_ADDRESS(0x4d45be8);
 ((void(*)(void**,void*,unsigned,void**))layout_method(view,892))(out,view,menu_id,saved);
}
static void *layout_catch(void **out,void *self){layout_attach(out,self,1);return out;}
static void *layout_demand(void **out,void *self){layout_attach(out,self,0);return out;}
/* Original partner focus callbacks dereference a remote query-list model.
 * Static native MenuListPlugins manage their own focus; no remote model is
 * created for these local catalog routes. */
static void *layout_focus(void **out,void *self){(void)self;*out=NULL;return out;}
static void *layout_descriptors(void **out,void *self) {
 ((void(*)(void**,void*))FW_ADDRESS(0x1dca668))(out,self);
 void *map=*(void**)FW_ADDRESS(0x4d43830);if(!map)return out;
 /* Original UK descriptors have the same visibility and enabled gates as
  * My Shows, but a retired partner VOD requirement. Use My Shows' original
  * requirement enum for ONLY the two locally supplied catalog launchpoints.
  * Native parental controls and every title's original playback checks stay
  * in their existing Browse/offer paths. */
 const uintptr_t ids[]={0x4d45b64u,0x4d45be8u};
 for(unsigned i=0;i<2;i++) {
  void *volatile key=NULL,*volatile descriptor=NULL,*volatile requirement=NULL;
  ((void(*)(void**,int))FW_ADDRESS(0x337d258))((void**)&key,*(int*)FW_ADDRESS(ids[i]));
  ((void(*)(void**,void*,void**))layout_method(map,156))((void**)&descriptor,map,(void**)&key);
  if(!descriptor)continue;
  void *none=*(void**)FW_ADDRESS(0x4d94da4);
  ((void(*)(void**,void**))FW_ADDRESS(0xa31f48))((void**)&requirement,&none);
  struct LayoutText field={0};
  ((void(*)(struct LayoutText*,const char*))FW_ADDRESS(0x3386e30))(&field,"requirement");
  ((void(*)(void*,struct LayoutText*,void**,int))FW_ADDRESS(0x3333ef0))(descriptor,&field,(void**)&requirement,0);
 }
 return out;
}
struct LayoutHook {uintptr_t slot,original,replacement;};
/* Exact original tcdui .got aliases of Component::setBounds. Some native
 * layout delegates call the base method directly rather than virtual +276. */
static const uintptr_t layout_bounds_got_slots[]={
 0x4a8fedcu,0x4abc284u,0x4acc174u,0x4adbaecu,0x4aeb8d4u,
 0x4afb020u,0x4b0a7d8u,0x4b1a458u,0x4b29f20u,0x4b39694u,
 0x4b48d1cu,0x4b882c4u,0x4b9810cu,0x4ba7494u,0x4bb6244u,
 0x4bc52a8u,0x4bd4e4cu,0x4be4640u,0x4bf30bcu,0x4c02be4u,
 0x4c12e7cu,0x4c227d0u,0x4c31964u,0x4c40e98u,0x4c5094cu,
 0x4c60130u,0x4c6ff30u,0x4c7f99cu,0x4c8f260u,0x4c9dd8cu,
 0x4cadadcu,0x4cbd468u,0x4ccd09cu,0x4cdcea4u,0x4cec5ccu
};
static unsigned layout_patch_bounds_got(void) {
 unsigned count=sizeof layout_bounds_got_slots/sizeof *layout_bounds_got_slots;
 for(unsigned i=0;i<count;i++)
  *(uint32_t*)FW_ADDRESS(layout_bounds_got_slots[i])=(uint32_t)(uintptr_t)layout_title_bounds;
 return count;
}
static const struct LayoutHook layout_hooks[]={
 /* Original bodies 0x1e14814 / 0x1e198c0 retain controller fields 26/27
  * and attach via ICentralScreenView+892. The following +992/+996 slots
  * are attachVodRightMenu/updateOnDemandMenu, not these UK attach methods. */
 {0x48b9f50u+984,0x1e14814u,(uintptr_t)layout_demand},
 {0x48b9f50u+988,0x1e198c0u,(uintptr_t)layout_catch},
 {0x4210388u,0x1dca668u,(uintptr_t)layout_descriptors},
 {0x48b74bcu,0x1dca668u,(uintptr_t)layout_descriptors},
 {0x48ba344u,0x1e17a8cu,(uintptr_t)layout_focus},
 {0x48ba34cu,0x1e17b30u,(uintptr_t)layout_focus},
 {0x48ba33cu,0x1e117ecu,(uintptr_t)layout_focus},
 {0x48b71b8u+768,0x2ad61b4u,(uintptr_t)layout_title},
 {0x48b71b8u+156,0x1dd0a3cu,(uintptr_t)layout_freeze},
 {0x48b9f50u+520,0x1e183fcu,(uintptr_t)layout_guide_activate},
 {0x49e8918u+180,0x324edbcu,(uintptr_t)layout_title_set_x},
 {0x49e8918u+184,0x324ed74u,(uintptr_t)layout_title_layout_x},
 {0x49e8918u+220,0x324eb60u,(uintptr_t)layout_title_position},
 {0x49e8918u+276,0x3251354u,(uintptr_t)layout_title_bounds},
};
static int layout_guards_valid(void) {
 static const struct {uintptr_t slot;uint32_t original;} factories[]={
  {0x48b9f50u+716,0x1e19400u},
  {0x48b9f50u+780,0x1e1426cu},
  {0x48b9f50u+812,0x1e11494u},
  {0x48b9f50u+860,0x1e10b98u},
  {0x48b9f50u+864,0x1e12c98u},
  {0x48b9f50u+868,0x1e12cb8u},
  {0x48b9f50u+880,0x1e181a8u},
  {0x4a76750u+152,0x3279474u},
  /* Pin the real HBox reset path independently of its replacement slot. */
  {0x2819c48u,0x8c590158u}, /* child interface+344 */
  {0x49e9020u+344,0x29067acu},
  {0x29067c4u,0x8c5900b8u}, /* unwrap and concrete+184 */
  {0x324ed88u,0xaca7000cu},{0x324ed8cu,0xaca60008u}
 };
 for(unsigned i=0;i<sizeof factories/sizeof *factories;i++)
  if(*(uint32_t*)FW_ADDRESS(factories[i].slot)!=factories[i].original)return 0;
 for(unsigned i=0;i<sizeof layout_hooks/sizeof *layout_hooks;i++)
  if(*(uint32_t*)FW_ADDRESS(layout_hooks[i].slot)!=layout_hooks[i].original)return 0;
 for(unsigned i=0;i<sizeof layout_bounds_got_slots/sizeof *layout_bounds_got_slots;i++)
  if(*(uint32_t*)FW_ADDRESS(layout_bounds_got_slots[i])!=0x3251354u)return 0;
 return 1;
}
#ifndef OPENTE3_CENTRAL_LAYOUT_TEST
__attribute__((constructor)) static void install_central_layout(void) {
 const char *layout=getenv("OPENTE3_UI_LAYOUT");
 if(!getenv("OPENTE3_LINUX_USER") || !layout || strcmp(layout,"home_live"))return;
 if((uintptr_t)dlsym(RTLD_DEFAULT,
  "_ZN3com4tivo4core4trio22BindableTrioObject_obj5__newEN2hx9ObjectPtrINS2_15ITrioObject_objEEE6String7Dynamic")!=0x249ec10u)return;
 /* Pin original factories and both UK attachment boundaries before writing. */
 if(!layout_guards_valid())return;
 long size=sysconf(_SC_PAGESIZE);if(size<=0)return;
 for(unsigned i=0;i<sizeof layout_hooks/sizeof *layout_hooks;i++)
  if(mprotect((void*)(layout_hooks[i].slot&~((uintptr_t)size-1)),size,PROT_READ|PROT_WRITE))return;
 for(unsigned i=0;i<sizeof layout_bounds_got_slots/sizeof *layout_bounds_got_slots;i++)
  if(mprotect((void*)(layout_bounds_got_slots[i]&~((uintptr_t)size-1)),size,PROT_READ|PROT_WRITE))return;
 for(unsigned i=0;i<sizeof layout_hooks/sizeof *layout_hooks;i++)
  *(uintptr_t*)layout_hooks[i].slot=layout_hooks[i].replacement;
 unsigned bounds_slots=layout_patch_bounds_got();
 fprintf(stderr,"OPENTE3_CENTRAL_UK_LAYOUT native_submenus=3 focus_slots=3 descriptor_slots=2 home_title_offset=50 bounds_got=%u\n",bounds_slots);
}
#endif
