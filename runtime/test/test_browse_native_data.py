"""Round-trip native Browse root/category/page IDs and preview facts."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys,threading,unittest,uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
with patch.dict(sys.modules,{'jellyfin_artwork':SimpleNamespace(shared_artwork=None)}):
    from jellyfin_ondemand import OnDemand,ROOT_ID,BROWSE_CATEGORIES,HOME_ENTRY_POINTS
from jellyfin_titles import Titles
class NativeBrowse(unittest.TestCase):
    def setUp(self):
        self.rows=[{'Id':uuid.UUID(int=1).hex,'Name':'Zulu good movie','Type':'Movie','ProductionYear':2020,
            'ProviderIds':{'Tmdb':'1'},'Overview':'Full supplied description','Genres':['Drama'],
            'People':[{'Name':'An Actor','Type':'Actor'}],'OfficialRating':'PG',
            'CommunityRating':9,'MediaSources':[{'MediaStreams':[{'Type':'Video'}]}]},
            {'Id':uuid.UUID(int=2).hex,'Name':'Alphabetic but unavailable','Type':'Movie',
             'ProviderIds':{'Tmdb':'2'},'IsMissing':True}]
        self.source=SimpleNamespace(library_page=lambda *a,**kw:{'Items':self.rows,'TotalRecordCount':2})
        self.demand=OnDemand.__new__(OnDemand)
        for key,value in dict(source=self.source,items={},numbers={},restore={},identity_path=None,
                              artwork=None,lock=threading.Lock(),persist_lock=threading.Lock()).items():setattr(self.demand,key,value)
        self.demand.titles=Titles(self.source);self.addCleanup(self.demand.titles.workers.shutdown)
    def reply(self,request):
        self.assertTrue(self.demand.handles(request));return self.demand.reply(request)
    def test_find_and_central_launch_points_share_original_category_ids(self):
        find=self.reply({'type':'mixMappingSearch','parentEntryPoint':'browseRoot','format':'idSequence'})
        central=self.reply({'type':'mixMappingSearch','parentMixId':[ROOT_ID],'format':'idSequence'})
        self.assertEqual(find['objectIdAndType'],central['objectIdAndType'])
        self.assertEqual(len(find['objectIdAndType']),5)
    def test_root_keeps_valid_local_mix_identity_and_native_left_navigation(self):
        root=self.reply({'type':'mixSearch','mixId':[ROOT_ID]})['mix'][0]
        self.assertEqual(root['mixId'],ROOT_ID);self.assertEqual(root['screenType'],'leftNavigation')
    def test_uk_home_entrypoints_resolve_existing_native_catalog_mixes(self):
        for entry,mix_id in HOME_ENTRY_POINTS.items():
            with self.subTest(entry=entry):
                result=self.reply({'type':'mixSearch','entryPoint':entry})['mix'][0]
                self.assertEqual(result['mixId'],mix_id)
                self.assertEqual(result['screenType'],'leftNavigation' if mix_id==ROOT_ID else 'posterBrowseMixed')
                self.assertFalse(result['leaf'])
        self.assertFalse(self.demand.handles({'type':'mixSearch','entryPoint':'unownedPartner'}))
    def test_uk_catch_up_pages_only_available_library_series(self):
        self.rows.append({'Id':uuid.UUID(int=3).hex,'Name':'Available TV series','Type':'Series',
                          'ProviderIds':{'Tvdb':'3'},'RecursiveItemCount':2})
        self.rows.append({'Id':uuid.UUID(int=4).hex,'Name':'Empty TV series','Type':'Series',
                          'ProviderIds':{'Tvdb':'4'},'RecursiveItemCount':0})
        mix=self.reply({'type':'mixSearch','entryPoint':'opente3CatchUp'})['mix'][0]
        sequence=self.reply({'type':'mixMappingSearch','parentMixId':[mix['mixId']],'format':'idSequence'})
        self.assertEqual(len(sequence['objectIdAndType']),1)
        result=self.reply({'type':'mixMappingSearch','parentMixId':[mix['mixId']],
                           'objectIdAndType':sequence['objectIdAndType']})
        self.assertEqual(result['mixMapping'][0]['childMix']['title'],'Available TV series')
    def test_native_id_sequence_resolves_to_labelled_tiles_and_original_preview(self):
        category='tivo:mx.2147482998'
        sequence=self.reply({'type':'mixMappingSearch','parentMixId':[category],'format':'idSequence'})
        self.assertEqual(len(sequence['objectIdAndType']),1)
        result=self.reply({'type':'mixMappingSearch','parentMixId':[category],'objectIdAndType':sequence['objectIdAndType']})
        tile=result['mixMapping'][0]['childMix']
        self.assertEqual(tile['title'],'Zulu good movie');self.assertEqual(tile['gridItemType'],'movie')
        self.assertEqual(tile['collectionForCollectionId']['description'],'Full supplied description')
        self.assertEqual(tile['collectionForCollectionId']['category'][0]['label'],'Drama')
        self.assertEqual(tile['collectionForCollectionId']['credit'][0]['first'],'An Actor')
    def test_categories_resolve_through_original_mix_query_with_preview_layout_contract(self):
        result=self.reply({'type':'mixSearch','mixId':list(BROWSE_CATEGORIES)})
        self.assertEqual([i['title'] for i in result['mix']],['Featured','Recently Added','Top Rated','Movies','TV Shows'])
        self.assertTrue(all(i['screenType']=='posterBrowseMixed' and i['hasContentLeafChildren'] for i in result['mix']))
    def test_batched_root_category_and_leaf_mix_ids_preserve_request_order(self):
        number=self.demand.remember(self.rows[0]);self.demand.title_variants=lambda n:[]
        ids=[ROOT_ID,'tivo:mx.2147482996',f'tivo:mx.{number}']
        result=self.reply({'type':'mixSearch','mixId':ids})
        self.assertEqual([r['mixId'] for r in result['mix']],ids)
        self.assertFalse(self.demand.handles({'type':'mixSearch','mixId':[ROOT_ID,'tivo:mx.17']}))
    def test_batched_category_and_leaf_mapping_ids_round_trip(self):
        number=self.demand.remember(self.rows[0]);category=2147482996
        ids=[str((404<<32)|category),str((404<<32)|number)]
        result=self.reply({'type':'mixMappingSearch','objectIdAndType':ids})
        self.assertEqual([r['childMixId'] for r in result['mixMapping']],
                         [f'tivo:mx.{category}',f'tivo:mx.{number}'])
        names=[f'tivo:mm.{number}',f'tivo:mm.{category}']
        result=self.reply({'type':'mixMappingSearch','mixMappingId':names})
        self.assertEqual([r['mixMappingId'] for r in result['mixMapping']],names)
if __name__=='__main__':unittest.main(verbosity=2)
