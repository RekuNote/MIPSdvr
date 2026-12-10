/* Add one owned original button/plugin after Central's original transition.
 * All addresses are from the pinned tcdui; no stock menu enum is replaced.
 * The existing Apps entry remains available until actual Find/Back QA passes. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>
#include "find_torrents.h"

struct FTText {int length;const char *data;};
struct FTBool {unsigned char is_null,value;};
static void *(*ft_original_post)(void **,void *,void **);
static __thread int ft_busy;

static void *ft_real(void *object)
{
    if(!object)return NULL;
    return ((void *(*)(void *))(*(uintptr_t **)object)[0x10/4])(object);
}

static void *ft_view(void *controller)
{
    if(!controller || *(uintptr_t *)controller!=0x48b9f50u)return NULL;
    void *view=NULL;
    ((void (*)(void **,void *))(*(uintptr_t **)controller)[0x2cc/4])(&view,controller);
    view=ft_real(view);
    return view && *(uintptr_t *)view==0x48b71b8u?view:NULL;
}

static void *ft_creator(void *controller)
{
    void *view=ft_view(controller);if(!view)return NULL;
    void *map=((void **)view)[0xf0/4];if(!map)return NULL;
    void *key=NULL,*value=NULL,*creator=NULL;
    /* The original Find key is an Int, boxed by the original Dynamic ctor. */
    ((void (*)(void **,int))0x337d258)(&key,*(int *)0x4d45b74u);
    ((void (*)(void **,void *,void **))(*(uintptr_t **)map)[0x9c/4])(&value,map,&key);
    if(!value)return NULL;
    ((void (*)(void **,void **))0x1ddb978)(&creator,&value);
    creator=ft_real(creator);
    return creator && *(uintptr_t *)creator==0x49d0360u?creator:NULL;
}

static int ft_contains(void *creator,const char *name)
{
    if(!creator || *(uintptr_t *)creator!=0x49d0360u)return -1;
    void *array=((void **)creator)[2];if(!array)return -1;
    int count=((int *)array)[1];
    if(count<0 || count>128 || (count && !((void **)array)[3]))return -1;
    size_t length=strlen(name);
    for(int i=0;i<count;i++){
        void *entry=NULL;
        ((void (*)(void **,void *,int))0x6a49fc)(&entry,array,i);
        entry=ft_real(entry);
        /* appendPlugin wraps a plugin in this original ComposedPlugin and
         * retains it in creator+8. Other stock records (e.g. headings) stay. */
        if(!entry || *(uintptr_t *)entry!=0x49d0080u)continue;
        void *plugin=ft_real(((void **)entry)[1]);
        if(!plugin || *(uintptr_t *)plugin!=0x46d4778u)continue;
        struct FTText *id=(struct FTText *)((char *)plugin+4);
        if(id->length==(int)length && id->data && !memcmp(id->data,name,length))return 1;
    }
    return 0;
}

static void *ft_data(const char *json)
{
    struct FTText text={0},empty={0};
    void *volatile trio=NULL,*volatile binding=NULL;void *null=NULL;
    ((void (*)(struct FTText *,const char *))0x3386e30)(&text,json);
    ((void (*)(void **,struct FTText *,int))0x251ea50)((void **)&trio,&text,0);
    if(!trio)return NULL;
    ((void (*)(struct FTText *,const char *))0x3386e30)(&empty,"");
    ((void (*)(void **,void **,struct FTText *,void **))0x249ec10)
        ((void **)&binding,(void **)&trio,&empty,&null);
    return binding;
}

static void *ft_button(void *controller,const char *name,void *data)
{
    void *volatile highlighter=NULL,*volatile listener=NULL,*volatile button=NULL;
    struct FTText label={0};
    /* Exactly the stock TV Guide menu button's highlighter/font factory. */
    ((void (*)(void **,void *))0x1e10b98)((void **)&highlighter,controller);
    ((void (*)(void **,void *))0x1e06b38)((void **)&listener,controller);
    if(!highlighter || !listener)return NULL;
    ((void (*)(struct FTText *,const char *))0x3386e30)(&label,name);
    ((void (*)(void **,void *,void **,struct FTText *,void **,void **))0x1e1426c)
        ((void **)&button,controller,(void **)&highlighter,&label,&data,(void **)&listener);
    return button;
}

