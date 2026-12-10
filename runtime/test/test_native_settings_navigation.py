"""Native Settings page transitions preserve the active list and revision guard."""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import host_controls
import jellyfin_server_menu
import torrents_settings


class HostNavigation(unittest.TestCase):
    def setUp(self):
        self.original_pages=[]
        def original_write(menu,title,rows):
            self.original_pages.append(title)
            menu.actions=[action for _,action in rows]
            menu.native_mode=None
        self.patches=[patch.object(jellyfin_server_menu.ServerMenu,'write',original_write),
                      patch.object(host_controls.HostMenu,'preview_heading'),
                      patch.object(host_controls.HostMenu,'reopen'),
                      patch.object(host_controls.HostMenu,'clear_learning'),
                      patch.object(host_controls,'save_bindings'),
                      patch.dict(sys.modules,{'host_hardware':types.SimpleNamespace(
                          request=Mock(return_value=[{'name':'Fixture receiver'}]))})]
        for item in self.patches:item.start();self.addCleanup(item.stop)
        self.menu=host_controls.HostMenu('/unused','/unused',lambda:None)

    def test_first_entry_keeps_original_page_then_ir_subpages_stay_in_list(self):
        self.menu.remote()
        self.assertEqual(self.original_pages,['Remote Control Setup'])
        self.assertIsNone(self.menu.native_mode)
        self.assertTrue(self.menu.act(1))  # IR Remote Setup
        revision,mode,title,rows=self.menu.native_snapshot()
        self.assertEqual((mode,title),('wifi','IR Remote Setup'))
        self.assertEqual(rows[1]['text'],'Fixture receiver')
        self.assertEqual(self.menu.native_action(2,revision,2,'select'),'stay')
        revision,mode,title,rows=self.menu.native_snapshot()
        self.assertEqual((mode,title),('wifi','Remote Control Setup'))
        self.assertEqual(self.menu.native_action(2,revision,1,'select'),'stay')
        self.assertEqual(self.menu.native_snapshot()[2],'IR Remote Setup')
        self.assertEqual(self.original_pages,['Remote Control Setup'])
        self.menu.reopen.assert_not_called()
        host_controls.save_bindings.assert_not_called()

    def test_back_uses_page_parent_without_closing_the_carrier(self):
        self.menu.remote();self.menu.act(1)
        revision=self.menu.native_snapshot()[0]
        self.assertEqual(self.menu.native_action(2,revision,-1,'back'),'stay')
        self.assertEqual(self.menu.native_snapshot()[2],'Remote Control Setup')

    def test_stale_page_selection_does_not_start_remote_learning(self):
        self.menu.remote();self.menu.act(1)
        previous=self.menu.native_snapshot()[0]
        self.menu.remote();current=self.menu.native_snapshot()[0]
        self.assertNotEqual(previous,current)
        self.assertEqual(self.menu.native_action(2,previous,0,'select'),'stay')
        self.assertIsNone(self.menu.learning_kind)

    def test_cancel_learning_returns_in_place_without_saving_bindings(self):
        self.menu.remote();self.menu.act(0)
        self.assertEqual(self.menu.learning_kind,'keyboard')
        self.assertEqual(self.menu.native_action(2,self.menu.native_revision,-1,'back'),'stay')
        self.assertIsNone(self.menu.learning_kind)
        self.assertEqual(self.menu.native_snapshot()[2],'Remote Control Setup')
        self.menu.reopen.assert_not_called()
        host_controls.save_bindings.assert_not_called()


class IndexerNavigation(unittest.TestCase):
    def setUp(self):
        with patch.object(torrents_settings.TorrentMenu,'preview_heading'):
            self.menu=torrents_settings.TorrentMenu('/unused','/unused',lambda:None)
        # Run only the selected backend callback synchronously, retaining the
        # real list controller and action/revision handling.
        self.menu.job=lambda work,finished=None:finished(work()) if finished else work()

    def test_add_lists_all_indexers_across_pages_without_keyboard(self):
        available=[{'id':str(i),'name':f'Indexer {i:03}'} for i in reversed(range(205))]
        with patch.object(torrents_settings,'request',return_value=available) as request, \
             patch.object(self.menu,'edit',side_effect=AssertionError('unexpected keyboard')), \
             patch.object(self.menu,'configure') as configure:
            self.menu.find_indexer()
            request.assert_called_once_with('indexers',configured=False)
            revision,mode,title,rows=self.menu.native_snapshot()
            self.assertEqual((mode,title),('wifi','Add Indexer'))
            self.assertEqual(rows[0]['text'],'Indexer 000')
            self.assertEqual(len(rows),103)
            self.assertEqual(self.menu.native_action(2,revision,100,'select'),'stay')
            revision,_,_,rows=self.menu.native_snapshot()
            self.assertEqual(rows[0]['text'],'Indexer 100')
            more=next(i for i,row in enumerate(rows) if row['text']=='More Indexers')
            self.menu.native_action(2,revision,more,'select')
            revision,_,_,rows=self.menu.native_snapshot()
            self.assertEqual(rows[0]['text'],'Indexer 200')
            self.assertEqual(self.menu.native_action(2,revision,4,'select'),'stay')
            configure.assert_called_once_with({'id':'204','name':'Indexer 204'})

    def test_empty_catalog_offers_refresh_and_back(self):
        with patch.object(torrents_settings,'request',return_value=[]):self.menu.find_indexer()
        rows=self.menu.native_snapshot()[3]
        self.assertEqual([row['text'] for row in rows],
                         ['No available indexers.','Refresh Available Indexers','Back'])
        self.assertIsNone(rows[0]['action'])


if __name__=='__main__':unittest.main()
