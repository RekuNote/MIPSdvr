"""FLIRC recording uses every real wizard step and preserves existing inputs."""
import json
import io
import os
from pathlib import Path
import tempfile
import tarfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import flirc_support as flirc
import host_controls
import input_bindings
import ir_input


class Learning(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name)
        environment=patch.dict(os.environ,OPENTE3_TRANSLATION_DATA=str(self.root))
        environment.start()
        self.addCleanup(environment.stop)
        preview=patch.object(host_controls.HostMenu,'preview_heading')
        preview.start()
        self.addCleanup(preview.stop)
        self.menu=host_controls.HostMenu(self.root,self.root,lambda:None)
        self.menu.native_pages=True
        self.row=dict(id='20a0:0006:FLIRC',flirc=True,path='/dev/input/flirc-fixture',kind='hid',name='FLIRC')
        self.recorder=flirc.Recorder(lambda state,row,code:self.menu.bind(
            dict(nonce=state['nonce'],kind='ir',receiver=row['id'],code=code)))

    def start(self):
        self.menu.begin('ir')
        self.menu.program_flirc=self.row['id']
        self.menu.native_snapshot()
        return input_bindings.learning()

    def test_all_remote_buttons_record_through_the_existing_wizard(self):
        input_bindings.save(dict(keyboard={'113':'UP'},ir={'other-receiver':{'scan:1':'SELECT'}}))
        self.start()
        self.assertEqual(len(flirc.KEYS),len(host_controls.BUTTONS))
        with patch.object(self.recorder,'command',return_value='  Succesfully recorded button\n') as command:
            for index,(_,button) in enumerate(host_controls.BUTTONS):
                self.menu.native_snapshot()
                state=input_bindings.learning()
                self.recorder.record(state,self.row)
                command.assert_called_with(state,['record_api','0',str(flirc.KEYS[index][0])])
                self.assertEqual(input_bindings.read()['ir'][self.row['id']]['key:'+str(flirc.KEYS[index][1])],button)
        saved=input_bindings.read()
        self.assertEqual(saved['keyboard'],{'113':'UP'})
        self.assertEqual(saved['ir']['other-receiver'],{'scan:1':'SELECT'})
        self.assertIsNone(self.menu.learning_kind)

    def test_cancel_keeps_the_buttons_already_saved_to_the_receiver(self):
        state=self.start()
        with patch.object(self.recorder,'command',return_value='Successfully recorded button'):
            self.recorder.record(state,self.row)
        self.menu.finish(False)
        self.assertEqual(input_bindings.read()['ir'][self.row['id']]['key:30'],'TIVO')
        self.assertIsNone(input_bindings.learning())

    def test_existing_button_needs_an_explicit_erase_choice(self):
        state=self.start()
        with patch.object(self.recorder,'command',return_value='Error, button exists') as command:
            self.recorder.record(state,self.row)
        command.assert_called_once()
        self.assertEqual(self.menu.step,0)
        self.assertIn('Erase',flirc.status(state))
        self.menu.native_snapshot()
        erase=next(i for i,row in enumerate(self.menu.native_rows) if row['kind']=='flirc-erase')
        self.menu.native_action(2,self.menu.native_revision,erase,'select')
        self.menu.native_snapshot()
        state=input_bindings.learning()
        with patch.object(self.recorder,'command',side_effect=['Button Deleted Successfully','Succesfully recorded button']) as command:
            self.recorder.record(state,self.row)
        self.assertEqual(command.call_args_list[0].args[1],['delete'])
        self.assertEqual(command.call_args_list[1].args[1],['record_api','0','4'])
        self.assertEqual(self.menu.step,1)

    def test_ir_buttons_from_another_receiver_cannot_enter_flirc_programming(self):
        self.start()
        loop=ir_input.InputLoop(None)
        loop.send_learning=Mock()
        other={**self.row,'id':'hp-receiver','flirc':False}
        self.assertFalse(loop.key(other,set(),None,30,1))
        loop.send_learning.assert_not_called()

    def test_two_receivers_do_not_program_the_wrong_adapter(self):
        state=self.start()
        rows=[{**self.row,'flirc_device':str(n)} for n in range(2)]
        self.recorder.update(state,rows)
        self.assertIsNone(self.recorder.thread)
        self.assertIn('one FLIRC',flirc.status(state))

    def test_installer_copies_only_the_manufacturer_utility(self):
        header=b'\x7fELF\x02\x01\x01'+bytes(11)+b'\x3e\x00'+bytes(20)
        payload=io.BytesIO()
        with tarfile.open(fileobj=payload,mode='w:gz') as bundle:
            entry=tarfile.TarInfo('release/flirc_util')
            entry.size=len(header)
            bundle.addfile(entry,io.BytesIO(header))
            entry=tarfile.TarInfo('../../other-file')
            entry.size=1
            bundle.addfile(entry,io.BytesIO(b'x'))
        with patch.object(flirc,'install_rules'),patch.object(flirc,'utility',return_value=None), \
                patch.object(flirc.platform,'machine',return_value='x86_64'), \
                patch.object(flirc,'urlopen',return_value=io.BytesIO(payload.getvalue())):
            self.assertTrue(flirc.prepare())
        self.assertEqual((self.root/'toolchain/flirc/flirc_util').read_bytes(),header)
        self.assertFalse((self.root/'other-file').exists())

    def test_previous_flirc_profiles_remain_usable(self):
        loop=ir_input.InputLoop(None)
        row={**self.row,'legacy_id':'20a0:0006:flirc.tv Keyboard','keyboard_passthrough':True}
        loop.profile={row['legacy_id']:{'key:30':'UP'}}
        loop.remote=SimpleNamespace(press=Mock())
        self.assertTrue(ir_input.capture_receiver(row,loop.profile,None))
        self.assertTrue(loop.key(row,set(),None,30,1))
        loop.remote.press.assert_called_once_with('UP')

    @unittest.skipUnless(os.name=='posix','Uses a native subprocess')
    def test_leaving_the_wizard_stops_an_incomplete_record_command(self):
        self.start()
        program=self.root/'flirc_util'
        program.write_text('#!/usr/bin/python3\nimport time\ntime.sleep(30)\n')
        program.chmod(0o755)
        timer=threading.Timer(.15,lambda:self.menu.clear_learning())
        timer.start()
        self.addCleanup(timer.join)
        with patch.object(flirc,'utility',return_value=str(program)):
            started=time.monotonic()
            self.assertIsNone(self.recorder.command(input_bindings.learning(),['record_api','0','4']))
            self.assertLess(time.monotonic()-started,1.5)


if __name__=='__main__':unittest.main()
