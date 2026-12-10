"""Task probes select TVBus routing without changing another caller's defaults."""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import linux_guest


class ProbeRoutingTest(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.data=Path(folder.name);self.session=self.data/'linuxfs/sessions/owned-session'
        (self.session/'etc').mkdir(parents=True)
        (self.data/'viewer-session.json').write_text(json.dumps({'session_id':'owned-session'}))
        (self.session/'namespace.json').write_text(json.dumps({'child_pid':123}))
        self.script=self.data/'task.tcl';self.script.write_text('exit 0\n')

    def run_probe(self,**options):
        with patch.object(linux_guest,'DATA',self.data),\
             patch.object(linux_guest,'storage_ready',return_value=True),\
             patch.object(Path,'is_file',return_value=True),\
             patch.object(linux_guest.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='owned probe')) as run:
            self.assertEqual(linux_guest.execute(self.script,session_id='owned-session',**options),'owned probe')
        self.assertEqual(self.script.read_text(),'exit 0\n')
        self.assertEqual(list((self.session/'etc').iterdir()),[])
        return run.call_args.kwargs['env']

    def test_existing_callers_keep_the_default_fast_path(self):
        self.assertEqual(self.run_probe()['TVBUS_ALLOW_LOCAL_FAST_PATH'],'1')

    def test_channel_policy_can_use_shared_service_without_global_environment_changes(self):
        with patch.dict(os.environ,{'TVBUS_ALLOW_LOCAL_FAST_PATH':'owned-original'}):
            environment=self.run_probe(fast_path=False)
            self.assertEqual(environment['TVBUS_ALLOW_LOCAL_FAST_PATH'],'0')
            self.assertEqual(os.environ['TVBUS_ALLOW_LOCAL_FAST_PATH'],'owned-original')
        self.assertEqual(self.run_probe()['TVBUS_ALLOW_LOCAL_FAST_PATH'],'1')


if __name__=='__main__':unittest.main()
