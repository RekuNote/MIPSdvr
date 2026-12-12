#define OPENTE3_MINIPLAYER_MASK_TEST
#include "../native/miniplayer_mask.c"
#include <assert.h>
#include <math.h>
#include <stdio.h>

struct Point {double x,y;};
static struct Point current;
static unsigned clears,fills,moves,lines,curves,ends;
static void clear(void *out,void *graphics)
{(void)out;assert(graphics==(void *)1);clears++;}
static void end(void *out,void *graphics)
{(void)out;(void)graphics;ends++;}
static void fill(void *out,void *graphics,int colour,const struct NullAlpha *alpha)
{(void)out;(void)graphics;assert(colour==0 && !alpha->null && alpha->value==0.0);fills++;}
static void move(void *out,void *graphics,double x,double y)
{(void)out;(void)graphics;assert(x==0 && y==0);current=(struct Point){x,y};moves++;}
static void line(void *out,void *graphics,double x,double y)
{(void)out;(void)graphics;assert(x>=0 && x<=368 && y>=0 && y<=207);current=(struct Point){x,y};lines++;}
static void curve(void *out,void *graphics,double cx,double cy,double x,double y)
{
    (void)out;(void)graphics;
    assert(x>=0 && x<=4 && y>=203 && y<=207);
    for(unsigned i=0;i<=100;i++){
        double t=i/100.0,u=1-t;
        double px=u*u*current.x+2*u*t*cx+t*t*x;
        double py=u*u*current.y+2*u*t*cy+t*t*y;
        assert(fabs(hypot(px-4,py-203)-4)<0.002);
    }
    current=(struct Point){x,y};curves++;
}
int main(void)
{
    assert(wine_miniplayer("wine_red",368,207));
    assert(!wine_miniplayer("blue",368,207));
    assert(!wine_miniplayer(NULL,368,207));
    assert(!wine_miniplayer("wine_red",1280,720));
    assert(!wine_miniplayer("wine_red",369,208));
    assert(!wine_miniplayer("wine_red",369,209));
    struct ApertureGraphics api={clear,end,fill,move,line,curve};
    rounded_aperture(&api,(void *)1,368,207);
    assert(clears==1 && fills==1 && moves==1 && lines==4 && curves==4 && ends==1);
    assert(current.x==0 && current.y==0);
    puts("native aperture preserved, Wine preview only, circular corner within 0.002px");
    return 0;
}
