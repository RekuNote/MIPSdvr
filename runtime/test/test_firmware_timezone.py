import os
import tempfile
import unittest
from pathlib import Path
from firmware_timezone import arguments,prepare


class FirmwareTimezoneTests(unittest.TestCase):
    def test_selected_zone_bytes_bound_without_region_override(self):
        # Distinct TZif payloads represent different saved host selections;
        # the adapter must copy either exactly, never insert London defaults.
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);zone=root/'localtime';session=root/'session';session.mkdir()
            for marker in (b'America/Toronto',b'Europe/London',b'America/Vancouver'):
                data=b'TZif2'+b'\0'*39+marker;zone.write_bytes(data)
                timezone,binds=prepare(session,zone)
                self.assertEqual(timezone,':/etc/localtime')
                self.assertEqual(binds[0][1],'/etc/localtime')
                self.assertEqual(binds[0][0].read_bytes(),data)
                self.assertEqual(zone.read_bytes(),data)

    def test_command_uses_explicit_guest_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);zone=root/'zone';zone.write_bytes(b'TZif'+b'\0'*40)
            args=arguments(root,zone)
            self.assertEqual(args[:3],['--setenv','TZ',':/etc/localtime'])
            self.assertEqual(args[-1],'/etc/localtime')
            self.assertNotIn('Europe/London',args)

    def test_missing_or_invalid_file_falls_back_to_utc(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);missing=root/'missing'
            self.assertEqual(prepare(root,missing),('UTC0',[]))
            missing.write_bytes(b'America/Toronto')
            self.assertEqual(prepare(root,missing),('UTC0',[]))

    @unittest.skipIf(os.name=='nt','Symlink-source behavior is checked on the Linux appliance')
    def test_symlink_source_resolves_to_saved_zone(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);zone=root/'Toronto';zone.write_bytes(b'TZif2'+b'\0'*40)
            link=root/'localtime';link.symlink_to(zone)
            self.assertEqual(prepare(root,link)[1][0][0].read_bytes(),zone.read_bytes())


if __name__=='__main__':unittest.main()
