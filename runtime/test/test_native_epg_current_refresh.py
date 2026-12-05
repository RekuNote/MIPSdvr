"""Provider edits must reach native banner keys despite full future coverage."""
from pathlib import Path
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import native_epg_refresher as epg

class CurrentRefresh(unittest.TestCase):
    def test_covered_visible_channel_is_reimported_after_provider_changes(self):
        entries=[{'number':(529,0)},{'number':(569,0)},{'number':(571,0)}]
        far=1000+epg.HORIZON
        self.assertEqual(epg.current_refresh_numbers(entries,{529:far,569:far,571:far},{529,571},1000),[529,571])
    def test_visible_current_repair_precedes_missing_hidden_channels(self):
        entries=[{'number':(1,0)},{'number':(529,0)},{'number':(571,0)}]
        self.assertEqual(epg.current_refresh_numbers(entries,{529:9999999},{529},1000),[529,1,571])
    def test_unknown_selection_retains_coverage_repairs_and_ignores_subchannels(self):
        entries=[{'number':(1,0)},{'number':(2,0)},{'number':(3,1)}]
        self.assertEqual(epg.current_refresh_numbers(entries,{2:9999999},set(),1000),[1])

if __name__=='__main__':unittest.main()
