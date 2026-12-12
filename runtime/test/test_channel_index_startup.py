"""Execute only the native channel-startup phase in a file/command sandbox."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

PROJECT=Path(__file__).resolve().parents[1]


class ChannelIndexStartup(unittest.TestCase):
    def phase(self):
        text=(PROJECT/'native/linux_ui_session.sh').read_text()
        phase=text.split('start_service StandbyHost\n',1)[1].split('start_service mindd\n',1)[0]
        self.assertNotIn('/dev/',phase)
        self.assertNotIn('mount ',phase)
        return phase.replace('/etc/','./etc/').replace('/tvbin/','./tvbin/').replace('/.opente3/','./adapter/')

    def run_phase(self,*,importing=False,channel_map=True,exporter=True):
        bash=shutil.which('bash')
        if os.name=='nt' and Path('C:/Program Files/Git/bin/bash.exe').is_file():bash='C:/Program Files/Git/bin/bash.exe'
        self.assertIsNotNone(bash,'A shell is required for the actual startup phase')
        with tempfile.TemporaryDirectory(prefix='channel-startup-') as folder:
            base=Path(folder);(base/'etc').mkdir();(base/'tvbin').mkdir()
            names=['opente3-native-genres.tcl']
            if channel_map:names.append('opente3-jellyfin-channel-map.tsv')
            if exporter:names.append('opente3-export-channel-defs.tcl')
            if importing:names+=['opente3-import-channels.tcl','opente3-native-epg-startup.tcl']
            for name in names:(base/'etc'/name).write_text('# isolated fixture\n')
            fake=base/'tvbin/tivosh'
            fake.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> calls.txt\n',newline='\n');fake.chmod(0o755)
            subprocess.run([bash,'-c','set -eu\n'+self.phase()],cwd=base,check=True,capture_output=True,text=True)
            return (base/'calls.txt').read_text().splitlines()

    def test_default_numbers_export_original_ids_without_an_import(self):
        self.assertEqual(self.run_phase(),['./etc/opente3-export-channel-defs.tcl','./etc/opente3-native-genres.tcl'])

    def test_import_reconcile_and_epg_finish_before_export_and_taxonomy(self):
        self.assertEqual(self.run_phase(importing=True),[
            './etc/opente3-virtual-channel-setup.tcl','./etc/opente3-import-channels.tcl',
            './etc/opente3-reconcile-channels.tcl','./etc/opente3-native-epg-startup.tcl',
            './etc/opente3-export-channel-defs.tcl','./etc/opente3-native-genres.tcl'])

    def test_missing_map_or_exporter_keeps_only_original_taxonomy(self):
        self.assertEqual(self.run_phase(channel_map=False),['./etc/opente3-native-genres.tcl'])
        self.assertEqual(self.run_phase(exporter=False),['./etc/opente3-native-genres.tcl'])


if __name__=='__main__':unittest.main(verbosity=2)