static void *ft_plugin(void *controller,const char *name,void *button)
{
    void *volatile array=NULL,*volatile component=NULL,*volatile plugin=NULL;
    struct FTText id={0};
    ((void (*)(void **,int,int))0x93b584)((void **)&array,0,0);
    ((void (*)(void **,void **))0xa4bf08)((void **)&component,&button);
    if(!array || !component)return NULL;
    ((int (*)(void *,void **))0x93a984)(array,(void **)&component);
    ((void (*)(struct FTText *,const char *))0x3386e30)(&id,name);
    ((void (*)(void **,void *,struct FTText *,void **))0x1e11494)
        ((void **)&plugin,controller,&id,(void **)&array);
    return plugin;
}

static int ft_append(void *controller,void *plugin)
{
    void *view=ft_view(controller),*unused=NULL;if(!view)return 0;
    struct FTBool heading={0,0}; /* One item; no additional section heading. */
    ((void (*)(void **,void *,void **,struct FTBool *))0x1dca4e4)(&unused,view,&plugin,&heading);
    return 1;
}

static const struct FTNative ft_native={ft_creator,ft_contains,ft_data,ft_button,ft_plugin,ft_append};

static void *ft_post(void **out,void *controller,void **direction)
{
    ft_original_post(out,controller,direction);
    if(ft_busy)return out;
    const char *path=getenv("OPENTE3_FIND_TORRENTS");if(!path)return out;
    FILE *file=fopen(path,"rb");if(!file)return out;
    char label[161];int valid=ft_label(file,label);fclose(file);
    if(!valid)return out;
    ft_busy=1;
    int result=ft_insert(controller,label,&ft_native);
    ft_busy=0;
    if(result==1)fprintf(stderr,"OPENTE3_FIND_TORRENTS_APPEND native=1\n");
    return out;
}

__attribute__((constructor)) static void ft_install(void)
{
    if(!getenv("OPENTE3_LINUX_USER") || getenv("OPENTE3_APPS_REORG"))return;
    const char *path=getenv("OPENTE3_FIND_TORRENTS");
    if(!path || strcmp(path,"/etc/opente3-find-torrents/entry"))return;
    if((uintptr_t)dlsym(RTLD_DEFAULT,
       "_ZN3com4tivo6applib9templates24BaseScreenController_obj16doPostTransitionEN2hx9ObjectPtrINS0_4iris9framework23TransitionDirection_objEEE")!=0x2b349e8u ||
       (uintptr_t)dlsym(RTLD_DEFAULT,
       "_ZN3com4tivo4core4trio22BindableTrioObject_obj5__newEN2hx9ObjectPtrINS2_15ITrioObject_objEEE6String7Dynamic")!=0x249ec10u)return;
    static const struct {uintptr_t address,value;} signatures[]={
        {0x1e1b9e8u,0x3c1c02d9u},{0x1e1b9ecu,0x279c412cu},{0x1e1b9f0u,0x0399e021u},
        {0x48b9f50u+0x30cu,0x1e1426cu},{0x48b9f50u+0x32cu,0x1e11494u},
        {0x48b9f50u+0x35cu,0x1e10b98u},{0x48b9f50u+0x2e4u,0x1e227c0u},
        {0x49d0360u+0x98u,0x2835050u},{0x48b71b8u+0x3e4u,0x1dca4e4u}};
    for(unsigned i=0;i<sizeof signatures/sizeof signatures[0];i++)
        if(*(uint32_t *)signatures[i].address!=signatures[i].value)return;
    static const uintptr_t slots[]={0x4219e38u,0x48ba000u};
    for(unsigned i=0;i<2;i++)if(*(uintptr_t *)slots[i]!=0x1e1b9e8u)return;
    long size=sysconf(_SC_PAGESIZE);if(size<=0)return;
    for(unsigned i=0;i<2;i++)
        if(mprotect((void *)(slots[i]&~((uintptr_t)size-1)),(size_t)size,PROT_READ|PROT_WRITE))return;
    ft_original_post=(void *)0x1e1b9e8u;
    for(unsigned i=0;i<2;i++)*(uintptr_t *)slots[i]=(uintptr_t)ft_post;
    fprintf(stderr,"OPENTE3_FIND_TORRENTS_HOOK slots=2\n");
}
