"""Experimental providers use the original setup flow and remain off by default."""
import configparser
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from first_run import FirstRun
import debian_config


class ServerSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.path=self.root/'settings.ini'
        self.path.write_text('[media]\nother_servers_experimental = true\n')
    def controller(self,kind='jellyfin',**kwargs):
        value=FirstRun(self.path,self.root/'runtime',server_type=kind,**kwargs)
        value._defer_finish=Mock();return value
    def gate(self,enabled):self.path.write_text('[media]\nother_servers_experimental = '+str(enabled).lower()+'\n')

    def test_default_flow_hides_provider_picker_and_other_credentials(self):
        self.path.write_text('');setup=self.controller();setup.source_choice()
        self.assertEqual([text for text,_ in setup.list_choices()],['Add Jellyfin Now','Add Local Channels'])
        for kind in ('emby','plex'):
            with self.assertRaises(ValueError):self.controller(kind)
    def test_enabled_first_boot_choice_uses_original_list_and_keeps_named_kind(self):
        setup=self.controller();setup.source_choice()
        self.assertEqual(setup.list_choices()[0][0],'Add Media Server Now')
        setup.pick_server_type();self.assertEqual(setup.screen_kind(),'list')
        self.assertEqual([name for name,_ in setup.list_choices()],['Jellyfin','Emby','Plex','Back'])
        setup.background=Mock();setup.choose_server_type('plex')
        self.assertEqual(setup.server_type,'plex');self.assertEqual(setup.token,'')
        setup.background.assert_called_once_with(setup.test_internet)
    def test_disabled_gate_blocks_a_controller_before_network_or_save(self):
        setup=self.controller('plex');setup.server_url='http://example.invalid:32400';setup.token='fixture';setup.user_id='owner'
        self.gate(False);before=self.path.read_bytes()
        with self.assertRaises(ValueError):setup.save()
        with self.assertRaises(ValueError),patch('first_run.request_json') as request:
            setup.json_request('library/sections')
        request.assert_not_called();self.assertEqual(before,self.path.read_bytes())
    def test_emby_url_headers_auth_and_user_id_are_native_provider_specific(self):
        setup=self.controller('emby');setup.background=Mock();setup.update('server','Server','',True)
        setup.submit('http://emby.example.invalid:8096')
        self.assertEqual(setup.server_url,'http://emby.example.invalid:8096/emby')
        with patch('first_run.request_json',return_value={}) as request:
            setup.json_request('Users/Me',token='fixture')
        args=request.call_args.args
        self.assertEqual(args[0],'http://emby.example.invalid:8096/emby/Users/Me')
        self.assertEqual(args[3]['X-Emby-Token'],'fixture');self.assertIn('X-Emby-Authorization',args[3]);self.assertNotIn('Authorization',args[3])
        self.assertTrue(args[3]['X-Emby-Authorization'].startswith('Emby '))
        setup.accept_auth(dict(AccessToken='fixture',User=dict(Id='1234')))
        self.assertEqual(setup.user_id,'1234')
    def test_emby_check_never_attempts_jellyfin_quick_connect(self):
        setup=self.controller('emby');setup.server_url='http://emby.example.invalid/emby'
        setup.json_request=Mock(return_value=dict(Version='4.9'))
        setup.check_server();self.assertFalse(setup.quick_enabled)
        self.assertEqual([call.args[0] for call in setup.json_request.call_args_list],['System/Info/Public'])
        self.assertEqual(setup.phase,'provider-name');self.assertIn('Emby',setup.title)
    def test_emby_guest_password_can_be_empty_without_logging_or_losing_it(self):
        setup=self.controller('emby');setup.username='guest';setup.server_url='http://example.invalid/emby'
        setup.json_request=Mock(return_value=dict(AccessToken='fixture',User=dict(Id='1234')))
        setup.load_guide=Mock();setup.authenticate('')
        self.assertEqual(setup.json_request.call_args.args[2],dict(Username='guest',Pw=''))
        setup.load_guide.assert_called_once_with();self.assertEqual(setup.user_id,'1234')
    def test_plex_skips_fake_password_login_and_masks_manual_token(self):
        setup=self.controller('plex');setup.update('server','Server','',True)
        setup.background=Mock();setup.submit('http://plex.example.invalid:32400')
        self.assertEqual(setup.phase,'provider-name')
        setup.submit('Living room Plex');self.assertEqual(setup.phase,'token');self.assertTrue(setup.secret)
        setup.update('token','Plex Access Token','fixture-secret',True,True)
        self.assertEqual(setup.state()['value'],'');self.assertTrue(setup.state()['password'])
        setup.submit('fixture');setup.background.assert_called_with(setup.authenticate_plex)
    def test_plex_verification_precedes_saved_identity_and_library_loading(self):
        setup=self.controller('plex');setup.server_url='http://plex.example.invalid:32400';setup.token='fixture'
        setup.load_guide=Mock()
        client=Mock();client.verify.return_value='f'*32
        with patch('plex_client.PlexClient',return_value=client) as constructor:setup.authenticate_plex()
        constructor.assert_called_once_with(setup.server_url,'fixture');client.verify.assert_called_once_with()
        self.assertEqual(setup.user_id,'f'*32);setup.load_guide.assert_called_once_with()
    def test_other_provider_can_save_vod_library_without_live_tv_access(self):
        for kind in ('emby','plex'):
            with self.subTest(kind=kind):
                setup=self.controller(kind);setup.server_url='http://example.invalid';setup.token='fixture';setup.user_id='f'*32;setup.provider_name='My named server'
                client=Mock();client.get.side_effect=[dict(Policy=dict(IsDisabled=False,EnableLiveTvAccess=False)),dict(Items=[dict(Id='library')])]
                with patch('jellyfin_catalog.Jellyfin',return_value=client) as constructor:setup.load_guide()
                self.assertTrue(setup.saved);self.assertEqual(setup.phase,'ready')
                self.assertEqual(constructor.call_args.kwargs['server_type'],kind)
                config=debian_config.read_settings(self.path)
                self.assertEqual(config['jellyfin']['type'],kind);self.assertEqual(config['jellyfin']['provider_name'],'My named server')
                self.assertTrue(all('LiveTv' not in call.args[0] for call in client.get.call_args_list))
    def test_extra_provider_preserves_existing_primary_and_other_private_fields(self):
        self.path.write_text(self.path.read_text()+'[jellyfin]\nserver=http://jellyfin.example.invalid\naccess_token=original\nprovider_name=Original name\n[audio]\nmuted=true\n')
        setup=self.controller('emby',add_server=True);setup.server_url='http://emby.example.invalid/emby';setup.token='fixture';setup.user_id='1234';setup.provider_name='Family media'
        before=debian_config.read_settings(self.path);setup.save_extra();after=debian_config.read_settings(self.path)
        self.assertEqual(dict(before['jellyfin']),dict(after['jellyfin']));self.assertEqual(after['audio']['muted'],'true')
        self.assertEqual(after['jellyfin.2']['type'],'emby');self.assertEqual(after['jellyfin.2']['provider_name'],'Family media')
    def test_plex_back_returns_to_name_then_url_and_cancels_add_without_saving(self):
        setup=self.controller('plex',add_server=True);setup.provider_name='Named Plex';setup.update('token','Plex Access Token','',True,True)
        setup.back();self.assertEqual(setup.phase,'provider-name');setup.back();self.assertEqual(setup.phase,'server')
        setup.back();self.assertTrue(setup.done.is_set());self.assertFalse(setup.saved)


