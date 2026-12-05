"""Selecting local TV keeps its private engine outside server management."""
import configparser
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import debian_config

class LocalSelectionTests(unittest.TestCase):
    def setUp(self):
        self.config=configparser.ConfigParser(interpolation=None)
        self.config.read_string('''[jellyfin]
server = http://example.invalid
access_token = fixture
provider_name = Main
[jellyfin.local]
server = http://127.0.0.1:8097
access_token = fixture
provider_name = Local Channels
hidden = true
internal_provider = local_channels
[livetv]
servers = jellyfin.local
''')

    def test_local_tv_is_selectable_but_private_account_is_not_managed(self):
        self.assertEqual([row['section'] for row in debian_config.live_tv_source_choices(self.config)],
                         ['jellyfin','jellyfin.local'])
        self.assertEqual([row['section'] for row in debian_config.managed_jellyfin_servers(self.config)],['jellyfin'])
        self.assertEqual(debian_config.live_tv_servers(self.config),['jellyfin.local'])

    def test_hidden_network_accounts_are_not_exposed(self):
        self.config['jellyfin']['hidden']='true'
        self.assertEqual([row['section'] for row in debian_config.live_tv_source_choices(self.config)],['jellyfin.local'])

    def test_settings_names_local_choice_and_keeps_tv_selector(self):
        import opente3_menu
        with patch('debian_config.read_settings',return_value=self.config), \
             patch('local_channels.status',return_value={'installed':True}), \
             patch('battery_info.snapshot',return_value={'available':False}), \
             patch('uhd.enabled',return_value=False), \
             patch('vod_autoplay.enabled',return_value=False):
            rows=opente3_menu.items()
        self.assertIn((opente3_menu.EVENTS['livetv'],'Live TV From: Local Channels'),rows)

if __name__=='__main__':unittest.main()
