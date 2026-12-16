"""FLIRC USB descriptors and input ownership; no physical devices are opened."""
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import ir_input


class FlircDiscoveryTest(unittest.TestCase):
    def discover(self, vendor='20a0', product='0006', name='USB Keyboard', keys=(1<<30)|(1<<28)):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);device=base/'event3/device'
            (device/'id').mkdir(parents=True)
            (device/'name').write_text(name)
            (device/'id/vendor').write_text(vendor)
            (device/'id/product').write_text(product)
            if keys is not None:
                (device/'capabilities').mkdir()
                # Kernel bitmaps may contain space-separated machine words.
                words=[]
                while keys:
                    words.append(format(keys&((1<<64)-1),'x'));keys>>=64
                (device/'capabilities/key').write_text(' '.join(reversed(words)) or '0')
            return ir_input.receivers(base)

    def test_both_generations_detected_without_brand_name(self):
        for product in ('0001','0006'):
            with self.subTest(product=product):
                row=self.discover(product=product)[0]
                self.assertTrue(row['flirc'])
                self.assertTrue(row['keyboard_passthrough'])
                self.assertEqual(row['defaults'][57],'PAUSE')

    def test_brand_name_detected_with_other_id(self):
        self.assertTrue(self.discover(vendor='ffff',product='abcd',name='flirc.tv flirc')[0]['flirc'])

    def test_host_keyboard_excluded(self):
        self.assertEqual(self.discover(vendor='046d',product='c31c'),[])

    def test_consumer_interface_keeps_media_key_capture(self):
        row=self.discover(name='USB Consumer Control',keys=(1<<164)|(1<<115))[0]
        self.assertFalse(row['keyboard_passthrough'])
        self.assertTrue(ir_input.capture_receiver(row,{},None))

    def test_mouse_only_interface_excluded(self):
        self.assertEqual(self.discover(name='USB Mouse',keys=(1<<272)|(1<<273)),[])

    def test_missing_capabilities_keeps_keyboard_path(self):
        self.assertTrue(self.discover(keys=None)[0]['keyboard_passthrough'])

    def test_apple_and_other_supported_receivers_keep_their_defaults(self):
        for vendor,product,defaults in [('05ac','8242',ir_input.APPLE_DEFAULTS),('0766','0204',ir_input.DEFAULTS)]:
            with self.subTest(vendor=vendor):
                row=self.discover(vendor,product)[0]
                self.assertFalse(row['flirc'])
                self.assertEqual(row['defaults'],defaults)
                self.assertTrue(ir_input.capture_receiver(row,{},None))


class FlircOwnershipTest(unittest.TestCase):
    def setUp(self):
        self.loop=ir_input.InputLoop(None)
        self.row=dict(id='20a0:0006:USB Keyboard',path='/dev/input/event3',kind='hid',
                      flirc=True,keyboard_passthrough=True,defaults=ir_input.FLIRC_DEFAULTS)

    def refresh(self, profiles=None, state=None, focused=True):
        with patch.object(ir_input,'receivers',return_value=[self.row]), \
                patch.object(ir_input,'read',return_value={'ir':profiles or {}}), \
                patch.object(ir_input,'learning',return_value=state), \
                patch.object(self.loop,'focused',return_value=focused), \
                patch.object(ir_input.os,'open',return_value=91) as opened, \
                patch.object(ir_input.os,'close') as closed, \
                patch.object(ir_input.fcntl,'ioctl') as ioctl, \
                patch.object(ir_input.Path,'glob',return_value=[]):
            self.loop.refresh()
        return opened,closed,ioctl

    def test_unbound_receiver_is_not_grabbed_from_sdl(self):
        opened,_,ioctl=self.refresh()
        opened.assert_not_called();ioctl.assert_not_called()
        self.assertEqual(self.loop.devices,{})

    def test_learning_ir_grabs_receiver(self):
        opened,_,ioctl=self.refresh(state={'kind':'ir'})
        opened.assert_called_once()
        ioctl.assert_called_once_with(91,ir_input.GRAB,1)

    def test_saved_receiver_bindings_grab_receiver(self):
        self.refresh(profiles={self.row['id']:{'key:20':'TIVO'}})
        self.assertIn(self.row['path'],self.loop.devices)

    def test_other_receiver_bindings_do_not_capture_flirc(self):
        opened,_,_=self.refresh(profiles={'another receiver':{'key:20':'TIVO'}})
        opened.assert_not_called()

    def test_keyboard_setup_releases_previously_grabbed_flirc(self):
        profiles={self.row['id']:{'key:20':'TIVO'}}
        self.refresh(profiles=profiles)
        _,closed,ioctl=self.refresh(profiles=profiles,state={'kind':'keyboard'})
        ioctl.assert_called_once_with(91,ir_input.GRAB,0)
        closed.assert_called_once_with(91)
        self.assertEqual(self.loop.devices,{})

    def test_cancelled_ir_setup_returns_receiver_to_sdl(self):
        self.refresh(state={'kind':'ir'})
        _,_,ioctl=self.refresh()
        ioctl.assert_called_once_with(91,ir_input.GRAB,0)

    def test_focus_loss_releases_receiver(self):
        self.refresh(state={'kind':'ir'})
        _,_,ioctl=self.refresh(state={'kind':'ir'},focused=False)
        ioctl.assert_called_once_with(91,ir_input.GRAB,0)

    def test_keyboard_setup_also_releases_consumer_interface(self):
        self.row['keyboard_passthrough']=False
        self.refresh()
        _,_,ioctl=self.refresh(state={'kind':'keyboard'})
        ioctl.assert_called_once_with(91,ir_input.GRAB,0)


