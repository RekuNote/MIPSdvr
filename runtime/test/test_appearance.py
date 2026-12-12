"""Regional defaults, explicit overrides and original-list appearance navigation."""
import configparser
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import appearance
import appliance_settings
import debian_config
import jellyfin_server_menu


class Preferences(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.country=Path(self.folder.name)/'country'
        self.config=configparser.ConfigParser(interpolation=None)

    def test_unset_uk_uses_both_uk_defaults_without_writing_preferences(self):
        self.country.write_text('United Kingdom\n')
        self.assertEqual(appearance.resolve(self.config,country_path=self.country),
                         {'theme':'wine_red','layout':'home_live'})
        self.assertEqual(self.config.sections(),[])

    def test_unset_non_uk_and_missing_country_preserve_existing_blue_us_layout(self):
        for country in ('United States','Canada','Australia',''):
            self.country.write_text(country)
            self.assertEqual(appearance.resolve(self.config,country_path=self.country),
                             {'theme':'blue','layout':'tivo_central'})
        self.country.unlink()
        self.assertEqual(appearance.resolve(self.config,country_path=self.country)['theme'],'blue')

    def test_theme_and_layout_overrides_are_independent(self):
        self.country.write_text('United Kingdom')
        appearance.set_choice(self.config,'theme','blue')
        self.assertEqual(appearance.resolve(self.config,country_path=self.country),
                         {'theme':'blue','layout':'home_live'})
        appearance.set_choice(self.config,'layout','tivo_central')
        appearance.set_choice(self.config,'theme','wine_red')
        self.assertEqual(appearance.resolve(self.config,country_path=self.country),
                         {'theme':'wine_red','layout':'tivo_central'})

    def test_explicit_choices_survive_region_change_and_atomic_save(self):
        self.country.write_text('United Kingdom')
        appearance.set_choice(self.config,'theme','wine_red')
        appearance.set_choice(self.config,'layout','home_live')
        path=Path(self.folder.name)/'settings.ini'
        debian_config.save_settings(self.config,path)
        self.country.write_text('United States')
        self.assertEqual(appearance.resolve(debian_config.read_settings(path),country_path=self.country),
                         {'theme':'wine_red','layout':'home_live'})

    def test_invalid_saved_values_follow_region_not_arbitrary_environment(self):
        self.country.write_text('United Kingdom')
        self.config['appearance']={'theme':'purple','layout':'../../anything'}
        with patch.dict(os.environ,{'OPENTE3_UI_THEME':'purple'}):
            self.assertEqual(appearance.environment(self.config,country_path=self.country),
                             {'OPENTE3_UI_THEME':'wine_red','OPENTE3_UI_LAYOUT':'home_live'})

    def test_invalid_choice_cannot_create_or_change_settings(self):
        for key,value in (('theme','purple'),('layout','blue'),('unexpected','blue')):
            with self.assertRaises(ValueError):appearance.set_choice(self.config,key,value)
        self.assertEqual(self.config.sections(),[])


class NativeAppearance(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name);self.country=self.root/'country'
        self.country.write_text('United Kingdom')
        self.config=self.root/'settings.ini'
        self.config.write_text('[jellyfin]\nserver=http://fixture.invalid\naccess_token=fixture-only\n'
                               '[display]\nuhd=false\n')
        for p in (patch.dict(os.environ,{'OPENTE3_CONFIG':str(self.config),
                                       'OPENTE3_UI_THEME':'wine_red','OPENTE3_UI_LAYOUT':'home_live'}),
                  patch('subtitle_style.COUNTRY',self.country),
                  patch.object(appliance_settings.AppearanceMenu,'preview_heading'),
                  patch.object(appliance_settings.AppearanceMenu,'main'),
                  patch.object(jellyfin_server_menu.ServerMenu,'reopen',side_effect=AssertionError('No navigation replay')),
                  patch.object(jellyfin_server_menu.ServerMenu,'write',side_effect=AssertionError('Use the native list in place'))):
            p.start();self.addCleanup(p.stop)
        self.restart=Mock();self.menu=appliance_settings.AppearanceMenu(self.root,self.root,self.restart)

    def select(self,text):
        revision,_,_,rows=self.menu.native_snapshot()
        index=next(i for i,row in enumerate(rows) if row['text']==text)
        return self.menu.native_action(2,revision,index,'select')

    def test_two_settings_save_in_place_and_request_only_one_explicit_restart(self):
        self.assertEqual(self.menu.native_snapshot()[2],'Appearance')
        self.assertEqual(self.select('Themes: Wine Red'),'stay')
        self.assertEqual(self.select('Blue'),'stay')
        self.assertEqual(self.select('Back to Appearance'),'stay')
        self.assertEqual(self.select('Layout: Home & Live (UK)'),'stay')
        self.assertEqual(self.select('TiVo Central (US)'),'stay')
        self.assertEqual(self.select('Back to Appearance'),'stay')
        self.restart.assert_not_called()
        config=debian_config.read_settings()
        self.assertEqual(config['appearance']['theme'],'blue')
        self.assertEqual(config['appearance']['layout'],'tivo_central')
        self.assertEqual(config['jellyfin']['access_token'],'fixture-only')
        self.assertEqual(self.select('Apply and Restart'),'stay')
        self.menu.apply_appearance()
        self.restart.assert_called_once_with()
        self.assertEqual([row['text'] for row in self.menu.native_snapshot()[3]],['Restarting OpenTiVo...'])

    def test_back_from_choice_returns_to_appearance_without_exiting_widget(self):
        self.select('Themes: Wine Red')
        self.assertEqual(self.menu.native_action(2,self.menu.native_snapshot()[0],-1,'back'),'stay')
        self.assertEqual(self.menu.native_snapshot()[2],'Appearance')
        self.assertEqual(self.menu.native_action(2,self.menu.native_snapshot()[0],-1,'back'),'back')
        self.menu.main.assert_called_once_with()
        self.restart.assert_not_called()

    def test_stale_selection_does_not_save_or_restart(self):
        self.select('Themes: Wine Red');stale=self.menu.native_snapshot()[0]
        self.menu.layouts();self.menu.native_snapshot()
        self.assertEqual(self.menu.native_action(2,stale,0,'select'),'stay')
        self.assertFalse(debian_config.read_settings().has_section('appearance'))
        self.restart.assert_not_called()

    def test_existing_4k_preference_remains_available_and_preserves_appearance(self):
        self.select('4K Support (Experimental): Off')
        config=debian_config.read_settings()
        self.assertTrue(config.getboolean('display','uhd'))
        self.assertFalse(config.has_section('appearance'))
        self.assertEqual(self.menu.native_snapshot()[2],'Appearance')
        self.restart.assert_not_called()

    def test_text_cropping_is_explicit_opt_in_without_restart(self):
        self.assertIn('Text-aware thumbnail cropping: Off',[r['text'] for r in self.menu.native_snapshot()[3]])
        self.select('Text-aware thumbnail cropping: Off')
        config=debian_config.read_settings()
        self.assertTrue(config.getboolean('appearance','text_aware_thumbnail_cropping'))
        self.assertEqual(config['jellyfin']['access_token'],'fixture-only')
        self.assertFalse(config.getboolean('display','uhd'))
        self.select('Text-aware thumbnail cropping: On')
        self.assertFalse(debian_config.read_settings().getboolean('appearance','text_aware_thumbnail_cropping'))
        self.restart.assert_not_called()

    def test_failed_save_keeps_current_choice_and_shows_retriable_message(self):
        self.select('Themes: Wine Red')
        with patch('debian_config.save_settings',side_effect=PermissionError):self.select('Blue')
        rows=self.menu.native_snapshot()[3]
        self.assertIn('Wine Red (selected)',[r['text'] for r in rows])
        self.assertIn('Unable to save appearance. Please try again.',[r['text'] for r in rows])
        self.assertFalse(debian_config.read_settings().has_section('appearance'))
        self.restart.assert_not_called()

    def test_selecting_current_regional_default_creates_explicit_override(self):
        self.select('Themes: Wine Red');self.select('Wine Red (selected)')
        self.assertEqual(debian_config.read_settings()['appearance']['theme'],'wine_red')
        self.country.write_text('United States')
        self.assertEqual(appearance.resolve()['theme'],'wine_red')


class MenuIntegration(unittest.TestCase):
    def test_main_menu_keeps_native_ten_slot_limit_with_battery_and_two_sources(self):
        import opente3_menu
        config=configparser.ConfigParser(interpolation=None)
        for section in ('jellyfin','jellyfin.2'):
            config[section]={'server':'http://fixture.invalid','access_token':'fixture-only'}
        with patch('debian_config.read_settings',return_value=config), \
             patch('local_channels.status',return_value={'installed':True}), \
             patch('battery_info.snapshot',return_value={'available':True}):
            rows=opente3_menu.items()
        self.assertEqual(len(rows),10)
        self.assertIn((opente3_menu.EVENTS['appearance'],'Appearance'),rows)
        self.assertFalse(any('4K Support' in title for _,title in rows))

    def test_real_control_route_opens_the_native_appearance_controller(self):
        import jellyfin_media
        with tempfile.TemporaryDirectory() as folder, \
             patch('setup_linux_translation.data_root',return_value=Path(folder)), \
             patch('appliance_settings.open_menu',return_value=True) as open_menu:
            self.assertTrue(jellyfin_media.opente3_control('/control/opente3/appearance'))
            args=open_menu.call_args.args
            self.assertEqual(args[:3],('appearance',Path(folder),Path(folder)/'linuxfs/firmware'))


if __name__=='__main__':unittest.main()
