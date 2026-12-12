"""Retired app catalogue/launch paths leave custom app providers untouched."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

PROJECT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(PROJECT/'tools'))
import native_apps,youtube_app
from jellyfin_ondemand import OnDemand
from mips_elf import MipsElf


class NativeAppVisibility(unittest.TestCase):
    def setUp(self):
        for name,value in (('available',True),('updating',False)):
            context=patch.object(youtube_app,name,return_value=value);context.start();self.addCleanup(context.stop)

    def test_present_firmware_and_opted_in_old_netflix_do_not_create_entries(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);originals={}
            for _,_,_,required,icon in native_apps.APPS:
                for name in (*required,*([icon] if icon else [])):
                    path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'original-fixture');originals[path]=path.read_bytes()
            with patch.object(native_apps,'custom_netflix_elements',side_effect=AssertionError('No retired frontend fallback')):
                for area in native_apps.AREAS:self.assertEqual(native_apps.ui_elements(area,root),[])
            for path,raw in originals.items():self.assertEqual(path.read_bytes(),raw)

    def test_all_historical_native_and_research_ids_resolve_empty_without_fallback(self):
        ids=['tivo:ue.'+str(2147482900+area*10+app) for area in range(2) for app in range(3)]
        ids+=['tivo:ue.2147482890','tivo:ue.2147482891']
        for identity in ids:
            request={'type':'uiElementSearch','uiElementId':identity}
            self.assertTrue(native_apps.ui_request(request));self.assertEqual(native_apps.ui_reply(request),[])
        self.assertFalse(native_apps.ui_request({'type':'uiElementSearch','uiElementId':'tivo:ue.unrelated-settings'}))

    def demand(self):
        demand=OnDemand.__new__(OnDemand);demand.lock=threading.RLock();return demand

    def test_actual_on_demand_reply_exposes_only_custom_youtube_in_all_four_app_areas(self):
        demand=self.demand()
        for area in youtube_app.AREAS:
            request={'type':'uiElementSearch','displayArea':area}
            self.assertTrue(demand.handles(request))
            reply=demand.reply(request)
            self.assertEqual([row['action']['uri'] for row in reply['uiElement']],['opentivo:youtube'])

    def test_mixed_cached_id_batch_keeps_youtube_and_drops_retired_ids(self):
        request={'type':'uiElementSearch','uiElementId':['tivo:ue.2147482900','tivo:ue.2147482911','tivo:ue.2147482890',
                                                     'tivo:ue.'+youtube_app.AREAS['myShowsOptionalFolders']]}
        reply=self.demand().reply(request)
        self.assertEqual([row['action']['uri'] for row in reply['uiElement']],['opentivo:youtube'])

    def test_independent_future_android_provider_rows_are_not_allowlist_filtered(self):
        rows=[dict(uiElementId='tivo:ue.custom-youtube',action={'uri':'opentivo:youtube'}),
              dict(uiElementId='tivo:ue.custom-android',action={'uri':'opentivo:android:org.example.tv'})]
        with patch.object(youtube_app,'ui_reply',return_value=rows):
            reply=self.demand().reply({'type':'uiElementSearch','displayArea':'appsMenu'})
        self.assertEqual(reply['uiElement'],rows)

    def test_actual_mind_apps_aggregation_does_not_restore_stock_catalogue(self):
        from jellyfin_mind import JellyfinMind
        mind=JellyfinMind.__new__(JellyfinMind);mind._torrents=SimpleNamespace(ui_elements=lambda:[])
        reply=mind.reply({'type':'uiElementSearch','displayArea':'showcasesAndAppsRightPaneOptions'})
        self.assertEqual([row['action']['uri'] for row in reply['uiElement']],['opentivo:youtube'])

    def test_existing_original_native_start_and_back_abi_are_retained(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))
        elf=MipsElf((firmware/'tvbin/haxeapps/tivo_tcdui/tcdui').read_bytes())
        for index,word in {12:0x8ca20054,14:0x14400008,17:0x8c590238,22:0xae620054}.items():
            self.assertEqual(struct.unpack('>I',elf.at(0x21afca4+index*4,4))[0],word)
        code=(PROJECT/'native/youtube_app.c').read_text()
        start=code[code.index('static void ui_start('):code.index('static void image_asset(')]
        self.assertLess(start.index('if(refuse_retired_action('),start.index('original_ui_start(out,self)'))
        self.assertIn('0x21b3024',code);self.assertIn('BaseSuspendingScreenTaskController_obj6goBackEv',code)

    def test_compiled_old_native_action_refuses_before_suspension_once(self):
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and os.name=='nt':compiler='C:/msys64/ucrt64/bin/gcc.exe'
        self.assertTrue(compiler);env=dict(os.environ,PATH=str(Path(compiler).parent)+os.pathsep+os.environ.get('PATH',''))
        with tempfile.TemporaryDirectory(prefix='native-app-visibility-') as folder:
            output=Path(folder)/('apps.exe' if os.name=='nt' else 'apps')
            flags=['-std=c11','-O1','-g','-Wall','-Wextra','-Werror']
            if os.name!='nt':flags+=['-fsanitize=address,undefined','-fno-omit-frame-pointer']
            subprocess.run([compiler,*flags,str(PROJECT/'test/test-native-app-visibility.c'),'-o',str(output)],env=env,check=True,capture_output=True,text=True)
            result=subprocess.run([str(output)],env=env,check=True,capture_output=True,text=True)
            self.assertIn('custom apps and native playback unchanged',result.stdout)

if __name__=='__main__':unittest.main()
