"""Exercise the native discovery decoration wrappers without firmware or mounts."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]


class DiscoveryWinePolicy(unittest.TestCase):
    def test_card_background_stays_visible_while_only_wine_shadow_uses_native_flag(self):
        source = (PROJECT / 'native/discovery_refresh.c').read_text()
        wrappers = source[source.index('static void (*original_background)'):
                          source.index('struct Refresh {')]
        fixture = r'''
#include <assert.h>
#include <stdio.h>
#include <string.h>
static const char *theme;
static char *test_getenv(const char *name){
 assert(!strcmp(name,"OPENTE3_UI_THEME"));return (char *)theme;
}
#define getenv test_getenv
''' + wrappers + r'''
#undef getenv
static int background_calls,shadow_calls,expected_shadow;
static char out,self,color;
static void background(void *o,void *s,void *c,int visible){
 assert(o==&out && s==&self && c==&color && visible==1);
 background_calls++;
}
static int shadow(void *s,int visible){
 assert(s==&self && visible==expected_shadow);shadow_calls++;return 37;
}
int main(void){
 original_background=background;original_shadow=shadow;
 const char *themes[]={NULL,"blue","wine_red","wine","","unknown"};
 for(unsigned i=0;i<sizeof themes/sizeof *themes;i++){
  theme=themes[i];
  for(int native=0;native<=1;native++){
   expected_shadow=i==2 ? native : 1;
   discovery_background(&out,&self,&color,native);
   assert(discovery_shadow(&self,native)==37);
  }
 }
 assert(background_calls==12 && shadow_calls==12);
 puts("Discovery card background visible, Wine shadow native and Blue override passed.");
 return 0;
}
'''
        compiler = os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').exists():
            compiler = 'C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler, 'A C compiler is required for the native policy fixture')
        env = dict(os.environ, PATH=str(Path(compiler).parent) + os.pathsep + os.environ.get('PATH', ''))
        with tempfile.TemporaryDirectory(prefix='discovery-policy-') as folder:
            path = Path(folder) / 'policy.c'
            target = Path(folder) / ('policy.exe' if os.name == 'nt' else 'policy')
            path.write_text(fixture)
            subprocess.run([compiler, '-std=c11', '-Wall', '-Wextra', '-Werror', str(path), '-o', str(target)],
                           env=env, check=True, capture_output=True, text=True)
            result = subprocess.run([str(target)], env=env, check=True, capture_output=True, text=True)
            self.assertIn('Discovery card background visible, Wine shadow native and Blue override passed.', result.stdout)


if __name__ == '__main__':
    unittest.main()
