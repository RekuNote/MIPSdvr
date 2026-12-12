"""Startup defaults follow the active display view without retuning an open Guide."""
import ast,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import live_selection as selection
from channel_numbers import Crosswalk


class StartupChoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.data=Path(self.temp.name);self.session='startup-fixture'
        self.directory=self.data/'linuxfs/sessions'/self.session/'etc';self.directory.mkdir(parents=True)
        self.news='1'*32;self.one='2'*32;self.two='3'*32
        self.channels=[(33,0,self.news),(42,0,self.one),(50,0,self.two)]
        self.entries=[{'id':identity,'number':(a,b)} for a,b,identity in self.channels]
        self.value={'version':1,'mode':'custom','overrides':{self.news:(601,0),self.one:(101,0),self.two:(102,0)}}
        self.table=self.directory/'opente3-channel-numbers.tsv'
        self.table.write_bytes(Crosswalk(self.entries,self.value).wire())

    def test_active_custom_uses_lowest_display_number_and_returns_original_identity(self):
        self.assertEqual(selection.startup(self.data,self.session,self.channels,self.channels),(42,0,self.one))
        self.assertEqual(self.channels,[(33,0,self.news),(42,0,self.one),(50,0,self.two)])

    def test_default_or_missing_activation_uses_native_order_despite_pending_custom_preferences(self):
        folder=self.data/'jellyfin';folder.mkdir();(folder/'channel-number-preferences.json').write_text(json.dumps(self.value))
        self.table.unlink()
        self.assertEqual(selection.startup(self.data,self.session,self.channels,self.channels),(33,0,self.news))
        self.table.write_bytes(b'OPENTE3_CHANNEL_NUMBERS\t1\tdefault\n')
        self.assertEqual(selection.startup(self.data,self.session,self.channels,self.channels),(33,0,self.news))

    def test_hidden_and_unavailable_candidates_are_removed_before_display_sorting(self):
        with patch.object(selection,'snapshot',return_value=(self.channels,{(42,0)},{self.news})):
            selection.publish(self.data,self.session,initial=True)
        self.assertEqual((self.directory/'opente3-preferred-live-channel.tsv').read_text(),'50\t0\n')

    def test_startup_ignores_last_watched_and_health_preference_but_runtime_explicit_choice_still_wins(self):
        folder=self.data/'jellyfin';folder.mkdir();last=folder/'last-live-channel.json';last.write_text(json.dumps({'id':self.news}))
        (self.data/'live-channel-health.json').write_text(json.dumps({self.news:{'available':True}}))
        with patch.object(selection,'snapshot',return_value=(self.channels,set(),set())):
            selection.publish(self.data,self.session,initial=True)
        self.assertEqual((self.directory/'opente3-preferred-live-channel.tsv').read_text(),'42\t0\n')
        self.assertEqual(json.loads(last.read_text()),{'id':self.news})
        self.assertEqual(selection.automatic(self.data,self.channels,self.channels,self.news),(33,0,self.news))

    def test_regular_publication_preserves_populated_session_choice_and_never_retunes(self):
        preferred=self.directory/'opente3-preferred-live-channel.tsv';preferred.write_text('50\t0\n')
        with patch.object(selection,'snapshot',return_value=(self.channels,set(),set())):
            selection.publish(self.data,self.session)
        self.assertEqual(preferred.read_text(),'50\t0\n')

    def test_empty_early_received_snapshot_can_seed_lowest_once_visibility_is_ready(self):
        with patch.object(selection,'snapshot',return_value=(self.channels,{(a,b) for a,b,_ in self.channels},set())):
            selection.publish(self.data,self.session,initial=True)
        preferred=self.directory/'opente3-preferred-live-channel.tsv';self.assertEqual(preferred.read_text(),'')
        with patch.object(selection,'snapshot',return_value=(self.channels,set(),set())):
            selection.publish(self.data,self.session)
        self.assertEqual(preferred.read_text(),'42\t0\n')

    def test_wrong_identity_or_incomplete_custom_table_cannot_rebind_startup_channel(self):
        for raw in (self.table.read_bytes().replace(self.one.encode(),b'4'*32),b'OPENTE3_CHANNEL_NUMBERS\t1\tcustom\n'):
            self.table.write_bytes(raw)
            self.assertEqual(selection.startup(self.data,self.session,self.channels,self.channels),(33,0,self.news))

    def test_launcher_stages_startup_after_actual_custom_activation(self):
        source=ast.parse((ROOT/'tools/linux_translation.py').read_text())
        function=next(node for node in source.body if isinstance(node,ast.FunctionDef) and node.name=='build_command')
        calls=[node for node in ast.walk(function) if isinstance(node,ast.Call) and isinstance(node.func,ast.Name)]
        activation=next(node.lineno for node in calls if node.func.id=='channel_number_arguments')
        publications=[node for node in calls if node.func.id=='publish']
        self.assertEqual(len(publications),1);self.assertGreater(publications[0].lineno,activation)
        self.assertTrue(any(keyword.arg=='initial' and isinstance(keyword.value,ast.Constant) and keyword.value.value is True for keyword in publications[0].keywords))

if __name__=='__main__':unittest.main()