class NativeServerMenuTests(unittest.TestCase):
    def setUp(self):
        from jellyfin_server_menu import ServerMenu
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.config=configparser.ConfigParser(interpolation=None)
        self.config.read_string('[media]\nother_servers_experimental=false\n[jellyfin]\nserver=http://example.invalid\naccess_token=fixture\nprovider_name=Keep my name\n')
        self.menu=ServerMenu(self.root,self.root,Mock());self.menu.preview_heading=Mock()
        self.read=patch('debian_config.read_settings',return_value=self.config);self.read.start();self.addCleanup(self.read.stop)
    def test_picker_is_unavailable_until_gate_is_enabled_and_uses_native_actions(self):
        self.menu.root=Mock();self.menu.write=Mock()
        self.menu.provider_picker();self.menu.root.assert_called_once();self.menu.write.assert_not_called()
        self.config['media']['other_servers_experimental']='true';self.menu.provider_picker()
        title,rows=self.menu.write.call_args.args
        self.assertEqual(title,'Add Media Server');self.assertEqual([name for name,_ in rows],['Jellyfin','Emby','Plex','Back to Media Servers'])
        with patch('jellyfin_media.start_add_server',return_value=True) as start:rows[2][1]()
        self.assertEqual(start.call_args.kwargs['server_type'],'plex');self.assertTrue(start.call_args.kwargs['arm'])
        self.assertEqual(self.menu.native_mode,'input')
    def test_toggle_preserves_provider_names_and_credentials(self):
        self.menu.root=Mock();before=dict(self.config['jellyfin'])
        with patch('debian_config.save_settings') as save:self.menu.toggle_other_servers()
        save.assert_called_once_with(self.config);self.assertTrue(debian_config.other_servers_enabled(self.config))
        self.assertEqual(before,dict(self.config['jellyfin']))
        self.menu.restart.assert_called_once_with()
    def test_paged_provider_menu_stays_within_original_ten_row_resource(self):
        import opente3_menu
        resource=self.root/opente3_menu.MENU;resource.parent.mkdir(parents=True);resource.write_bytes(b'fixture')
        for number in range(2,15):
            self.config['jellyfin.'+str(number)]=dict(server='http://example.invalid/'+str(number),access_token='fixture',provider_name='My server '+str(number))
        captured=[]
        def build(original,items,title):captured.append((list(items),title));return b'staged'
        with patch('opente3_menu.build',side_effect=build),patch('settings_autoboot.write_in_place'), \
             patch('opente3_menu._session_copy',return_value=self.root/'menu.brf'):
            for enabled in (False,True):
                self.config['media']['other_servers_experimental']=str(enabled).lower()
                for page in range(4):self.menu.root(page)
        for rows,title in captured:
            self.assertLessEqual(len(rows),10)
            self.assertEqual(sum('Other Media Servers (EXPERIMENTAL)' in label for _,label in rows),1)
            self.assertEqual(title,'Manage Media Servers' if any(label=='Add Media Server' for _,label in rows) else 'Manage Jellyfin Servers')
        self.assertIn('- "Keep my name"',[label for _,label in captured[0][0]])
    def test_library_selection_uses_actual_saved_provider_type(self):
        self.menu.server=Mock(return_value=dict(url='http://example.invalid',token='fixture',user_id='owner',type='plex'))
        with patch('jellyfin_server_menu.Jellyfin') as client,patch('jellyfin_server_menu.Libraries') as libraries:
            self.menu.libraries('jellyfin.2')
        client.assert_called_once_with('http://example.invalid','fixture','owner',server_type='plex')
        libraries.assert_called_once_with(client.return_value,'jellyfin.2')
    def test_existing_input_arm_channel_is_one_shot_and_ignores_entered_screen(self):
        import jellyfin_media
        controller=Mock(done=threading.Event(),entered=threading.Event())
        with patch.dict(jellyfin_media._add_server,dict(controller=controller,arm_requested=True),clear=True):
            self.assertTrue(jellyfin_media.input_arm_requested());self.assertFalse(jellyfin_media.input_arm_requested())
            controller.entered.set();jellyfin_media._add_server['arm_requested']=True
            self.assertFalse(jellyfin_media.input_arm_requested())


if __name__=='__main__':unittest.main()
