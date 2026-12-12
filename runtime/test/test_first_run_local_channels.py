"""First boot can configure device-owned TV without an external account."""
import configparser
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from first_run import FirstRun
from setup_http import Cancelled
import debian_config


READY=dict(installed=True,busy=False,phase='ready',percent=100)
LOCAL='''[jellyfin.local]
server = http://127.0.0.1:8097
access_token = fixture
user_id = 0123456789abcdef0123456789abcdef
internal_provider = local_channels
hidden = true
metadata_mode = api
provider_name = Local Channels
'''


class FirstLocalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.path=self.root/'settings.ini'
        self.path.write_text(LOCAL+'[remote]\nssh = true\n[audio]\nmuted = true\n')
        self.setup=FirstRun(self.path,self.root/'runtime')
        self.finished=[];self.setup._defer_finish=self.finished.append
        self.status=patch('local_channels.status',return_value=dict(READY)).start()
        self.streams=patch('local_channels.list_streams',return_value=[dict(id='fixture')]).start()
        self.epg=patch('local_channels.list_epg',return_value=[]).start()
        self.addCleanup(patch.stopall)

    def test_native_choice_precedes_internet_or_external_credentials(self):
        self.setup.background=Mock()
        server=self.setup.serve(port=0,navigate=False)
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        address='http://127.0.0.1:'+str(server.server_port)
        with urlopen(Request(address+'/entered',data=b'',method='POST')) as response:
            self.assertEqual(response.status,200)
        with urlopen(address+'/control/opente3/list-wire') as response:
            wire=response.read().decode()
        self.assertIn('\twifi\tChoose Your TV and Media Sources\n',wire)
        self.assertIn('0\tAdd Jellyfin Now\n0\tAdd Local Channels\n',wire)
        self.assertEqual(self.setup.screen_kind(),'list')
        self.assertTrue(json.loads((self.setup.root/'first-run-input.json').read_text())['native_list'])
        self.setup.background.assert_not_called()
        self.assertTrue(self.setup.entered.is_set())

    def test_external_choice_uses_existing_internet_and_signin_route(self):
        self.setup.source_choice();self.setup.background=Mock()
        self.setup.list_action(f'2\t{self.setup.revision}\t0\tselect')
        self.setup.background.assert_called_once_with(self.setup.test_internet)

    def test_add_server_retains_original_keyboard_without_source_choice(self):
        setup=FirstRun(self.path,self.root/'extra',add_server=True)
        server=setup.serve(port=0,navigate=False)
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        with urlopen(Request('http://127.0.0.1:'+str(server.server_port)+'/entered',data=b'',method='POST')):
            pass
        self.assertEqual(setup.phase,'server');self.assertEqual(setup.screen_kind(),'input')

    def test_installed_local_service_opens_source_configuration_without_signin(self):
        before=self.path.read_bytes()
        with patch('local_channels.request_install') as install:self.setup.install_local()
        install.assert_not_called();self.assertEqual(self.setup.phase,'local-menu')
        labels=[label for label,_ in self.setup.list_choices()]
        self.assertIn('Add Playlist or Stream',labels);self.assertIn('Add EPG Source',labels)
        self.assertEqual(before,self.path.read_bytes());self.assertFalse(self.setup.saved)

    def test_fresh_local_install_waits_until_service_reports_real_ready(self):
        self.status.side_effect=[dict(installed=False,busy=False,phase='new'),
                                 dict(installed=False,busy=True,phase='packages',percent=20),dict(READY)]
        with patch('local_channels.request_install') as install,patch('setup_http.AnyCancel.wait',return_value=False):
            self.setup.install_local()
        install.assert_called_once();self.assertEqual(self.setup.phase,'local-menu')
        self.assertFalse(self.setup.saved)

    def test_failure_is_retryable_and_back_preserves_settings(self):
        before=self.path.read_bytes();self.status.return_value=dict(installed=False,busy=False,phase='error')
        with patch('local_channels.request_install',side_effect=OSError('private details')):
            self.setup.install_local()
        self.assertEqual(self.setup.phase,'local-error')
        self.assertNotIn('private',[label for label,_ in self.setup.list_choices()])
        self.assertIn('Try Again',[label for label,_ in self.setup.list_choices()])
        self.setup.back();self.assertEqual(self.setup.phase,'source-choice')
        self.assertEqual(before,self.path.read_bytes());self.assertFalse(self.setup.saved)

    def test_dynamic_playlist_and_epg_addresses_are_saved_without_file_copies(self):
        for kind,function in [('streams','save_stream'),('epg','save_epg')]:
            with self.subTest(kind=kind):
                self.setup.begin_local_source(kind);self.setup.submit('My source')
                self.assertEqual(self.setup.phase,'local-url')
                url='https://example.invalid/dynamic?key=fixture%2F1&time=current'
                with patch('local_channels.'+function) as save:
                    self.setup.save_local_source(url)
                save.assert_called_once_with('My source',url)
                self.assertEqual(self.setup.phase,'local-menu');self.assertFalse(self.setup.saved)

    def test_stale_list_exit_does_not_cancel_new_input_page(self):
        self.setup.source_choice();revision=self.setup.revision
        self.setup.begin_local_source('streams')
        self.setup.list_action(f'2\t{revision}\t-1\tback')
        self.assertEqual(self.setup.phase,'local-name')
        self.setup.submit('Fixture');self.setup.back()
        self.assertEqual(self.setup.phase,'local-name');self.assertEqual(self.setup.value,'Fixture')

    def test_finish_needs_at_least_one_source_and_actual_imported_channel(self):
        self.streams.return_value=[];self.setup.finish_local()
        self.assertEqual(self.setup.phase,'local-menu');self.assertFalse(self.setup.saved)
        self.streams.return_value=[dict(id='fixture')]
        client=Mock(user_id='fixture');client.get.return_value=dict(Items=[])
        with patch('jellyfin_catalog.Jellyfin',return_value=client):self.setup.finish_local()
        self.assertEqual(self.setup.phase,'local-menu');self.assertFalse(self.setup.saved)
        self.assertFalse(self.finished)

    def test_finish_uses_provisioned_account_and_preserves_other_settings(self):
        client=Mock(user_id='fixture');client.get.return_value=dict(Items=[dict(Id='channel')])
        with patch('jellyfin_catalog.Jellyfin',return_value=client) as construct:self.setup.finish_local()
        self.assertEqual(construct.call_args.args,('http://127.0.0.1:8097','fixture','0123456789abcdef0123456789abcdef'))
        self.assertTrue(self.setup.saved);self.assertEqual(self.setup.phase,'ready');self.assertEqual(self.finished,[2])
        config=debian_config.read_settings(self.path)
        self.assertEqual(config['remote']['ssh'],'true');self.assertEqual(config['audio']['muted'],'true')
        self.assertEqual(config['startup']['autoboot'],'true');self.assertFalse(config.has_section('jellyfin'))

    def test_back_cancels_inflight_finish_before_it_can_save_or_complete(self):
        before=self.path.read_bytes();self.setup._work.generation=self.setup._generation
        self.setup._work.cancel=self.setup.connection_cancel
        client=Mock(user_id='fixture')
        def arrived(*args,**kwargs):
            back=threading.Thread(target=self.setup.back);back.start();back.join()
            return dict(Items=[dict(Id='channel')])
        client.get.side_effect=arrived
        with patch('jellyfin_catalog.Jellyfin',return_value=client),self.assertRaises(Cancelled):self.setup.finish_local()
        self.assertEqual(before,self.path.read_bytes());self.assertFalse(self.setup.saved)
        self.assertEqual(self.setup.phase,'source-choice')

    def test_back_after_local_completion_does_not_open_external_username(self):
        client=Mock(user_id='fixture');client.get.return_value=dict(Items=[dict(Id='channel')])
        with patch('jellyfin_catalog.Jellyfin',return_value=client):self.setup.finish_local()
        self.assertEqual(self.setup.phase,'ready');generation=self.setup._generation
        self.setup.background=lambda function,*args:function(*args)
        self.setup.back()
        self.assertEqual(self.setup.phase,'local-menu');self.assertFalse(self.setup.local_finished)
        self.assertGreater(self.setup._generation,generation)


