"""A failed logo download keeps the same channel's prepared logo (Release54)."""
from pathlib import Path
import json,sys,tempfile,unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import channel_logos

ENTRIES=[{'id':'a'*32,'number':[52,0]},{'id':'b'*32,'number':[60,0]}]


class ChannelLogoKeepTest(unittest.TestCase):
    def run_prepare(self,folder,owners):
        logos=Path(folder)/'jellyfin/logos';logos.mkdir(parents=True)
        for m in (52,60):(logos/f'{m}.png').write_bytes(b'png')
        (logos/'owners.json').write_text(json.dumps(owners))
        with patch.object(channel_logos,'_fetch',lambda client,item,path:False):
            channel_logos.prepare(Path(folder),SimpleNamespace(client=object()),ENTRIES)
        return logos

    def test_same_channel_keeps_its_logo_when_the_fetch_fails(self):
        with tempfile.TemporaryDirectory() as d:
            logos=self.run_prepare(d,{'52':'a'*32,'60':'b'*32})
            self.assertTrue((logos/'52.png').exists());self.assertTrue((logos/'60.png').exists())

    def test_renumbered_channel_does_not_inherit_another_logo(self):
        with tempfile.TemporaryDirectory() as d:
            logos=self.run_prepare(d,{'52':'c'*32})
            self.assertFalse((logos/'52.png').exists());self.assertFalse((logos/'60.png').exists())
            self.assertEqual(json.loads((logos/'owners.json').read_text()),{})


if __name__=='__main__':unittest.main()
