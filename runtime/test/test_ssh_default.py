"""New installations start with SSH off; an owner's own choice is kept (Release55)."""
import configparser
import tempfile
import unittest
from pathlib import Path

PROJECT=Path(__file__).resolve().parents[1]


class SshDefaultTest(unittest.TestCase):
    @unittest.skipUnless((PROJECT/'packaging/debian/settings.ini').is_file(),'The settings template is not in the public source')
    def test_template_is_off(self):
        settings=configparser.ConfigParser(interpolation=None);settings.read(PROJECT/'packaging/debian/settings.ini')
        self.assertFalse(settings.getboolean('remote','ssh'))

    def test_dependency_setup_never_turns_ssh_on(self):
        text=(PROJECT/'packaging/debian/install-dependencies.sh').read_text()
        self.assertFalse([line for line in text.splitlines() if 'systemctl' in line and ' ssh.service' in line])

    def test_first_setup_keeps_an_existing_choice(self):
        from first_run import FirstRun as Setup
        for before,after in (('', 'false'),('[remote]\nssh = true\n','true'),('[remote]\nssh = false\n','false')):
            with self.subTest(before=before),tempfile.TemporaryDirectory() as folder:
                setup=Setup.__new__(Setup);setup.path=Path(folder)/'settings.ini';setup.path.write_text(before)
                setup.server_url='http://server';setup.token='t';setup.user_id='u';setup.provider_name='Jellyfin';setup.user=None
                setup.save()
                settings=configparser.ConfigParser(interpolation=None);settings.read(setup.path)
                self.assertEqual(settings['remote']['ssh'],after)


class WifiPowerTest(unittest.TestCase):
    def test_wifi_stays_awake_and_is_set_once(self):
        from debian_boot_config import wifi_power
        with tempfile.TemporaryDirectory() as folder:
            calls=[];folder=Path(folder);run=lambda command,**_:calls.append(command)
            self.assertFalse(wifi_power(folder/'missing',folder,run))
            self.assertTrue(wifi_power(folder,folder/'none',run));self.assertIn('wifi.powersave=2',(folder/'60-mipsdvr-wifi.conf').read_text())
            self.assertFalse(wifi_power(folder,folder/'none',run));self.assertEqual(len(calls),1)


if __name__=='__main__':unittest.main()
