import ast
import configparser
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import find_torrents
import torrents


class FindTorrents(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.data=Path(self.temp.name)
        self.config=configparser.ConfigParser(interpolation=None)
        self.config['torrents']={'button_name':'My Downloads','secret':'must-never-be-published'}
        self.state={'ready':True,'enabled':True,'token':'must-never-be-published'}

    def test_wire_contains_only_normalized_public_label(self):
        self.config['torrents']['button_name']='  My\t Downloads  '
        folder=find_torrents.publish(self.data,self.state,self.config)
        self.assertEqual((folder/'entry').read_bytes(),find_torrents.MAGIC+b'My Downloads\n')
        self.assertNotIn(b'must-never',(folder/'entry').read_bytes())

    def test_uninstalled_not_ready_and_disabled_remove_stale_entry(self):
        for state in ({'enabled':True},{'ready':True,'enabled':False},
                      {'ready':'false','enabled':True},{'ready':True,'enabled':1},{},None):
            folder=find_torrents.publish(self.data,self.state,self.config)
            self.assertTrue((folder/'entry').is_file())
            find_torrents.publish(self.data,state,self.config)
            self.assertFalse((folder/'entry').exists())

    def test_valid_unicode_and_long_label_remain_bounded(self):
        self.config['torrents']['button_name']='🎬'*50
        folder=find_torrents.publish(self.data,self.state,self.config)
        body=(folder/'entry').read_bytes()
        self.assertEqual(body,find_torrents.MAGIC+('🎬'*40).encode()+b'\n')
        self.assertLessEqual(len(body),192)

    def test_control_only_label_uses_default(self):
        self.config['torrents']['button_name']='\x00\x01'
        folder=find_torrents.publish(self.data,self.state,self.config)
        self.assertEqual((folder/'entry').read_bytes(),find_torrents.MAGIC+b'Torrents\n')

    def test_repeated_publish_avoids_replacement_and_rename_is_atomic(self):
        folder=find_torrents.publish(self.data,self.state,self.config)
        with patch('find_torrents.tempfile.mkstemp',side_effect=AssertionError('unnecessary write')):
            find_torrents.publish(self.data,self.state,self.config)
        self.config['torrents']['button_name']='Downloads'
        find_torrents.publish(self.data,self.state,self.config)
        self.assertEqual((folder/'entry').read_bytes(),find_torrents.MAGIC+b'Downloads\n')
        self.assertEqual([p.name for p in folder.iterdir()],['entry'])

    def test_refresh_never_creates_a_session_or_starts_services(self):
        module=SimpleNamespace(data_root=lambda:self.data)
        with patch.dict(sys.modules,{'setup_linux_translation':module}):
            find_torrents.refresh(self.state)
        self.assertFalse((self.data/'torrents').exists())

    def test_status_refresh_updates_existing_wire_without_private_ipc(self):
        find_torrents.publish(self.data,self.state,self.config)
        (self.data/'status.json').write_text(json.dumps(self.state))
        module=SimpleNamespace(data_root=lambda:self.data)
        self.config['torrents']['button_name']='New label'
        with patch.dict(sys.modules,{'setup_linux_translation':module}),patch('torrents.ROOT',self.data),\
             patch('debian_config.read_settings',return_value=self.config),\
             patch('torrents.request',side_effect=AssertionError('no helper request')):
            self.assertEqual(torrents.status(),self.state)
        self.assertEqual((self.data/'torrents/native-find/entry').read_bytes(),find_torrents.MAGIC+b'New label\n')

    def test_status_failure_stays_disabled_and_removes_stale_wire(self):
        folder=find_torrents.publish(self.data,self.state,self.config)
        module=SimpleNamespace(data_root=lambda:self.data)
        with patch.dict(sys.modules,{'setup_linux_translation':module}),patch('torrents.ROOT',self.data):
            self.assertFalse(torrents.status()['ready'])
        self.assertFalse((folder/'entry').exists())

    def test_disabled_startup_binds_empty_directory_for_later_native_rebuild(self):
        with patch('torrents.status',return_value={}):result=find_torrents.arguments(self.data)
        folder=self.data/'torrents/native-find'
        self.assertEqual(result,['--ro-bind',str(folder),find_torrents.GUEST,
            '--setenv','OPENTE3_FIND_TORRENTS',find_torrents.GUEST+'/entry'])
        self.assertTrue(folder.is_dir());self.assertFalse((folder/'entry').exists())

    def test_launcher_handles_wire_failure_without_affecting_other_startup(self):
        source=ast.parse((ROOT/'tools/linux_translation.py').read_text())
        node=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=='find_torrent_arguments')
        namespace={};exec(compile(ast.Module(body=[node],type_ignores=[]),'launcher','exec'),namespace)
        with patch('find_torrents.arguments',side_effect=OSError('unreadable')),patch('sys.stdout',io.StringIO()):
            self.assertEqual(namespace['find_torrent_arguments'](self.data),[])


if __name__=='__main__':unittest.main()
