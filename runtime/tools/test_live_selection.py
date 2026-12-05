import json,os,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import live_selection as subject

class AutomaticSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.data=Path(self.temp.name)
        self.offline='1'*32;self.bbc='2'*32;self.hidden='3'*32;self.explicit='4'*32
        self.channels=[(1,0,self.offline),(13,0,self.hidden),(42,0,self.bbc),(43,0,self.explicit)]
        self.usable=[c for c in self.channels if c[0]!=13]
        self.entries=[{'id':c[2]} for c in self.channels]
        rows=[{'Id':self.offline,'_server':'jellyfin.3'},
              {'Id':self.bbc,'_server':'jellyfin'}, {'Id':self.hidden,'_server':'jellyfin'},
              {'Id':self.explicit,'_server':'jellyfin'}]
        self.source=SimpleNamespace(_channel_inventory=(0,rows),_live_unavailable={'jellyfin.3':0})
        subject.remember_present(self.data,self.source,self.entries)
        (self.data/'live-channel-health.json').write_text(json.dumps({
            self.offline:{'available':True},self.bbc:{'available':True},self.hidden:{'available':True}}))

    def tearDown(self):self.temp.cleanup()

    def test_offline_cached_first_channel_does_not_win_fallback(self):
        self.assertEqual(subject.automatic(self.data,self.channels,self.usable,self.hidden),(42,0,self.bbc))
        self.assertEqual(len(self.entries),4)

    def test_explicit_visible_current_selection_keeps_priority(self):
        self.assertEqual(subject.automatic(self.data,self.channels,self.usable,self.explicit),(43,0,self.explicit))

    def test_explicit_offline_source_uses_healthy_visible_fallback(self):
        self.assertEqual(subject.automatic(self.data,self.channels,self.usable,self.offline),(42,0,self.bbc))

    def test_healthy_hidden_channel_is_never_selected(self):
        self.assertNotEqual(subject.automatic(self.data,self.channels,self.usable), (13,0,self.hidden))

    def test_following_valid_explicit_channel_keeps_channel_order(self):
        with patch.object(subject,'snapshot',return_value=(self.channels,{(13,0)},set())):
            self.assertEqual(subject.following(self.data,self.bbc),(43,0,self.explicit))

    def test_missing_snapshot_keeps_explicit_selection(self):
        (self.data/'jellyfin/live-current-inventory.json').unlink()
        self.assertEqual(subject.automatic(self.data,self.channels,self.usable,self.explicit),(43,0,self.explicit))

    def test_inventory_file_contains_only_opaque_ids_and_is_private(self):
        path=self.data/'jellyfin/live-current-inventory.json';row=json.loads(path.read_text())
        self.assertNotIn(self.offline,row['identities'])
        self.assertEqual(set(row),{'checked_at','lineup','identities'})
        if os.name!='nt':self.assertEqual(path.stat().st_mode&0o777,0o600)

if __name__=='__main__':unittest.main()
