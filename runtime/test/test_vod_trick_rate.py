"""Exercise the real native interposer with a recording firmware fixture."""
from pathlib import Path
import subprocess
import tempfile


def main():
    project = Path(__file__).resolve().parent.parent
    source = (project / "native/jellyfin_media.c").read_text()
    start = source.index("int jellyfin_vod_trick_mode(")
    end = source.index("/* The 2021 wrapper", start)
    fixture = r'''
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static int active, calls, last_result;
static unsigned last_mode;
static long last_rate;
static char object;
static int jellyfin_vod_active(void){return active;}
static int firmware_set(void *self,unsigned mode,long rate)
{
    assert(self==&object);calls++;last_mode=mode;last_rate=rate;
    return last_result;
}
static void *firmware_symbol(const char *library,const char *name)
{
    assert(!strcmp(library,"/lib/plugins/mediacontrol/dynTvFfMpegPluginMediaControlProvider.so"));
    assert(!strcmp(name,"_ZN19TvTrickplayEmulator7SetModeENS_9TrickModeEl"));
    return (void*)firmware_set;
}
'''
    fixture += source[start:end]
    fixture += r'''
int main(void)
{
    static const long rates[]={0,300,-300,1800,-1800,6000,-6000};
    for(active=0;active<=1;active++)
        for(unsigned mode=0;mode<=13;mode++)
            for(unsigned i=0;i<sizeof rates/sizeof rates[0];i++){
                long wanted=rates[i];
                if(active && !wanted && (mode==4 || mode==7))wanted=mode==4?300:-300;
                for(int failure=0;failure<=1;failure++){
                    int before=calls;last_result=failure?0xffff:0;
                    assert(jellyfin_vod_trick_mode(&object,mode,rates[i])==last_result);
                    assert(calls==before+1 && last_mode==mode && last_rate==wanted);
                }
            }
    puts("VOD native rate: first FF/REW use 3x; explicit rates, other modes, non-VOD and firmware results preserved.");
    return 0;
}
'''
    with tempfile.TemporaryDirectory(prefix="vod-trick-rate-test-") as folder:
        c = Path(folder) / "fixture.c"
        output = Path(folder) / "fixture"
        c.write_text(fixture)
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", str(c), "-o", str(output)], check=True)
        subprocess.run([str(output)], check=True)


if __name__ == "__main__":
    main()
