"""New channels get their logo index once the import creates them (Release53)."""
from pathlib import Path
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from jellyfin_guide import channel_script

ENTRIES=[{'id':'a'*32,'name':'BBC One','number':[1,0]},{'id':'b'*32,'name':'BBC Two','number':[2,0]}]


class ChannelLogoIndexTest(unittest.TestCase):
    def test_logo_index_set_after_creation_only_for_prepared_logos(self):
        script=channel_script(ENTRIES,logo_majors=[1])
        self.assertLess(script.index('TvNpkChannelCreateRealQuery'),script.index('UPDATE CsChannel SET logoIndex'))
        self.assertIn('majorNumber IN (1)',script)
        self.assertIn('logoIndex IS NULL',script)

    def test_no_logos_adds_no_database_step(self):
        self.assertNotIn('UPDATE CsChannel',channel_script(ENTRIES))


if __name__=='__main__':unittest.main()
