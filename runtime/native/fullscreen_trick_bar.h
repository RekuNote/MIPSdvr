/* Original Premiere replay-bar ABI. Keep key handling in the firmware. */
#ifndef OPENTE3_FULLSCREEN_TRICK_BAR_H
#define OPENTE3_FULLSCREEN_TRICK_BAR_H
#include <stdint.h>
#include <string.h>

enum { TRICK_BAR_REPLAY_OFFSET=0x218, TRICK_BAR_ACTIVE_OFFSET=0x210,
       TRICK_BAR_FOCUS_ROOT_OFFSET=0x20 };
struct FullscreenTrickBarOps {
    void (*dispatch)(void *,void *);
    int (*key_code)(const void *);
    void (*current_screen)(void **);
    void (*key_manager)(void **);
    void (*release)(void *);
    void (*force_display)(void *);
};
static struct FullscreenTrickBarOps fullscreen_trick_bar_ops;

static int fullscreen_trick_bar_transport(int key)
{
    /* IrDevice::EventToString's original indexed table, not SDL keycodes. */
    return (key>=28 && key<=32) || key==35 || key==36;
}

static void fullscreen_trick_bar_dispatch(void *screen,void *event)
{
    const struct FullscreenTrickBarOps *ops=&fullscreen_trick_bar_ops;
    int press=0,transport=0,play_was_visible=0;
    if(screen && event && ops->key_code) {
        int type;memcpy(&type,(const uint8_t *)event+8,sizeof type);
        press=type==0;
        if(press) {
            const int key=ops->key_code(event);
            transport=fullscreen_trick_bar_transport(key);
            if(key==28) {
                void *replay=NULL;
                memcpy(&replay,(const uint8_t *)screen+TRICK_BAR_REPLAY_OFFSET,sizeof replay);
                play_was_visible=replay && ((const uint8_t *)replay)[TRICK_BAR_ACTIVE_OFFSET];
            }
        }
    }
    /* Exactly one original dispatch, unchanged event, speed and return path.
     * Show afterwards: revealing a bar must not change which native control
     * receives the transport action or turn pause into an extra Play key. */
    ops->dispatch(screen,event);
    if(!press || !transport || !ops->current_screen || !ops->key_manager || !ops->release ||
       !ops->force_display)return;
    void *current=NULL;ops->current_screen(&current);
    const int fullscreen=current==screen;
    if(current)ops->release(current);
    if(!fullscreen)return;
    /* SiHost retains GetScreen while HD menus own the display. Its original
     * EnterScreen sets the focus root to this screen, and ExitScreen clears
     * it before handing over to Haxe. A retained screen alone is not enough. */
    void *manager=NULL,*focus=NULL;ops->key_manager(&manager);
    if(manager) {
        memcpy(&focus,(const uint8_t *)manager+TRICK_BAR_FOCUS_ROOT_OFFSET,sizeof focus);
        ops->release(manager);
    }
    if(focus!=screen)return;
    /* Play dismisses an already-visible bar in the original handler. Do not
     * undo that dismissal by treating its now-hidden widget as a new reveal. */
    if(play_was_visible)return;
    void *replay=NULL;
    memcpy(&replay,(const uint8_t *)screen+TRICK_BAR_REPLAY_OFFSET,sizeof replay);
    if(!replay || ((const uint8_t *)replay)[TRICK_BAR_ACTIVE_OFFSET])return;
    /* ForceDisplay uses this widget's native SetActive/Layout and
     * ResetFadeoutTimeout. Already-visible bars retain their native timer. */
    ops->force_display(replay);
}
#endif
