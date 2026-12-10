"""Fresh enable and enabled/disabled restarts, without installing any engines."""
import copy
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

import torrents_setup as setup


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.state=self.root/'state';self.state.mkdir()
        self.apps=self.root/'apps';self.units=self.root/'units';self.units.mkdir()
        self.transmission=self.root/'transmission-daemon';self.transmission.write_text('fixture');self.transmission.chmod(0o755)
        for patcher in (patch.object(setup,'UNITS',self.units),patch.object(setup,'TRANSMISSION',self.transmission)):
            patcher.start();self.addCleanup(patcher.stop)
        self.run=Mock();self.manager=setup.Manager(self.state,self.apps,self.root/'public',run=self.run)

    def installed(self):
        self.manager.values.update(configured=True,enabled=True,installed={name:row[0] for name,row in setup.BUILDS.items()},
                                   keys=dict(radarr='fixture-preserved-key'),movie_profile=12,download_kib=2048)
        for name,(_,_,_,program) in setup.BUILDS.items():
            executable=self.apps/name/program;executable.parent.mkdir(parents=True);executable.write_text('fixture');executable.chmod(0o755)
        for name in setup.SERVICES:(self.units/f'opentivo-torrents-{name}.service').write_text(setup.unit(name,self.state,self.apps))
        (self.units/'opentivo-torrents.target').write_text(setup.target_unit());self.manager.save()

    def test_saved_versions_require_actual_binaries_and_units(self):
        self.manager.values.update(configured=True,installed={name:row[0] for name,row in setup.BUILDS.items()})
        self.assertFalse(self.manager.ready());self.installed();self.assertTrue(self.manager.ready())
        binary=self.apps/'sonarr'/setup.BUILDS['sonarr'][3];binary.unlink();self.assertFalse(self.manager.ready())

    def test_transmission_or_unexecutable_binary_is_not_ready(self):
        self.installed();binary=self.apps/'radarr'/setup.BUILDS['radarr'][3];binary.chmod(0o644)
        self.assertFalse(self.manager.ready());binary.chmod(0o755);self.transmission.unlink();self.assertFalse(self.manager.ready())

    def test_stale_generated_units_require_reconciliation(self):
        self.installed();(self.units/'opentivo-torrents-sonarr.service').write_text('older definition')
        self.assertFalse(self.manager.ready())

    def test_disabled_restart_does_not_install_or_start_engines(self):
        self.installed();self.manager.values['enabled']=False;self.manager.install=Mock()
        self.manager.reconcile_startup();self.manager.install.assert_not_called();self.run.assert_not_called()
        self.assertFalse(json.loads((self.root/'public/status.json').read_text())['enabled'])

    def test_enabled_restart_requeues_idempotent_repair(self):
        self.installed();(self.units/'opentivo-torrents.target').unlink();self.manager.install=Mock(return_value={'busy':True})
        self.assertEqual(self.manager.reconcile_startup(),{'busy':True});self.manager.install.assert_called_once_with()

    def test_existing_enable_rechecks_all_steps_and_preserves_owner_settings(self):
        self.installed();before=copy.deepcopy(self.manager.values);steps=[]
        for name in ('packages','account','programs','files','start','configure'):
            setattr(self.manager,'_'+name,Mock(side_effect=lambda name=name:steps.append(name)))
        self.manager.resume_catalog=Mock(return_value=SimpleNamespace(share=lambda:steps.append('share')))
        self.manager._install()
        self.assertEqual(steps,['packages','account','programs','files','start','configure','share'])
        self.assertEqual(self.manager.values,before);self.assertEqual(self.manager.status['phase'],'ready')

    def test_current_engines_reconcile_without_download_or_free_space_reservation(self):
        self.installed();before=copy.deepcopy(self.manager.values)
        with patch.object(setup.shutil,'disk_usage',return_value=SimpleNamespace(free=0)),patch.object(setup,'verified_download') as download:
            self.manager._programs();download.assert_not_called()
        self.assertEqual(self.manager.values,before)
        self.assertFalse(any(row.args[0][0]=='systemctl' for row in self.run.call_args_list))

    def test_missing_execute_permission_is_repaired_without_redownloading(self):
        self.installed();binary=self.apps/'radarr'/setup.BUILDS['radarr'][3];binary.chmod(0o644)
        self.assertFalse(self.manager.ready())
        with patch.object(setup,'verified_download') as download:self.manager._programs();download.assert_not_called()
        self.assertTrue(self.manager.ready())

    def test_missing_transmission_file_reinstalls_an_otherwise_installed_package(self):
        self.transmission.unlink()
        with patch.object(setup.subprocess,'run',return_value=SimpleNamespace(stdout='install ok installed')):
            self.manager._packages()
        self.run.assert_any_call(['apt-get','install','-y','--no-install-recommends','--reinstall','transmission-daemon'])
        self.run.assert_any_call(['systemctl','disable','--now','transmission-daemon.service'])

    def test_unit_refresh_preserves_all_existing_engine_configs(self):
        self.installed();configs={}
        for name,path in (('radarr','config.xml'),('sonarr','config.xml'),('jackett','ServerConfig.json'),('transmission','settings.json')):
            folder=self.state/name;folder.mkdir();target=folder/path;target.write_text('owner configuration '+name);configs[target]=target.read_bytes()
        before=copy.deepcopy(self.manager.values)
        with patch.object(setup.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.getuid())),patch.object(setup.grp,'getgrnam',return_value=SimpleNamespace(gr_gid=os.getgid())):
            self.manager._files()
        self.assertEqual({path:path.read_bytes() for path in configs},configs);self.assertEqual(self.manager.values,before)
        self.assertTrue(self.manager.ready());self.run.assert_any_call(['systemctl','daemon-reload'])

    def test_fresh_enable_runs_full_setup_and_marks_enabled_only_after_files(self):
        steps=[]
        for name in ('packages','account','programs','files'):
            def step(name=name):
                self.assertFalse(self.manager.values.get('enabled',False));steps.append(name)
            setattr(self.manager,'_'+name,step)
        def start():self.assertTrue(self.manager.values['enabled']);steps.append('start')
        self.manager._start=start;self.manager._configure=lambda:steps.append('configure')
        self.manager.resume_catalog=lambda:SimpleNamespace(share=lambda:steps.append('share'))
        self.manager._install();self.assertEqual(steps,['packages','account','programs','files','start','configure','share'])
        self.assertEqual(self.manager.status['phase'],'ready');self.assertTrue(json.loads(self.manager.path.read_text())['enabled'])


if __name__=='__main__':unittest.main()