class FlircKeyTest(unittest.TestCase):
    def setUp(self):
        self.loop=ir_input.InputLoop(None);self.sent=[];self.now=10
        self.loop.remote=types.SimpleNamespace(press=self.sent.append)
        self.row=dict(id='flirc',path='/dev/input/event3',kind='hid',flirc=True,defaults=ir_input.FLIRC_DEFAULTS)

    def key(self,code,value=1,held=None,state=None):
        with patch.object(ir_input,'learning',return_value=state), \
                patch.object(ir_input.time,'monotonic',side_effect=lambda:self.now):
            return self.loop.key(self.row,held if held is not None else set(),None,code,value)

    def test_standard_flirc_keyboard_and_media_shortcuts(self):
        expected={1:'LEFT',14:'LEFT',28:'SELECT',57:'PAUSE',20:'TIVO',50:'NOWSHOWING',
                  34:'GUIDE',23:'INFO',38:'LIVETV',25:'PLAY',103:'UP',108:'DOWN',
                  2:'NUM1',11:'NUM0',164:'PAUSE',115:'VOLUMEUP',113:'MUTE'}
        for code,button in expected.items():
            with self.subTest(code=code):
                self.key(code);self.key(code,0)
                self.assertEqual(self.sent[-1],button)

    def test_receiver_binding_overrides_default(self):
        self.loop.profile={'flirc':{'key:57':'ZOOM'}}
        self.key(57)
        self.assertEqual(self.sent,['ZOOM'])

    def test_modifier_chord_can_be_learned_and_replayed(self):
        held=set()
        self.loop.send_learning=lambda state,row,code:self.sent.append(code)
        self.key(29,held=held);self.key(34,held=held,state={'kind':'ir'})
        self.assertEqual(self.sent,['key:29+34'])
        self.key(34,0,held);self.sent.clear()
        self.loop.profile={'flirc':{'key:29+34':'GUIDE'}}
        self.key(34,held=held)
        self.assertEqual(self.sent,['GUIDE'])

    def test_two_quick_taps_are_two_presses(self):
        self.key(103);self.now+=.04;self.key(103,0)
        self.now+=.04;self.key(103)
        self.assertEqual(self.sent,['UP','UP'])

    def test_key_repeats_are_bounded(self):
        for index in range(41):
            self.now=10+index*.05
            self.key(103,1 if index==0 else 2)
        self.assertGreaterEqual(len(self.sent),2)
        self.assertLessEqual(len(self.sent),9)
        self.assertEqual(set(self.sent),{'UP'})

    def test_unknown_key_does_not_send_command(self):
        self.assertFalse(self.key(600))
        self.assertEqual(self.sent,[])

    def test_raw_ir_release_still_preserves_debounce(self):
        self.row.update(flirc=False,kind='rc')
        self.key(103);self.now+=.04;self.key(103,0)
        self.now+=.04;self.key(103)
        self.assertEqual(self.sent,['UP'])


class FlircMenuTest(unittest.TestCase):
    def test_detected_flirc_offers_pairing_help_and_tivo_setup(self):
        from host_controls import HostMenu
        menu=HostMenu.__new__(HostMenu)
        menu.receiver_status=[{'name':'USB Keyboard','flirc':True}]
        pages=[];begun=[]
        menu.write=lambda title,rows:pages.append((title,rows))
        menu.begin=begun.append
        menu.ir_setup()
        title,rows=pages[-1]
        self.assertEqual(title,'IR Remote Setup')
        next(action for label,action in rows if label=='FLIRC pairing and button setup')()
        title,rows=pages[-1]
        self.assertEqual(title,'FLIRC Remote Setup')
        self.assertTrue(any('pair your remote' in label for label,action in rows))
        next(action for label,action in rows if label=='Set Up IR Remote')()
        self.assertEqual(begun,['ir'])


if __name__=='__main__':unittest.main()
