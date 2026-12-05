/* One additional original firmware spinner in My Shows Options. The stock
 * view, focus/navigation, fonts, Use Options and Cancel are retained. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>

struct Text {int length;const char *data;};
static void (*post_transition)(void *,void *);
static void (*collect_options)(void *,void *);
static void *year_spinner;
static int opened_year;
static int year_changed;
static void (*save_main_options)(void *,void *);
static uintptr_t method(void *object,unsigned offset)
{return *(uintptr_t *)(*(uintptr_t *)object+offset);}
static int read_year(void)
{
    FILE *file=fopen("/etc/opente3-myshows-release-year","r");
    if(!file)return 0;
    int result=fgetc(file)=='1';fclose(file);return result;
}
static void add_year_option(void *out,void *view)
{
    post_transition(out,view);
    void *volatile values=NULL,*volatile spinner=NULL;
    void *unused=NULL,*none=NULL;struct Text label,yes,no;
    void (*text)(struct Text *,const char *)=(void *)0x3386e30;
    text(&label,"Show release year:");text(&yes,"Yes");text(&no,"No");
    /* These are the original Array<String> factory and push functions used
     * by this very options controller. They allocate GC-managed strings. */
    ((void (*)(void **,int,int))0x6b2f94)((void **)&values,0,0);
    ((void *(*)(void **,struct Text *))0x708ea8)((void **)&values,&yes);
    ((void *(*)(void **,struct Text *))0x708ea8)((void **)&values,&no);
    ((void (*)(void **,void *,struct Text *,void **))0x2ab8c68)(
        (void **)&spinner,view,&label,&none);
    /* Factory returns ITextSpinner: call its interface, never concrete ABI. */
    ((void (*)(void **,void *,void **,void **))method((void *)spinner,560))(
        &unused,(void *)spinner,(void **)&values,&none);
    opened_year=read_year();
    ((void (*)(void *,int))method((void *)spinner,528))((void *)spinner,!opened_year);
    year_spinner=(void *)spinner;
    /* Preserve the stock spoken/focus grouping for this new native control. */
    void *volatile group=NULL;
    ((void (*)(void **))0xc97b50)((void **)&group);
    void *button=NULL,*source=(void *)spinner;
    ((void (*)(void **,void **))0xe0730c)(&button,&source);
    ((void (*)(void **,void *,void **))method((void *)group,152))(&unused,(void *)group,&button);
    ((void (*)(void **,void *))method((void *)group,156))(&unused,(void *)group);
    fprintf(stderr,"OPENTE3_MYSHOWS_YEAR_OPTION shown=%d\n",opened_year);
}
static void save_year_option(void *out,void *controller)
{
    if(year_spinner){
        int selected=((int (*)(void *))method(year_spinner,524))(year_spinner);
        if(selected==0 || selected==1){
            int enabled=selected==0;
            FILE *file=fopen("/etc/opente3-myshows-release-year","w");
            if(file){fputs(enabled?"1\n":"0\n",file);fclose(file);
                year_changed=enabled!=opened_year;
                fprintf(stderr,"OPENTE3_MYSHOWS_YEAR_SAVED enabled=%d changed=%d\n",enabled,enabled!=opened_year);}
        }
        year_spinner=NULL;
    }
    collect_options(out,controller);
}
static void refresh_myshows(void *out,void *controller)
{
    save_main_options(out,controller);
    if(year_changed){
        /* Original saveMyShowsOptions uses this flag when a display option
         * changes, rebuilding the list when the native overlay closes. */
        year_changed=0;void *unused=NULL;
        ((void (*)(void **,void *))0x19e75a8)(&unused,controller);
        fprintf(stderr,"OPENTE3_MYSHOWS_YEAR_REFRESH requested=1\n");
    }
}
__attribute__((constructor)) static void install_myshows_options(void)
{
    if(!getenv("OPENTE3_LINUX_USER") ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore7myshows29MyShowsOptionsOverlayView_obj5__newEv")!=0x19c340c ||
       (uintptr_t)dlsym(RTLD_DEFAULT,"_ZN6StringC1EPKc")!=0x3386e30)return;
    if((uintptr_t)dlsym(RTLD_DEFAULT,"_ZN3com4tivo6encore7myshows31MyShowsMainScreenController_obj11refreshListEv")!=0x19e75a8)return;
    uintptr_t slots[]={0x4856974,0x4858a40,0x484e110,0x48598c8,0x4a98b00,0x4bf355c,0x4c03188};
    uintptr_t originals[]={0x19c3e04,0x19d3a60,0x19ed498,0x19ed498,0x19ed498,0x19ed498,0x19ed498};
    uintptr_t replacements[]={(uintptr_t)add_year_option,(uintptr_t)save_year_option,
        (uintptr_t)refresh_myshows,(uintptr_t)refresh_myshows,(uintptr_t)refresh_myshows,
        (uintptr_t)refresh_myshows,(uintptr_t)refresh_myshows};
    for(unsigned i=0;i<7;i++)if(*(uintptr_t *)slots[i]!=originals[i])return;
    post_transition=(void *)originals[0];collect_options=(void *)originals[1];
    save_main_options=(void *)originals[2];
    uintptr_t page=(uintptr_t)sysconf(_SC_PAGESIZE);
    for(unsigned i=0;i<7;i++){
        if(mprotect((void *)(slots[i]&~(page-1)),page,PROT_READ|PROT_WRITE))return;
        *(uintptr_t *)slots[i]=replacements[i];
    }
    fprintf(stderr,"OPENTE3_MYSHOWS_YEAR_OPTION installed=1\n");
}
