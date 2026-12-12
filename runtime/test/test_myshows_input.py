"""Direct original navigation and physical M priority, without opening a UI."""
import ast
import ctypes
import json
from pathlib import Path
import sys
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from app_surfaces import Surfaces
from tivo_remote import RemoteControl,send
from test_tivo_remote import SocketFixture


class MyShowsInput(unittest.TestCase):
    def test_ordered_remote_and_batched_sender_use_direct_firmware_destination(self):
        for port in (31339,31340):
            with self.subTest(port=port):
                connection=SocketFixture()
                app=SimpleNamespace(route_button=lambda key:False)
                with patch.dict(sys.modules,{'youtube_app':app}),patch('tivo_remote.socket.create_connection',return_value=connection):
                    RemoteControl(port=port).press('NOWSHOWING')
                self.assertEqual(connection.sent,[b'TELEPORT NOWPLAYING\r\n'])
        connection=SocketFixture()
        with patch('tivo_remote.socket.create_connection',return_value=connection),patch('tivo_remote.time.sleep'):
            send(['NOWSHOWING','TIVO','NOWSHOWING'])
        self.assertEqual(connection.sent,[b'TELEPORT NOWPLAYING\r\n',b'IRCODE TIVO\r\n',b'TELEPORT NOWPLAYING\r\n'])

    def sdl_m(self,*,editing=False,app_editing=False,learning=False,session=True):
        # Execute the real SDL KEYDOWN handler; stop immediately after its
        # My Shows branch so fallback input is visible without SDL/device I/O.
        tree=ast.parse((ROOT/'tools/firmware_sdl.py').read_text())
        branch=next(node for node in ast.walk(tree) if isinstance(node,ast.If)
                    and ast.unparse(node.test)=='kind == 768')
        first=branch.body[:2]
        function=ast.FunctionDef(name='dispatch',args=ast.arguments(posonlyargs=[],args=[],kwonlyargs=[],kw_defaults=[],defaults=[]),
            body=[ast.For(target=ast.Name(id='_',ctx=ast.Store()),iter=ast.Tuple(elts=[ast.Constant(1)],ctx=ast.Load()),
                body=first+[ast.Expr(value=ast.Call(func=ast.Name(id='fallback',ctx=ast.Load()),args=[],keywords=[]))],orelse=[])],decorator_list=[])
        calls=[];event=ctypes.create_string_buffer(64)
        ctypes.c_int32.from_buffer(event,20).value=ord('m')
        remote=SimpleNamespace(put=lambda key,**kwargs:calls.append(key))
        namespace=dict(ctypes=ctypes,event=event,setup_input=SimpleNamespace(active=lambda:editing),
            binding_input=SimpleNamespace(capture=lambda *args:learning),
            self=SimpleNamespace(session=session,keys=remote,youtube=SimpleNamespace(active=True,text_entry_active=lambda:app_editing)),
            fallback=lambda:calls.append('text/fallback'))
        exec(compile(ast.fix_missing_locations(ast.Module(body=[function],type_ignores=[])),'<SDL KEYDOWN>','exec'),namespace)
        namespace['dispatch']();return calls

    def test_sdl_m_is_global_before_saved_shortcuts(self):
        self.assertEqual(self.sdl_m(),['NOWSHOWING'])
        self.assertEqual(self.sdl_m(session=False),[])

    def test_sdl_native_and_app_text_entry_and_binding_learning_are_preserved(self):
        self.assertEqual(self.sdl_m(editing=True),['text/fallback'])
        self.assertEqual(self.sdl_m(app_editing=True),['text/fallback'])
        self.assertEqual(self.sdl_m(learning=True),[])

    def test_netflix_actual_focus_state_is_fenced_to_current_application_generation(self):
        surfaces=Surfaces.__new__(Surfaces)
        with tempfile.TemporaryDirectory() as directory:
            surfaces.selected=SimpleNamespace(application='netflix',folder=Path(directory),generation=7)
            path=Path(directory)/'keyboard-focus.json'
            self.assertTrue(surfaces.text_entry_active())
            for state,expected in ((dict(generation='7',editing=False),False),
                                   (dict(generation='7',editing=True),True),
                                   (dict(generation='6',editing=False),True)):
                path.write_text(json.dumps(state));self.assertEqual(surfaces.text_entry_active(),expected)
            path.write_text('bad');self.assertTrue(surfaces.text_entry_active())
            surfaces.selected.application='youtube';self.assertFalse(surfaces.text_entry_active())

    def test_tk_keyboard_m_keeps_host_and_native_text_entry_safe(self):
        tree=ast.parse((ROOT/'tools/firmware_viewer.py').read_text())
        method=next(node for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name=='keyboard_key')
        namespace={};exec(compile(ast.fix_missing_locations(ast.Module(body=[method],type_ignores=[])),'<Tk keyboard>','exec'),namespace)
        calls=[];viewer=SimpleNamespace(key=calls.append)
        with tempfile.TemporaryDirectory() as directory,patch.dict(sys.modules,{'setup_linux_translation':SimpleNamespace(data_root=lambda:Path(directory))}):
            for kind in ('Entry','TEntry','Text'):
                namespace['keyboard_key'](viewer,SimpleNamespace(widget=SimpleNamespace(winfo_class=lambda:kind)),'NOWSHOWING')
            self.assertEqual(calls,[])
            event=SimpleNamespace(widget=SimpleNamespace(winfo_class=lambda:'Label'))
            namespace['keyboard_key'](viewer,event,'NOWSHOWING');self.assertEqual(calls,['NOWSHOWING'])
            (Path(directory)/'first-run-active').touch()
            namespace['keyboard_key'](viewer,event,'NOWSHOWING');self.assertEqual(calls,['NOWSHOWING'])

    def test_actual_netflix_preload_reports_only_editable_focus_and_keyboard(self):
        script=r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
