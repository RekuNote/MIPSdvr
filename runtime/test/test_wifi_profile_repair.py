import sys,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import wifi_bridge as wifi

class ProfileRepair(unittest.TestCase):
    def run_connect(self,security='WPA-PSK',fail=False):
        bridge=wifi.Bridge(Path('.'));bridge.config=dict(ssid='"Chosen"',psk='"test-secret"',key_mgmt=security)
        calls=[]
        def command(*args,**kwargs):
            calls.append(args)
            if args[:3]==('-t','-f','UUID,TYPE'):return SimpleNamespace(stdout='chosen:802-11-wireless\nother:802-11-wireless\n',returncode=0)
            if args[:2]==('-g','802-11-wireless.ssid'):return SimpleNamespace(stdout='Chosen\n' if args[-1]=='chosen' else 'Other\n',returncode=0)
            return SimpleNamespace(stdout='',returncode=int(fail and args[:2]==('connection','modify')))
        class Immediate:
            def __init__(self,target,daemon):self.target=target
            def start(self):self.target()
        with patch.object(wifi,'nmcli',side_effect=command),patch.object(wifi,'device',return_value='wlan0'),patch.object(wifi.threading,'Thread',Immediate),patch('builtins.print'):
            bridge.connect()
        return bridge,calls
    def test_repair_selected_profile_security_before_connect(self):
        bridge,calls=self.run_connect()
        edits=[c for c in calls if c[:2]==('connection','modify')]
        self.assertEqual(len(edits),1);self.assertEqual(edits[0][3],'chosen')
        self.assertIn('wifi-sec.key-mgmt',edits[0]);self.assertIn('wpa-psk',edits[0])
        self.assertLess(calls.index(edits[0]),next(i for i,c in enumerate(calls) if c[:3]==('device','wifi','connect')))
        self.assertFalse(bridge.rejected)
    def test_open_network_does_not_edit_security(self):
        _,calls=self.run_connect('NONE')
        self.assertFalse(any(c[:2]==('connection','modify') for c in calls))
    def test_failed_repair_stops_before_connect(self):
        bridge,calls=self.run_connect(fail=True)
        self.assertTrue(bridge.rejected)
        self.assertFalse(any(c[:3]==('device','wifi','connect') for c in calls))

if __name__=='__main__':unittest.main()
