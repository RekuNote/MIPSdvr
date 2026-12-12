#include <assert.h>
#include <stdio.h>
#define OPENTE3_MINIPLAYER_APERTURE_TEST
#include "../native/miniplayer_aperture.c"
static int step,object;
static void clear(void *out,void *self){assert(out && self==&object);assert(step++==0);}
static void begin(void *out,void *self,int colour,const struct MiniAlpha *alpha)
{assert(out && self==&object && colour==0 && !alpha->null && alpha->value==0);assert(step++==1);}
static void rectangle(void *out,void *self,double x,double y,double width,double height)
{assert(out && self==&object);assert(step++==2);assert(x==-1 && y==-1 && width==371 && height==209);}
static void end(void *out,void *self){assert(out && self==&object);assert(step++==3);}
int main(void)
{
    assert(mini_wine_rectangle("wine_red",368,207));
    assert(!mini_wine_rectangle("blue",368,207));assert(!mini_wine_rectangle(NULL,368,207));
    assert(!mini_wine_rectangle("wine_red",1280,720));assert(!mini_wine_rectangle("wine_red",369,208));
    assert(!mini_wine_rectangle("wine_red",0,0));
    const struct MiniGraphics api={clear,begin,rectangle,end};mini_draw_aperture(&api,&object);
    assert(step==4);puts("original square aperture fills exact measured rim; Blue/fullscreen unchanged");return 0;
}
