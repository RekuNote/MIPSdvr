"""Real owned subprocess tests for Local Channels probe deadlines/admission."""
from copy import deepcopy
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
if os.name=='posix':
    import fcntl
    import local_probe_guard as guard
    import local_channels
    import local_channels_setup as setup

ENTRY='''import sys,json
sys.path.insert(0,sys.argv[1])
from local_probe_guard import run
raise SystemExit(run(sys.argv[5:],executable=sys.argv[2],slots=sys.argv[3],**json.loads(sys.argv[4])))
'''
DUMMY='''#!/usr/bin/python3
import fcntl,json,os,signal,subprocess,sys,time
from pathlib import Path
mode=sys.argv[1]
if mode=='echo':
 print(json.dumps(sys.argv[2:]));print('fixture-stderr',file=sys.stderr);raise SystemExit(7)
if mode in ('hang','fork'):
 signal.signal(signal.SIGTERM,signal.SIG_IGN)
 pids=[os.getpid()]
 if mode=='fork':
  child=subprocess.Popen([sys.executable,'-c','import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(60)'])
  pids.append(child.pid)
 Path(sys.argv[2]).write_text(json.dumps(pids))
 time.sleep(60)
if mode=='count':
 path=Path(sys.argv[2])
 def change(amount):
  with path.open('r+') as stream:
   fcntl.flock(stream,fcntl.LOCK_EX);state=json.load(stream);state['active']+=amount
   state['peak']=max(state['peak'],state['active']);stream.seek(0);json.dump(state,stream);stream.truncate()
 change(1);time.sleep(.8);change(-1)
'''


