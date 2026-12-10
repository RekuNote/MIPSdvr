"""Experimental media providers remain opt-in and keep literal account scope."""
import configparser
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from debian_config import jellyfin_servers,connection_environment,other_servers_enabled
from jellyfin_catalog import Jellyfin
from media_servers import configured_kind,server_base_url


def settings(enabled=False):
    value=configparser.ConfigParser(interpolation=None)
    value.read_dict({'media':{'other_servers_experimental':str(enabled)},
        'jellyfin':{'server':'http://jellyfin.test','access_token':'jellyfin-test','user_id':'primary-user'},
        'jellyfin.2':{'server':'http://emby.test','access_token':'emby-test','user_id':'emby-user','type':'emby'},
        'jellyfin.3':{'server':'http://plex.test','access_token':'plex-test','user_id':'plex-user','type':'plex'}})
    return value


class MediaServerGateTests(unittest.TestCase):
    def test_default_off_hides_other_types_without_removing_credentials(self):
        config=settings();before={name:dict(config[name]) for name in config.sections()}
        self.assertFalse(other_servers_enabled(config))
        self.assertEqual([row['type'] for row in jellyfin_servers(config)],['jellyfin'])
        self.assertEqual({name:dict(config[name]) for name in config.sections()},before)

    def test_on_exposes_each_original_account_and_type(self):
        rows=jellyfin_servers(settings(True))
        self.assertEqual([row['type'] for row in rows],['jellyfin','emby','plex'])
        self.assertEqual([row['user_id'] for row in rows],['primary-user','emby-user','plex-user'])

    def test_primary_emby_is_unavailable_while_gate_off(self):
        config=settings();config['jellyfin']['type']='emby'
        config.remove_section('jellyfin.2');config.remove_section('jellyfin.3')
        self.assertEqual(connection_environment(config),{})
        config['media']['other_servers_experimental']='true'
        env=connection_environment(config)
        self.assertEqual(env['OPENTE3_MEDIA_SERVER_TYPE'],'emby')
        self.assertEqual(env['OPENTE3_JELLYFIN_USER_ID'],'primary-user')

    def test_local_jellyfin_remains_available_when_other_primary_disabled(self):
        config=settings();config['jellyfin']['type']='plex'
        config['jellyfin.local']={'server':'http://127.0.0.1:18096','access_token':'local-test',
            'internal_provider':'local_channels','hidden':'true'}
        env=connection_environment(config)
        self.assertEqual(env['OPENTE3_JELLYFIN_PROVIDER_SECTION'],'jellyfin.local')
        self.assertNotIn('OPENTE3_MEDIA_SERVER_TYPE',env)

    def test_explicit_and_configured_emby_cannot_request_while_off(self):
        config=settings()
        with patch('debian_config.read_settings',return_value=config),patch('jellyfin_catalog.urlopen') as network:
            with self.assertRaisesRegex(ValueError,'EXPERIMENTAL'):
                Jellyfin('http://emby.test','emby-test','user',server_type='emby')
            with self.assertRaisesRegex(ValueError,'EXPERIMENTAL'):
                Jellyfin('http://emby.test','emby-test','user')
            network.assert_not_called()

    def test_factory_constructs_emby_once_without_user_probe(self):
        from emby_client import EmbyClient
        with patch('debian_config.read_settings',return_value=settings(True)),patch('emby_client.urlopen') as network:
            client=Jellyfin('http://emby.test','emby-test','selected-user',server_type='emby')
            self.assertIsInstance(client,EmbyClient)
            self.assertEqual(client.user_id,'selected-user')
            self.assertEqual(client.url,'http://emby.test/emby')
            network.assert_not_called()

    def test_cached_constructor_keeps_gate_after_catalog_symbol_replacement(self):
        # Other runtime modules retain imported constructors across a catalog
        # reload. Their original class must still enforce the provider gate.
        with patch('debian_config.read_settings',return_value=settings()),patch('jellyfin_catalog.Jellyfin',type('NewCatalogClass',(),{})):
            with self.assertRaisesRegex(ValueError,'EXPERIMENTAL'):
                Jellyfin('http://emby.test','emby-test','user',server_type='emby')

    def test_cached_constructor_keeps_provider_after_catalog_symbol_replacement(self):
        from emby_client import EmbyClient
        with patch('debian_config.read_settings',return_value=settings(True)),patch('jellyfin_catalog.Jellyfin',type('NewCatalogClass',(),{})):
            client=Jellyfin('http://emby.test','emby-test','selected-user',server_type='emby')
            self.assertIsInstance(client,EmbyClient)

    def test_ordinary_jellyfin_construction_stays_original(self):
        with patch('debian_config.read_settings',return_value=settings()),patch('jellyfin_catalog.urlopen') as network:
            client=Jellyfin('http://jellyfin.test','jellyfin-test','original-user')
            self.assertIs(type(client),Jellyfin);self.assertEqual(client.url,'http://jellyfin.test')
            self.assertEqual(client.user_id,'original-user');network.assert_not_called()

    def test_factory_returns_plex_adapter_without_jellyfin_auth_or_probe(self):
        from plex_client import PlexClient
        with patch('debian_config.read_settings',return_value=settings(True)),patch('jellyfin_catalog.urlopen') as network:
            client=Jellyfin('http://plex.test','plex-test','selected-user',server_type='plex')
            self.assertIsInstance(client,PlexClient)
            self.assertEqual(client.url,'http://plex.test');network.assert_not_called()

    def test_type_lookup_requires_matching_account(self):
        config=settings(True)
        self.assertEqual(configured_kind('http://emby.test','emby-test',config),'emby')
        self.assertEqual(configured_kind('http://emby.test','other-account',config),'jellyfin')

    def test_reverse_proxy_emby_prefix_is_not_duplicated(self):
        self.assertEqual(server_base_url('emby','https://example.test/media/emby/'),'https://example.test/media/emby')
        self.assertEqual(server_base_url('emby','https://example.test/media'),'https://example.test/media/emby')


if __name__=='__main__':unittest.main()
