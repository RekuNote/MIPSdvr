"""Exercise the launcher's actual argument builder without launching firmware."""
import ast,io,sys,unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))

class Startup(unittest.TestCase):
    def setUp(self):
        source=ast.parse((ROOT/'tools/linux_translation.py').read_text())
        function=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=='channel_number_arguments')
        namespace={};exec(compile(ast.Module(body=[function],type_ignores=[]),'linux_translation.py','exec'),namespace)
        self.run=namespace['channel_number_arguments']
        self.menu=Mock(return_value=(Path('/session/menu.brf'),'/original/menu.brf'))
        self.setup_menu=Mock(return_value=(Path('/session/setup-menu.brf'),'/original/setup-menu.brf'))
        self.read=Mock(return_value=['canonical'])
        self.consume=Mock(return_value=None);self.ordinary=Mock(return_value=dict(environment={},binds=[]))
        self.modules={'channel_number_resources':SimpleNamespace(prepare=self.menu,prepare_setup=self.setup_menu),
            'channel_number_menu':SimpleNamespace(read_lineup=self.read),
            'channel_number_activation':SimpleNamespace(consume_validation_request=self.consume,session_configuration=self.ordinary)}
    def call(self):
        with patch.dict(sys.modules,self.modules),redirect_stdout(io.StringIO()):return self.run('/session','/data','/firmware')
    def test_default_adds_original_menu_and_no_numbering_environment(self):
        self.assertEqual(self.call(),['--ro-bind',str(Path('/session/menu.brf')),'/original/menu.brf',
                                     '--ro-bind',str(Path('/session/setup-menu.brf')),'/original/setup-menu.brf'])
        self.menu.assert_called_once();self.setup_menu.assert_called_once()
        self.ordinary.assert_called_once()
    def test_private_validation_settings_are_consumed_exactly_once_by_launch_route(self):
        self.consume.return_value=dict(environment={'OPENTE3_CHANNEL_NUMBER_ADAPTER':'1'},binds=[(Path('/session/table'),'/etc/opente3-channel-numbers.tsv')])
        result=self.call();self.ordinary.assert_not_called()
        self.assertEqual(result[-6:],['--setenv','OPENTE3_CHANNEL_NUMBER_ADAPTER','1','--ro-bind',str(Path('/session/table')),'/etc/opente3-channel-numbers.tsv'])
    def test_rejected_validation_never_falls_through_to_ordinary_custom(self):
        self.consume.side_effect=ValueError('stale')
        self.assertEqual(self.call(),['--ro-bind',str(Path('/session/menu.brf')),'/original/menu.brf',
                                     '--ro-bind',str(Path('/session/setup-menu.brf')),'/original/setup-menu.brf']);self.ordinary.assert_not_called()
    def test_existing_http_host_route_includes_exact_channel_number_controller(self):
        source=(ROOT/'tools/jellyfin_media.py').read_text()
        self.assertIn("'audio','torrents','channel-numbers'",source)
        self.assertIn("if kind=='channel-numbers':",(ROOT/'tools/host_controls.py').read_text())

if __name__=='__main__':unittest.main()