class LocalEnvironmentTests(unittest.TestCase):
    def config(self,primary=''):
        config=configparser.ConfigParser(interpolation=None);config.read_string(LOCAL+primary);return config
    def test_only_device_owned_local_provider_can_complete_standalone_boot(self):
        config=self.config();before={key:dict(config[key]) for key in config.sections()}
        result=debian_config.connection_environment(config)
        self.assertEqual(result['OPENTE3_JELLYFIN_PROVIDER_SECTION'],'jellyfin.local')
        self.assertEqual(result['OPENTE3_JELLYFIN_URL'],'http://127.0.0.1:8097')
        self.assertEqual(before,{key:dict(config[key]) for key in config.sections()})
        config.remove_option('jellyfin.local','internal_provider')
        self.assertNotIn('OPENTE3_JELLYFIN_URL',debian_config.connection_environment(config))
    def test_complete_primary_is_preserved_and_incomplete_primary_falls_back(self):
        config=self.config('[jellyfin]\nserver=http://example.invalid\naccess_token=external\n')
        self.assertEqual(debian_config.connection_environment(config)['OPENTE3_JELLYFIN_TOKEN'],'external')
        config.remove_option('jellyfin','access_token')
        self.assertEqual(debian_config.connection_environment(config)['OPENTE3_JELLYFIN_PROVIDER_SECTION'],'jellyfin.local')
    def test_local_fallback_remains_one_local_provider_without_primary_duplicate(self):
        import jellyfin_source
        config=self.config();connection=debian_config.connection_environment(config)
        source=SimpleNamespace(client=Mock(),enable_library_cache=lambda:None)
        with patch.dict(os.environ,connection,clear=True),patch('debian_config.read_settings',return_value=config), \
             patch('jellyfin_source.load_local_config'),patch('jellyfin_source.Jellyfin',return_value=source.client) as client, \
             patch('jellyfin_source.ApiSource',return_value=source):
            result=jellyfin_source.configured_source('api')
        self.assertIs(result,source);self.assertEqual(result.provider_section,'jellyfin.local')
        self.assertEqual(client.call_count,1)


if __name__=='__main__':unittest.main()
