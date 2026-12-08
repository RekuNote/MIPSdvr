"""Watching for displays must not interrupt what is on them."""
from pathlib import Path
import os,tempfile,types,unittest
from unittest import mock
import display_policy as policy


class Stop(Exception):pass


class Probe(unittest.TestCase):
    def test_kernel_state_changes_with_a_display(self):
        with tempfile.TemporaryDirectory() as folder:
            port=Path(folder)/'card0-HDMI-A-1';port.mkdir();(port/'status').write_text('disconnected');(port/'edid').write_bytes(b'')
            (Path(folder)/'card0').mkdir();(Path(folder)/'card0-broken').mkdir()
            first=policy.connectors(Path(folder));self.assertEqual(len(first),1);self.assertEqual(first,policy.connectors(Path(folder)))
            (port/'status').write_text('connected');second=policy.connectors(Path(folder));self.assertNotEqual(first,second)
            (port/'edid').write_bytes(b'another display');self.assertNotEqual(second,policy.connectors(Path(folder)))

    def watch(self,states):
        """Whether each two-second round probed the displays."""
        rounds=[[]];states=list(states);total=len(states)
        def run(command,**_):rounds[-1].append(command);return types.SimpleNamespace(stdout='')
        def sleep(_):
            if len(rounds)==total:raise Stop
            rounds.append([])
        with tempfile.TemporaryDirectory() as folder:
            patches=[mock.patch.dict(os.environ,XDG_RUNTIME_DIR=folder),mock.patch.object(policy,'connectors',side_effect=states),
                mock.patch.object(policy,'outputs',return_value=[]),mock.patch.object(policy,'mirror_command',return_value=None),
                mock.patch.object(policy.subprocess,'run',run),mock.patch.object(policy.time,'sleep',sleep)]
            for patch in patches:self.enterContext(patch)
            with self.assertRaises(Stop):policy.watch()
            self.doCleanups()
        return [any(c[0]=='xrandr' and '--current' not in c for c in commands) for commands in rounds]

    def test_displays_are_probed_only_after_a_change(self):
        one,two=[('HDMI','connected','a')],[('HDMI','disconnected','b')]
        # The round that applies a change looks once more at the result.
        self.assertEqual(self.watch([one,one,one,two,two]),[True,False,False,True,False])

    def test_unknown_hardware_keeps_the_old_behaviour(self):self.assertEqual(self.watch([[],[]]),[True,True])


if __name__=='__main__':unittest.main()
