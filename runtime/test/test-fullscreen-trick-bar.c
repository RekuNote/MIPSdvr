#include <assert.h>
#include <stdio.h>
#include "../native/fullscreen_trick_bar.h"

static uint8_t screen[1024],menu[1024],widget[1100],event[64],manager[128];
static void *current;
static int key,dispatches,shows,releases,position,speed,deadline;
static int change_current,remove_widget,hide_bar,paused;

static void original_dispatch(void *self,void *ev)
{
    assert(self==screen || !self);assert(ev==event || !ev);dispatches++;
    /* A real transport action changes state exactly once before display. */
    position+=7;speed=key;deadline=123;
    if(key==28 && paused)paused=0;
    if(change_current)current=menu;
    if(remove_widget){void *empty=NULL;memcpy(screen+TRICK_BAR_REPLAY_OFFSET,&empty,sizeof empty);}
    if(hide_bar)widget[TRICK_BAR_ACTIVE_OFFSET]=0;
}
static int key_code(const void *ev){assert(ev==event);return key;}
static void current_screen(void **out){*out=current;}
static void key_manager(void **out){*out=manager;}
static void release(void *value){assert(value==current || value==manager);releases++;}
static void display(void *value)
{
    assert(value==widget);assert(dispatches==1);assert(position==7);assert(speed==key);
    assert(!widget[TRICK_BAR_ACTIVE_OFFSET]);shows++;
    widget[TRICK_BAR_ACTIVE_OFFSET]=1;deadline=456; /* Original fadeout callback. */
}
static void reset(int code)
{
    memset(screen,0,sizeof screen);memset(menu,0,sizeof menu);
    memset(widget,0,sizeof widget);memset(event,0,sizeof event);
    memset(manager,0,sizeof manager);void *focus=screen;
    memcpy(manager+TRICK_BAR_FOCUS_ROOT_OFFSET,&focus,sizeof focus);
    void *replay=widget;memcpy(screen+TRICK_BAR_REPLAY_OFFSET,&replay,sizeof replay);
    current=screen;key=code;dispatches=shows=releases=position=speed=deadline=0;
    change_current=remove_widget=hide_bar=paused=0;
    fullscreen_trick_bar_ops=(struct FullscreenTrickBarOps){original_dispatch,key_code,current_screen,key_manager,release,display};
}
int main(void)
{
    const int controls[]={28,29,30,31,32,35,36};
    for(unsigned i=0;i<sizeof controls/sizeof *controls;i++) {
        reset(controls[i]);fullscreen_trick_bar_dispatch(screen,event);
        assert(dispatches==1 && shows==1 && releases==2 && deadline==456);
        reset(controls[i]);widget[TRICK_BAR_ACTIVE_OFFSET]=1;
        fullscreen_trick_bar_dispatch(screen,event);
        assert(dispatches==1 && shows==0 && deadline==123);
        reset(controls[i]);current=menu;fullscreen_trick_bar_dispatch(screen,event);
        assert(dispatches==1 && shows==0 && releases==1);
        reset(controls[i]);current=NULL;fullscreen_trick_bar_dispatch(screen,event);
        assert(dispatches==1 && shows==0 && releases==0);
        /* Crucial HD-menu case: SiHost retains the fullscreen object while
         * its key root is cleared. Do not expose a bar over the miniplayer. */
        reset(controls[i]);void *none=NULL;
        memcpy(manager+TRICK_BAR_FOCUS_ROOT_OFFSET,&none,sizeof none);
        fullscreen_trick_bar_dispatch(screen,event);
        assert(dispatches==1 && shows==0 && releases==2);
        reset(controls[i]);void *other=menu;
        memcpy(manager+TRICK_BAR_FOCUS_ROOT_OFFSET,&other,sizeof other);
        fullscreen_trick_bar_dispatch(screen,event);
        assert(dispatches==1 && shows==0 && releases==2);
        reset(controls[i]);int released=1;memcpy(event+8,&released,4);
        fullscreen_trick_bar_dispatch(screen,event);assert(dispatches==1 && shows==0 && releases==0);
    }
    /* No fabricated key or navigation, even when dispatch changes ownership. */
    reset(31);change_current=1;fullscreen_trick_bar_dispatch(screen,event);assert(shows==0);
    reset(31);remove_widget=1;fullscreen_trick_bar_dispatch(screen,event);assert(shows==0);
    reset(28);widget[TRICK_BAR_ACTIVE_OFFSET]=1;hide_bar=1;
    fullscreen_trick_bar_dispatch(screen,event);
    assert(dispatches==1 && shows==0 && releases==2 && !widget[TRICK_BAR_ACTIVE_OFFSET]);
    assert(position==7 && speed==28 && deadline==123);
    /* Native Play from pause resumes without taking its visible bar away. */
    reset(28);paused=1;widget[TRICK_BAR_ACTIVE_OFFSET]=1;
    fullscreen_trick_bar_dispatch(screen,event);
    assert(dispatches==1 && !paused && shows==0 && widget[TRICK_BAR_ACTIVE_OFFSET]);
    assert(position==7 && speed==28 && deadline==123);
    for(int other=0;other<=244;other++)if(!fullscreen_trick_bar_transport(other)) {
        reset(other);fullscreen_trick_bar_dispatch(screen,event);assert(dispatches==1 && shows==0);
    }
    reset(28);fullscreen_trick_bar_dispatch(screen,NULL);assert(dispatches==1 && shows==0);
    reset(28);fullscreen_trick_bar_dispatch(NULL,event);assert(dispatches==1 && shows==0);
    puts("fullscreen original replay-bar controls: PASS");return 0;
}