let sent=[];const listeners={};
const context={require:()=>({ipcRenderer:{send:(name,value)=>sent.push([name,value])}}),
  document:{activeElement:null},window:{addEventListener:(name,callback)=>listeners[name]=callback},queueMicrotask:fn=>fn()};
vm.createContext(context);vm.runInContext(fs.readFileSync('tools/netflix_preload.js','utf8'),context);
function check(node,wanted){context.document.activeElement=node;context.publishKeyboardFocus();assert.deepEqual(sent.pop(),['opentivo-text-entry',wanted]);}
check(null,false);check({matches:()=>false},false);
check({matches:()=>true,disabled:false,readOnly:false},true);
check({matches:()=>true,disabled:true},false);check({matches:()=>true,readOnly:true},false);
check({isContentEditable:true},true);
vm.runInContext('keyboard={}',context);check(null,true);
assert.equal(typeof listeners.focusin,'function');assert.equal(typeof listeners.focusout,'function');
'''
        subprocess.run(['node','-e',script],cwd=ROOT,check=True,capture_output=True)

    def test_actual_netflix_focus_bridge_accepts_only_its_own_renderer(self):
        script=r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync('tools/netflix_offscreen.js','utf8');let listener,writes=[];
const contents={};const context={profile:'/private/profile',path:require('path'),
  process:{env:{OPENTIVO_NETFLIX_INPUT_GENERATION:'7'}},
  fs:{writeFileSync:(path,value,options)=>writes.push([path,JSON.parse(value),options]),renameSync:()=>{}},
  electron:{ipcMain:{on:(name,fn)=>{assert.equal(name,'opentivo-text-entry');listener=fn;}}},
  window:{isDestroyed:()=>false,webContents:contents}};
vm.createContext(context);vm.runInContext(source.slice(source.indexOf('const keyboardFocus='),source.indexOf("app.setPath('userData'")),context);
listener({sender:{}},true);assert.equal(writes.length,0);
listener({sender:contents},false);assert.equal(writes.length,1);
assert.deepEqual(writes[0][1],{generation:'7',editing:false});assert.equal(writes[0][2].mode,384);
listener({sender:contents},'false');assert.equal(writes.length,1);
'''
        subprocess.run(['node','-e',script],cwd=ROOT,check=True,capture_output=True)


if __name__=='__main__':unittest.main()