@unittest.skipUnless(os.name=='posix','Linux flock and process groups required')
class ProbeProcesses(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.probe=self.root/'fixture-probe';self.probe.write_text(DUMMY);self.probe.chmod(0o755)
        self.slots=self.root/'slots';self.children=[];self.addCleanup(self.cleanup)

    def cleanup(self):
        for process in self.children:
            if process.poll() is None:process.kill()
            process.wait()

    def start(self,*arguments,**options):
        settings=dict(probe_timeout=3,kill_grace=.1,slot_wait=2);settings.update(options)
        process=subprocess.Popen([sys.executable,'-c',ENTRY,str(TOOLS),str(self.probe),str(self.slots),json.dumps(settings),*map(str,arguments)],
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        self.children.append(process);return process

    def marker(self,path):
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            if path.exists():return json.loads(path.read_text())
            time.sleep(.01)
        self.fail('Owned fixture probe did not start')

    def assert_dead(self,pid):
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            try:state=(Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()[0]
            except (FileNotFoundError,ProcessLookupError):return
            if state in ('Z','X'):return
            time.sleep(.01)
        self.fail('Owned fixture probe remained alive')

    def test_arguments_standard_streams_and_exit_code_pass_through(self):
        args=['argument with spaces','-show_streams','punctuation&;[]']
        process=self.start('echo',*args);stdout,stderr=process.communicate(timeout=4)
        self.assertEqual(process.returncode,7);self.assertEqual(json.loads(stdout),args)
        self.assertEqual(stderr,b'fixture-stderr\n')

    def test_deadline_kills_probe_and_descendants_then_releases_slot(self):
        marker=self.root/'timeout-pids';process=self.start('fork',marker,probe_timeout=.3)
        pids=self.marker(marker);_,stderr=process.communicate(timeout=3)
        self.assertEqual(process.returncode,124);self.assertIn(b'timed out',stderr)
        for pid in pids:self.assert_dead(pid)
        following=self.start('echo','after-timeout',max_probes=1,slot_wait=.1)
        stdout,_=following.communicate(timeout=3);self.assertEqual(following.returncode,7)
        self.assertEqual(json.loads(stdout),['after-timeout'])

    def test_wrapper_term_cleans_up_sigterm_ignoring_probe(self):
        marker=self.root/'term-pids';process=self.start('hang',marker)
        pids=self.marker(marker);process.terminate();process.communicate(timeout=3)
        self.assertEqual(process.returncode,128+signal.SIGTERM)
        self.assert_dead(pids[0])

    def test_wrapper_sigkill_cannot_leave_real_probe_orphaned(self):
        marker=self.root/'kill-pids';process=self.start('hang',marker)
        pids=self.marker(marker);process.kill();process.communicate(timeout=3)
        self.assertEqual(process.returncode,-signal.SIGKILL);self.assert_dead(pids[0])

    def test_four_busy_slots_reject_quickly_without_starting_probe(self):
        self.slots.mkdir();descriptors=[]
        try:
            for index in range(4):
                fd=os.open(self.slots/f'slot-{index}.lock',os.O_RDWR|os.O_CREAT,0o600)
                fcntl.flock(fd,fcntl.LOCK_EX);descriptors.append(fd)
            began=time.monotonic();process=self.start('echo','must-not-run',slot_wait=.1)
            stdout,stderr=process.communicate(timeout=2)
            self.assertEqual(process.returncode,75);self.assertEqual(stdout,b'');self.assertIn(b'busy',stderr)
            self.assertLess(time.monotonic()-began,1.5)
        finally:
            for fd in descriptors:os.close(fd)

    def test_six_real_requests_never_run_more_than_four_probes(self):
        state=self.root/'concurrency.json';state.write_text(json.dumps(dict(active=0,peak=0)))
        processes=[self.start('count',state) for _ in range(6)]
        for process in processes:
            _,stderr=process.communicate(timeout=5);self.assertEqual(process.returncode,0,stderr)
        result=json.loads(state.read_text());self.assertEqual(result['active'],0)
        self.assertEqual(result['peak'],4)


@unittest.skipUnless(os.name=='posix','Linux Local Channels installation required')
class ProbeInstallation(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.calls=[];self.manager=setup.Manager(state=self.root/'state',public=self.root/'public',cache=self.root/'cache',start_worker=False,
            runner=lambda args,**options:self.calls.append(args))
        self.unit=self.root/'engine.service';self.patch=patch.object(setup,'ENGINE_UNIT',self.unit);self.patch.start();self.addCleanup(self.patch.stop)
        stat=Path.stat
        def owned_unit(path,*args,**kwargs):
            result=stat(path,*args,**kwargs)
            if path==self.unit:
                values=list(result);values[4]=0;return os.stat_result(values)
            return result
        owner=patch.object(Path,'stat',owned_unit);owner.start();self.addCleanup(owner.stop)
        self.account=patch('pwd.getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid(),pw_gid=os.getegid()))
        self.account.start();self.addCleanup(self.account.stop)
        self.chown=patch.object(setup.os,'chown');self.chown.start();self.addCleanup(self.chown.stop)

    def test_trusted_sibling_launchers_install_idempotently_without_service_actions(self):
        self.manager.install_probe_tools();folder=self.manager.root/'bin';probe=folder/'ffprobe'
        self.assertTrue((folder/'ffmpeg').is_symlink());self.assertEqual(os.readlink(folder/'ffmpeg'),'/usr/bin/ffmpeg')
        self.assertIn('/opt/opente3/project/tools/local_probe_guard.py "$@"',probe.read_text())
        self.assertEqual(probe.stat().st_mode&0o777,0o755)
        self.assertEqual((self.manager.cache/'probe-slots').stat().st_mode&0o777,0o700)
        inode=probe.stat().st_ino;self.manager.install_probe_tools();self.assertEqual(probe.stat().st_ino,inode)
        self.assertEqual(self.calls,[])

    def test_authorized_start_migrates_once_preserving_unit_and_source_options(self):
        before=deepcopy(self.manager.values)
        original=local_channels.engine_unit().replace('/var/lib/opentivo-local-channels/bin/ffmpeg','/usr/bin/ffmpeg').replace('UMask=0077','UMask=0077\nNice=10')
        self.unit.write_text(original);self.manager._start_engine()
        self.assertEqual(self.unit.read_text(),original.replace('--ffmpeg /usr/bin/ffmpeg ','--ffmpeg '+str(self.manager.root/'bin/ffmpeg')+' '))
        self.assertEqual(self.calls,[['systemctl','daemon-reload'],['systemctl','restart',setup.ENGINE]])
        self.assertEqual(self.manager.values,before)
        self.calls.clear();self.manager._start_engine();self.assertEqual(self.calls,[['systemctl','start',setup.ENGINE]])

    def test_unknown_encoder_unit_is_preserved_without_service_restart(self):
        original='[Service]\nExecStart=/usr/bin/jellyfin --ffmpeg /custom/encoder --nowebclient\n'
        self.unit.write_text(original)
        with self.assertRaises(setup.LocalChannelsError):self.manager._start_engine()
        self.assertEqual(self.unit.read_text(),original);self.assertEqual(self.calls,[])

    def test_new_engine_unit_selects_only_its_trusted_private_probe_directory(self):
        unit=local_channels.engine_unit()
        self.assertIn('--ffmpeg /var/lib/opentivo-local-channels/bin/ffmpeg ',unit)
        self.assertIn('User=opentivo-local-channels',unit)
        self.assertNotIn('--ffmpeg /usr/bin/ffmpeg ',unit)

    def owned_legacy(self):
        original=local_channels.engine_unit().replace('/var/lib/opentivo-local-channels',str(self.manager.root))
        original=original.replace('/var/cache/opentivo-local-channels',str(self.manager.cache))
        original=original.replace('--ffmpeg '+str(self.manager.root/'bin/ffmpeg'),'--ffmpeg /usr/bin/ffmpeg')
        original=original.replace('UMask=0077','UMask=0077\nNice=10')
        self.unit.write_text(original)
        self.manager.values.update(installed=True,revision=4,applied_revision=4)
        return original

    def test_helper_startup_migrates_stable_owned_unit_once_without_applying_sources(self):
        original=self.owned_legacy();before=deepcopy(self.manager.values)
        with patch.object(self.manager,'_apply',side_effect=AssertionError('Unexpected source apply')):
            self.assertTrue(self.manager.migrate_probe_guard_on_start())
            self.assertFalse(self.manager.migrate_probe_guard_on_start())
        self.assertEqual(self.unit.read_text(),original.replace('--ffmpeg /usr/bin/ffmpeg ','--ffmpeg '+str(self.manager.root/'bin/ffmpeg')+' '))
        self.assertEqual(self.calls,[['systemctl','daemon-reload'],['systemctl','restart',setup.ENGINE]])
        self.assertEqual(self.manager.values,before);self.assertIsNone(self.manager.worker)
        self.assertFalse(self.manager.changed.is_set())

    def test_installed_constructor_never_performs_startup_engine_migration(self):
        original=self.owned_legacy();self.manager._persist()
        other=setup.Manager(state=self.manager.root,public=self.manager.public,cache=self.manager.cache,
                            start_worker=False,runner=lambda args,**kw:self.calls.append(args))
        self.assertIsNone(other.worker);self.assertEqual(self.calls,[])
        self.assertEqual(self.unit.read_text(),original)

    def test_pending_settings_work_defers_migration_with_no_unit_or_source_changes(self):
        original=self.owned_legacy();saved=deepcopy(self.manager.values)
        for changes in (dict(installed=False),dict(revision=5),dict(pending_delete=[dict(kind='epg',id='fixture')])):
            with self.subTest(changes=changes):
                self.manager.values={**deepcopy(saved),**changes};before=deepcopy(self.manager.values)
                self.assertFalse(self.manager.migrate_probe_guard_on_start())
                self.assertEqual(self.manager.values,before)
        self.manager.values=saved;self.manager.changed.set()
        self.assertFalse(self.manager.migrate_probe_guard_on_start());self.manager.changed.clear()
        self.manager.install_requested=True
        self.assertFalse(self.manager.migrate_probe_guard_on_start());self.manager.install_requested=False
        self.manager.worker=object();self.assertFalse(self.manager.migrate_probe_guard_on_start())
        self.assertEqual(self.calls,[]);self.assertEqual(self.unit.read_text(),original)

    def test_foreign_units_and_concurrent_foreign_edits_are_preserved(self):
        original=self.owned_legacy()
        for foreign in (original.replace('User=opentivo-local-channels','User=somebody-else'),
                        original.replace(str(self.manager.root/'server'),'/foreign/server'),
                        original.replace('--ffmpeg /usr/bin/ffmpeg ','--ffmpeg /custom/ffmpeg '),
                        original.replace('--nowebclient','--nowebclient --other-option')):
            self.unit.write_text(foreign);self.assertFalse(self.manager.migrate_probe_guard_on_start())
            self.assertEqual(self.unit.read_text(),foreign);self.assertEqual(self.calls,[])
        self.unit.write_text(original);foreign=original.replace('User=opentivo-local-channels','User=somebody-else')
        with patch.object(self.manager,'install_probe_tools',side_effect=lambda:self.unit.write_text(foreign)):
            with self.assertRaises(setup.LocalChannelsError):self.manager.migrate_probe_guard_on_start()
        self.assertEqual(self.unit.read_text(),foreign);self.assertEqual(self.calls,[])
        self.unit.unlink();target=self.root/'foreign.service';target.write_text(original);self.unit.symlink_to(target)
        self.assertFalse(self.manager.migrate_probe_guard_on_start())
        self.assertTrue(self.unit.is_symlink());self.assertEqual(target.read_text(),original);self.assertEqual(self.calls,[])

    def test_failed_service_restart_restores_owned_legacy_unit_for_retry(self):
        original=self.owned_legacy();failed=[False]
        def runner(args,**kwargs):
            self.calls.append(args)
            if args==['systemctl','restart',setup.ENGINE] and not failed[0]:
                failed[0]=True;raise setup.LocalChannelsError('Fixture restart failure')
        self.manager.runner=runner
        with self.assertRaises(setup.LocalChannelsError):self.manager.migrate_probe_guard_on_start()
        self.assertEqual(self.unit.read_text(),original)
        self.assertTrue(self.manager.migrate_probe_guard_on_start())
        self.assertEqual(self.calls.count(['systemctl','restart',setup.ENGINE]),2)
        self.assertNotIn('--ffmpeg /usr/bin/ffmpeg ',self.unit.read_text())

    def test_committed_updater_restart_can_migrate_but_earlier_update_phases_defer(self):
        original=self.owned_legacy();read=setup.read_json
        for phase in ('validating','copying','preparing','installing','finalizing'):
            with self.subTest(phase=phase),patch.object(setup,'read_json',side_effect=lambda path,default:dict(phase=phase) if str(path)=='/run/opentivo-update/state.json' else read(path,default)):
                self.assertFalse(self.manager.migrate_probe_guard_on_start())
                self.assertEqual(self.unit.read_text(),original);self.assertEqual(self.calls,[])
        with patch.object(setup,'read_json',side_effect=lambda path,default:dict(phase='restarting') if str(path)=='/run/opentivo-update/state.json' else read(path,default)):
            self.assertTrue(self.manager.migrate_probe_guard_on_start())

    def test_main_migrates_before_exposing_worker_or_control_server(self):
        events=[]
        class Boundary(Exception):pass
        class Manager:
            def __init__(self,**kwargs):
                self.assertion=kwargs;events.append(('manager',kwargs))
            def migrate_probe_guard_on_start(self):events.append('migration')
            def start_worker(self):events.append('worker')
        def server(*args,**kwargs):events.append('server');raise Boundary
        account=SimpleNamespace(pw_uid=os.geteuid(),pw_gid=os.getegid())
        with patch.object(setup,'Manager',Manager),patch.object(setup,'PUBLIC',self.manager.public),\
             patch.object(setup.socketserver,'ThreadingUnixStreamServer',side_effect=server),\
             patch.object(setup.os,'geteuid',return_value=0),\
             patch.dict(sys.modules,{'linux_host':SimpleNamespace(runtime_account=lambda:account)}):
            with self.assertRaises(Boundary):setup.main()
        self.assertEqual(events,[('manager',dict(start_worker=False)),'migration','worker','server'])


if __name__=='__main__':unittest.main()
