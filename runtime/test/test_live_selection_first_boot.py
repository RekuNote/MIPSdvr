"""Publishing a derived preference must not block original database creation."""
import json,sqlite3,sys,tempfile,unittest
from contextlib import closing
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import live_selection

class FreshDatabaseTests(unittest.TestCase):
    def layout(self,folder):
        root=Path(folder);(root/'jellyfin').mkdir()
        (root/'jellyfin/jellyfin-channel-map.tsv').write_text('1\t0\t'+'a'*32+'\n')
        (root/'linuxfs/sessions/fresh/etc').mkdir(parents=True)
        return root

    def test_first_preference_is_published_without_creating_a_database(self):
        with tempfile.TemporaryDirectory() as folder:
            root=self.layout(folder)
            live_selection.publish(root,'fresh',initial=True)
            self.assertEqual((root/'linuxfs/sessions/fresh/etc/opente3-preferred-live-channel.tsv').read_text(),'1\t0\n')
            self.assertFalse((root/'linuxfs/runtime/db/UclDb.sqlite').exists())

    def test_schema_in_progress_is_read_only_then_real_hide_bits_take_over(self):
        with tempfile.TemporaryDirectory() as folder:
            root=self.layout(folder);database=root/'linuxfs/runtime/db/UclDb.sqlite'
            database.parent.mkdir(parents=True)
            with closing(sqlite3.connect(database)) as db, db:db.execute('CREATE TABLE Bootstrap(value)')
            self.assertEqual(live_selection.snapshot(root)[1],set())
            with closing(sqlite3.connect(database)) as db, db:
                db.execute('CREATE TABLE UclChannel(channelId,majorNumber,minorNumber)')
                db.execute('CREATE TABLE UclChannelBodyAnnex(channelId,bodyId,channelBitMask,channelBitValue)')
                db.execute('INSERT INTO UclChannel VALUES(101,1,0)')
                db.execute('INSERT INTO UclChannelBodyAnnex VALUES(101,0,2,0)')
            self.assertEqual(live_selection.snapshot(root)[1],{(1,0)})

if __name__=='__main__':unittest.main()
