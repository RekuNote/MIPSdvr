/* Only production firmware service addresses are substituted. The actual
 * scope, failed/recovered state and original callback ordering run below. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#ifdef _WIN32
typedef int pthread_mutex_t;
#define PTHREAD_MUTEX_INITIALIZER 0
static int pthread_mutex_lock(pthread_mutex_t *lock){assert(!*lock);*lock=1;return 0;}
static int pthread_mutex_unlock(pthread_mutex_t *lock){assert(*lock);*lock=0;return 0;}
#else
#include <pthread.h>
#endif
static void *fixture_pointer(uint32_t value);
#define SIGNAL_RECOVERY_POINTER(value) fixture_pointer(value)
#define OPENTE3_SIGNAL_RECOVERY_TEST 1
#ifndef OPENTE3_SIGNAL_RECOVERY_SOURCE
#define OPENTE3_SIGNAL_RECOVERY_SOURCE "../native/live_signal_recovery.c"
#endif
#include OPENTE3_SIGNAL_RECOVERY_SOURCE

static unsigned char watch[1100],other[1100],status[64];
static int widget,notice,signal_calls,show_calls,play_calls,hide_calls,leave_failed;
static void *fixture_pointer(uint32_t value){assert(value==123);return &widget;}
static void word(void *object,unsigned offset,uint32_t value)
{memcpy((char *)object+offset,&value,4);}
static void input(uint64_t value){memcpy(status+16,&value,8);}
static unsigned long kind(const void *object){return signal_recovery_word(object,0);}
static int hide(void *self){assert(self==watch || self==other);hide_calls++;notice=0;return 73;}
static int signal_status(void *self,void *value)
{
    assert(value==status);signal_calls++;
    unsigned state=signal_recovery_word(value,36);
    ((unsigned char *)self)[848]=state!=3 || leave_failed;
    if(state==3)hide(self);return 71;
}
static int show(void *self,void *value)
{assert((self==watch || self==other) && value==status);show_calls++;notice=13;return 72;}
static int playinfo(void *self,void *info)
{assert((self==watch || self==other) && info==&widget);play_calls++;return 74;}
static int visible(void *self,int id){assert(self==&widget);return notice==id;}
static void signal(unsigned state)
{word(status,36,state);assert(recover_signal_status(watch,status)==71);}
int main(void)
{
    original_signal_status=signal_status;original_show_signal=show;
    original_signal_playinfo=playinfo;original_hide_signal=hide;
    original_signal_visible=visible;signal_recovery_kind=kind;
    word(watch,588,123);word(other,588,123);word(status,0,170297);input(2);
    /* An advancing picture without any original ACCESS_LOCK remains a real
       signal failure. Neither it nor an unknown watch authorizes hiding. */
    notice=13;assert(recover_signal_playinfo(watch,&widget)==74);assert(notice==13 && !hide_calls);
    word(status,36,1);assert(recover_signal_show(watch,status)==72);assert(show_calls==1);
    signal(1);assert(watch[848] && !signal_recovery_allowed(watch,NULL));
    assert(recover_signal_show(watch,status)==72 && show_calls==2);
    assert(recover_signal_playinfo(watch,&widget)==74 && notice==13);
    /* The original callback establishes recovery and clears its own flag. */
    signal(3);assert(!watch[848] && !notice && hide_calls==1);
    /* A queued old failure on the SAME input cannot display V53 afterward. */
    word(status,36,1);assert(recover_signal_show(watch,status)==73);
    assert(show_calls==2 && hide_calls==2 && !notice);
    /* A delayed display already committed after recovery is cleared through
       the original helper on the next native player update. */
    notice=13;assert(recover_signal_playinfo(watch,&widget)==74);assert(!notice && hide_calls==3);
    notice=50;recover_signal_playinfo(watch,&widget);assert(!notice && hide_calls==4);
    notice=11;recover_signal_playinfo(watch,&widget);assert(!notice && hide_calls==5);
    notice=54;recover_signal_playinfo(watch,&widget);assert(notice==54 && hide_calls==5);
    /* Another input, another watch, unknown status kinds and a currently set
       native failure flag retain original behavior. */
    input(3);assert(recover_signal_show(watch,status)==72 && show_calls==3);
    input(2);assert(recover_signal_show(other,status)==72 && show_calls==4);
    word(status,0,170698);assert(recover_signal_show(watch,status)==72 && show_calls==5);
    word(status,0,170297);watch[848]=1;
    assert(recover_signal_show(watch,status)==72 && show_calls==6);
    assert(recover_signal_playinfo(watch,&widget)==74 && notice==13);
    /* Fresh original LOST/SIGNAL/DATA updates revoke recovery immediately. */
    for(unsigned state=0;state<3;state++){
        signal(3);signal(state);int before=hide_calls;
        assert(recover_signal_show(watch,status)==72);
        recover_signal_playinfo(watch,&widget);assert(notice==13 && hide_calls==before);
    }
    leave_failed=1;signal(3);notice=13;
    word(status,36,1);int before=hide_calls;
    assert(recover_signal_show(watch,status)==72);
    recover_signal_playinfo(watch,&widget);assert(hide_calls==before && notice==13);
    assert(signal_calls==9 && play_calls==11);
    puts("V53 recovery preserves native failures and clears only stale notices after original ACCESS_LOCK.");
    return 0;
}
