"""Every Remote Control Setup page re-enters with the Settings event, not Select."""
import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
try:import host_controls,jellyfin_server_menu as menus
except ImportError as error:raise unittest.SkipTest(str(error))


class HostPages(unittest.TestCase):
    def actions(self,menu):
        seen=[]
        with patch.object(menus.ServerMenu,'reopen',lambda self,target=None,allow_current=False,keys=(),action=None:seen.append(action)):menu.reopen()
        return seen

    def test_deeper_host_pages_use_the_settings_event(self):
        self.assertEqual(self.actions(object.__new__(host_controls.HostMenu)),['open-settings-submenu'])

    def test_server_pages_still_activate_the_focused_entry(self):
        self.assertEqual(self.actions(object.__new__(menus.ServerMenu)),[None])


class ReceiverCheck(unittest.TestCase):
    def page(self,answer):
        import host_hardware
        menu=object.__new__(host_controls.HostMenu);menu.receiver_status=None;menu.jobs=set();shown=[]
        menu.write=lambda title,rows:shown.append([row[0] for row in rows]);menu.job=lambda key,action:None
        with patch.object(host_hardware,'request',**answer):menu.ir_setup()
        return shown[-1]

    def test_receiver_is_listed_without_a_manual_check(self):
        self.assertEqual(self.page({'return_value':[{'name':'Receiver'}]})[:2],['Set Up IR Remote','Receiver'])

    def test_unavailable_service_still_offers_the_check(self):
        self.assertEqual(self.page({'side_effect':OSError})[0],'Check connected IR receivers')


if __name__=='__main__':unittest.main()
