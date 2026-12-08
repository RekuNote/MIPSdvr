"""Other remotes through a Mac's built-in IR receiver."""
import os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
try:import ir_input
except ImportError as error:raise unittest.SkipTest(str(error))


class AppleReceiver(unittest.TestCase):
    def test_recorded_buttons_have_distinct_codes(self):
        self.assertEqual(ir_input.apple_nec(bytes.fromhex('26857ae31c')),'nec:857ae3')
        self.assertEqual(ir_input.apple_nec(bytes.fromhex('26857ae51a')),'nec:857ae5')

    def test_apple_remotes_damage_and_short_reports_are_ignored(self):
        for report in ('2587ee0a5c','2587e00a5c','26857ae31d','26857ae3','21857ae31c',''):
            self.assertIsNone(ir_input.apple_nec(bytes.fromhex(report)),report)

    def test_raw_node_belongs_to_the_same_receiver(self):
        with tempfile.TemporaryDirectory() as folder:
            device=Path(folder)/'0003:05AC:8242.0004';(device/'input/input10').mkdir(parents=True);(device/'hidraw/hidraw3').mkdir(parents=True)
            self.assertEqual(ir_input.hidraw_node(str(device/'input/input10')),'/dev/hidraw3')

    def loop(self,profile):
        loop=ir_input.InputLoop(None);loop.remote=Mock();loop.profile={'r':profile}
        return loop,{'id':'r','path':'/dev/input/event9','kind':'hid','defaults':ir_input.APPLE_DEFAULTS}

    def feed(self,loop,row,reports):
        with patch.object(ir_input.os,'read',side_effect=[bytes.fromhex(r) for r in reports]+[BlockingIOError]):loop.read_apple((5,row))

    def test_learned_button_presses_once_while_held(self):
        loop,row=self.loop({'nec:857ae3':'TIVO'})
        with patch.object(ir_input,'learning',return_value=None):self.feed(loop,row,['26857ae31c']*3+['26857ae51a'])
        loop.remote.press.assert_called_once_with('TIVO')

    def test_setup_learns_the_button(self):
        loop,row=self.loop({});state={'kind':'ir','nonce':'n'}
        with patch.object(ir_input,'learning',return_value=state),patch.object(loop,'send_learning') as learn:self.feed(loop,row,['26857ae31c','26857ae31c'])
        learn.assert_called_once_with(state,row,'nec:857ae3')


if __name__=='__main__':unittest.main()
