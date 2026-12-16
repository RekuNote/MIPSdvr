"""Native series locators stay collection-only from Store through My Shows."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
with patch.dict(sys.modules,{'jellyfin_artwork':SimpleNamespace(shared_artwork=None)}):
    from jellyfin_ondemand import OnDemand
from native_download_inventory import NativeDownloads,object_id
from jellyfin_torrents import scoped as torrents_scoped


class BookmarkLocators(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.series=0x20000001;self.movie=0x20000002
        self.catalog=OnDemand.__new__(OnDemand)
        self.catalog.items={self.series:{'Id':uuid.UUID(int=1).hex,'Type':'Series','Name':'Saved Series','Overview':'Series plot'},
            self.movie:{'Id':uuid.UUID(int=2).hex,'Type':'Movie','Name':'Saved Movie'}}
        self.catalog.restore={};self.catalog.bookmarks={};self.catalog.lock=threading.RLock()
        self.catalog.numbers={item['Id']:n for n,item in self.catalog.items.items()}
        self.catalog.source=SimpleNamespace();self.catalog.artwork=None;self.catalog.identity_path=None
        self.catalog.bookmark_path=Path(self.temp.name)/'watchlist.json'
        self.catalog.ensure_item=lambda n:self.assertIn(n,self.catalog.items)
        self.provider=SimpleNamespace(on_demand=self.catalog)
        self.inventory=NativeDownloads(self.provider,items=lambda:[])

    def store(self,n,**fields):
        return self.catalog.reply({'type':'contentLocatorStore','collectionId':f'tivo:cl.{n}',**fields})

    def test_store_series_uses_original_collection_only_locator(self):
        row=self.store(self.series)
        self.assertEqual(row['collectionId'],f'tivo:cl.{self.series}')
        self.assertNotIn('contentId',row)
        self.assertNotIn('contentId',self.catalog.bookmarks[str(self.series)])
        self.assertEqual(row['contentLocatorId'],f'tivo:ctl.{self.series}')

    def test_series_search_and_both_myshows_routes_omit_content(self):
        self.store(self.series)
        request={'type':'contentLocatorSearch','contentLocatorId':[f'tivo:ctl.{self.series}']}
        self.assertTrue(self.catalog.handles(request))
        self.assertNotIn('contentId',self.catalog.reply(request)['contentLocator'][0])
        self.assertNotIn('contentId',self.catalog.bookmark_rows('tsn:test')[0])
        self.inventory.refresh();row=self.inventory.bookmark(self.series,'tsn:test')
        self.assertNotIn('contentId',row)
        self.assertEqual(row['collectionType'],'series')
        self.assertEqual(object_id(row,'myShowsItemSearch'),str((17<<32)|self.series))
        self.assertEqual(row['myShowsItemId'],f'tivo:cl.{self.series}')
        self.assertEqual(row['attribute'],['tvSeries']);self.assertFalse(row['isFolder'])
        self.assertEqual(row['collectionForCollectionId']['collectionType'],'series')

    def test_old_fake_series_content_is_normalized_in_memory_without_read_side_disk_write(self):
        self.catalog.bookmarks[str(self.series)]={'collectionId':f'tivo:cl.{self.series}',
            'contentId':f'tivo:ct.{self.series}','createDate':'2026-12-05 05:53:02'}
        original=deepcopy(self.catalog.bookmarks)
        import json
        self.catalog.bookmark_path.write_text(json.dumps(original))
        request={'type':'contentLocatorSearch','collectionId':f'tivo:cl.{self.series}'}
        self.assertNotIn('contentId',self.catalog.reply(request)['contentLocator'][0])
        self.assertNotIn('contentId',self.catalog.bookmark_rows('tsn:test')[0])
        self.inventory.refresh();self.assertNotIn('contentId',self.inventory.bookmark(self.series,'tsn:test'))
        self.assertNotIn('contentId',self.catalog.bookmarks[str(self.series)])
        self.assertEqual(json.loads(self.catalog.bookmark_path.read_text()),original)

    def test_movie_keeps_existing_content_and_collection_ids(self):
        row=self.store(self.movie)
        self.assertEqual(row['contentId'],f'tivo:ct.{self.movie}')
        self.assertEqual(self.catalog.bookmark_rows('tsn:test')[0]['contentId'],row['contentId'])
        self.inventory.refresh();projected=self.inventory.bookmark(self.movie,'tsn:test')
        self.assertEqual(projected['contentId'],row['contentId'])
        self.assertEqual(projected['myShowsItemId'],f'tivo:ctl.{self.movie}')
        self.assertEqual(object_id(projected,'myShowsItemSearch'),str((12<<32)|self.movie))
        self.assertFalse(projected['isFolder'])

    def test_existing_explicit_movie_content_is_not_replaced(self):
        variant=self.movie+9
        self.catalog.items[variant]={**self.catalog.items[self.movie],'Id':uuid.UUID(int=9).hex}
        row=self.store(self.movie,contentId=f'tivo:ct.{variant}')
        self.assertEqual(row['collectionId'],f'tivo:cl.{self.movie}')
        self.assertEqual(row['contentId'],f'tivo:ct.{variant}')

    def test_series_cannot_gain_fake_content_from_legacy_client(self):
        row=self.store(self.series,contentId=f'tivo:ct.{self.series}')
        self.assertNotIn('contentId',row)

    def test_remove_series_locator_preserves_saved_movie(self):
        self.store(self.series);self.store(self.movie)
        self.assertEqual(self.catalog.reply({'type':'contentLocatorRemove',
            'contentLocatorId':f'tivo:ctl.{self.series}'}),{'type':'success'})
        self.assertNotIn(str(self.series),self.catalog.bookmarks)
        self.assertIn(str(self.movie),self.catalog.bookmarks)

    def episodes(self,*,pending=False):
        self.catalog.items[self.series]['RecursiveItemCount']=2
        rows=[dict(Id=uuid.UUID(int=n).hex,Type='Episode',Name=title,SeriesId=uuid.UUID(int=1).hex,
                   SeriesName='Saved Series',ParentIndexNumber=season,IndexNumber=episode,_server='jellyfin',
                   MediaSources=[dict(VideoType='VideoFile',MediaStreams=[dict(Type='Video',Width=1920,Height=1080)])])
              for n,title,season,episode in ((10,'Actual first episode',1,1),(11,'Actual next season',2,1))]
        self.catalog.source.library_page=lambda *a,**kw:dict(Items=[] if pending else rows,TotalRecordCount=2,Pending=pending)
        return rows

    def test_series_projection_uses_real_count_cached_collection_and_no_fake_content(self):
        self.episodes();self.store(self.series)
        row=self.catalog.bookmark_rows('tsn:test')[0]
        self.assertEqual(row['count'],2);self.assertEqual(row['myShowsItemId'],f'tivo:cl.{self.series}')
        self.assertFalse(row['isFolder']);self.assertEqual(row['attribute'],['tvSeries'])
        self.assertEqual(row['collectionForCollectionId']['description'],'Series plot')
        self.assertNotIn('contentId',row);self.assertNotIn('contentId',self.catalog.bookmarks[str(self.series)])

    def test_native_episode_guide_lists_only_actual_available_episodes_and_resolves_ids(self):
        rows=self.episodes();self.store(self.series)
        info=self.catalog.reply(dict(type='episodeGuide1InfoGet',collectionId=f'tivo:cl.{self.series}'))
        self.assertEqual(info,dict(type='episodeGuide1Info',availableEpisodeCount=2,availableSeasonOrYear=[1,2],
                                   episodeGuideType='none',hasMissingSeasonOrYear=False))
        query=dict(type='episodeGuide1ContentSearch',collectionId=f'tivo:cl.{self.series}')
        sequence=self.catalog.reply({**query,'format':'idSequence'})
        self.assertEqual(len(sequence['objectIdAndType']),2)
        self.assertTrue(sequence['isBottom'])
        reply=self.catalog.reply(dict(type='episodeGuide1ContentSearch',objectIdAndType=sequence['objectIdAndType']))
        self.assertEqual([row['episodeTitle'] for row in reply['episodeGuide1Content']],[row['Name'] for row in rows])
        self.assertEqual([row['seasonOrYear'] for row in reply['episodeGuide1Content']],[1,2])
        for child in reply['episodeGuide1Content']:
            self.assertTrue(self.catalog.handles(dict(type='contentSearch',contentId=child['contentId'])))
            self.assertEqual(child['myShowsItem'],[])
            self.assertEqual(child['onDemandAvailability'],[dict(type='onDemandAvailability',
                brandingPartnerId=['tivo:pt.2147483000'],deviceType='stb')])
        self.assertNotIn(f'tivo:ct.{self.series}',[row['contentId'] for row in reply['episodeGuide1Content']])

    def test_episode_guide_availability_uses_actual_owner_not_preferred_live_provider(self):
        rows=self.episodes();rows[1]['_server']='jellyfin.2';self.store(self.series)
        self.catalog.source.sources=[('jellyfin',SimpleNamespace()),('jellyfin.2',SimpleNamespace()),('jellyfin.local',SimpleNamespace())]
        self.catalog.source.source_for=lambda *args:(_ for _ in ()).throw(AssertionError('No remote owner lookup'))
        self.catalog.source.preferred_live='jellyfin.local'
        result=self.catalog.reply(dict(type='episodeGuide1ContentSearch',collectionId=f'tivo:cl.{self.series}'))
        available=[row['onDemandAvailability'][0] for row in result['episodeGuide1Content']]
        self.assertEqual([value['brandingPartnerId'] for value in available],[['tivo:pt.2147483000'],['tivo:pt.2147483001']])
        self.assertTrue(all(value['deviceType']=='stb' for value in available))
        self.assertNotIn(self.catalog.partner_identity('jellyfin.local'),[value['brandingPartnerId'][0] for value in available])

    def test_unavailable_virtual_or_nonvideo_episode_never_claims_streaming_availability(self):
        item=self.episodes()[0]
        cases=[dict(_metadata_only=True),dict(IsVirtualItem=True),dict(IsMissing=True),dict(IsPlaceHolder=True),
               dict(CanPlay=False),dict(PlayAccess='Denied'),dict(PlayAccess='None'),dict(LocationType='Virtual'),
               dict(Type='Series'),dict(MediaSources=[]),
               dict(MediaSources=[dict(SupportsDirectPlay=False,SupportsTranscoding=False,MediaStreams=[dict(Type='Video')])]),
               dict(MediaSources=[dict(MediaStreams=[dict(Type='Audio')])]),
               dict(MediaSources=[dict(MediaStreams=[dict(Type='Video',IsAttachedPic=True)])])]
        for fields in cases:
            with self.subTest(fields=fields):
                self.assertEqual(self.catalog.episode_guide_availability({**item,**fields}),[])

    def test_episode_availability_uses_only_cached_configured_provider_ownership(self):
        item=self.episodes()[0];item.pop('_server')
        owner=SimpleNamespace(provider_section='jellyfin.2')
        self.catalog.source.sources=[('jellyfin',SimpleNamespace()),('jellyfin.2',owner)]
        self.catalog.source.owner={item['Id']:owner}
        self.catalog.source.source_for=lambda *args:(_ for _ in ()).throw(AssertionError('No owner network request'))
        self.assertEqual(self.catalog.episode_guide_availability(item)[0]['brandingPartnerId'],['tivo:pt.2147483001'])
        self.catalog.source.owner.clear()
        self.assertEqual(self.catalog.episode_guide_availability(item),[])
        self.catalog.source.owner[item['Id']]=owner;self.catalog.source.sources=[('jellyfin',SimpleNamespace())]
        self.assertEqual(self.catalog.episode_guide_availability(item),[])

    def test_pending_series_keeps_confirmed_cached_episode_availability(self):
        self.episodes();self.store(self.series)
        query=dict(type='episodeGuide1ContentSearch',collectionId=f'tivo:cl.{self.series}')
        sequence=self.catalog.reply({**query,'format':'idSequence'})['objectIdAndType']
        self.catalog.source.library_page=lambda *args,**kwargs:dict(Items=[],TotalRecordCount=2,Pending=True)
        rows=self.catalog.reply(dict(type='episodeGuide1ContentSearch',objectIdAndType=sequence))['episodeGuide1Content']
        self.assertEqual(len(rows),2)
        self.assertTrue(all(row['onDemandAvailability'] and row['myShowsItem']==[] for row in rows))

    def test_pending_episode_guide_preserves_positive_count_and_retryable_empty_page(self):
        self.episodes(pending=True);self.store(self.series)
        info=self.catalog.reply(dict(type='episodeGuide1InfoGet',collectionId=f'tivo:cl.{self.series}'))
        self.assertEqual(info['availableEpisodeCount'],2)
        page=self.catalog.reply(dict(type='episodeGuide1ContentSearch',collectionId=f'tivo:cl.{self.series}'))
        self.assertEqual(page['episodeGuide1Content'],[]);self.assertFalse(page['isBottom'])

    def test_explicit_episode_resolution_keeps_parent_scope_and_requested_subset(self):
        self.episodes();self.store(self.series)
        request=dict(type='episodeGuide1ContentSearch',collectionId=f'tivo:cl.{self.series}')
        ids=self.catalog.reply({**request,'format':'idSequence'})['objectIdAndType']
        resolved=self.catalog.reply({**request,'objectIdAndType':ids[1:]})['episodeGuide1Content']
        self.assertEqual([row['episodeTitle'] for row in resolved],['Actual next season'])
        self.assertFalse(self.catalog.handles({**request,'contentId':f'tivo:ct.{self.movie}'}))

    def test_episode_guide_respects_season_and_never_claims_unsaved_series_or_wrong_ids(self):
        self.episodes();self.store(self.series)
        request=dict(type='episodeGuide1ContentSearch',collectionId=f'tivo:cl.{self.series}',seasonOrYear=2)
        rows=self.catalog.reply(request)['episodeGuide1Content']
        self.assertEqual([row['episodeTitle'] for row in rows],['Actual next season'])
        self.assertFalse(self.catalog.handles(dict(type='episodeGuide1InfoGet',collectionId=f'tivo:cl.{self.movie}')))
        self.catalog.bookmarks.clear()
        self.assertFalse(self.catalog.handles(request))

    def test_original_mind_routes_saved_vod_episode_guide_before_native_dvr_branch(self):
        import ast
        self.episodes();self.store(self.series)
        tools=Path(__file__).resolve().parents[1]/'tools'
        tree=ast.parse((tools/'jellyfin_mind.py').read_text())
        klass=next(node for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='JellyfinMind')
        klass.body=[node for node in klass.body if isinstance(node,ast.FunctionDef) and node.name in
                    ('torrents','torrents_request','handles','reply')]
        namespace={'native_dvr':lambda:True,'torrents_scoped':torrents_scoped}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[klass],type_ignores=[])),str(tools/'jellyfin_mind.py'),'exec'),namespace)
        provider=namespace['JellyfinMind']()
        provider.native_downloads=lambda:SimpleNamespace(claims=lambda *args:False)
        provider.on_demand=self.catalog
        provider.episode_guide_reply=lambda *args:(_ for _ in ()).throw(AssertionError('VOD must not enter DVR inventory'))
        request=dict(type='episodeGuide1ContentSearch',collectionId=f'tivo:cl.{self.series}')
        self.assertTrue(provider.handles(request['type'],request))
        result=provider.reply(request)
        self.assertEqual([row['episodeTitle'] for row in result['episodeGuide1Content']],['Actual first episode','Actual next season'])

    def test_unknown_episode_guide_ids_are_not_resolved_on_the_socket_reader(self):
        self.store(self.series)
        self.catalog.ensure_item=lambda n:(_ for _ in ()).throw(AssertionError('No metadata work in handles'))
        self.catalog.restore[self.series+10]=uuid.UUID(int=20).hex
        self.assertFalse(self.catalog.handles(dict(type='episodeGuide1InfoGet',collectionId=f'tivo:cl.{self.series+10}')))
        self.assertFalse(self.catalog.handles(dict(type='episodeGuide1ContentSearch',objectIdAndType=[str((12<<32)|self.series)])))

    def test_existing_native_recording_episode_guide_keeps_its_original_route(self):
        import ast
        tools=Path(__file__).resolve().parents[1]/'tools'
        tree=ast.parse((tools/'jellyfin_mind.py').read_text())
        klass=next(node for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='JellyfinMind')
        klass.body=[node for node in klass.body if isinstance(node,ast.FunctionDef) and node.name in
                    ('torrents','torrents_request','handles','reply')]
        namespace={'native_dvr':lambda:True,'torrents_scoped':torrents_scoped}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[klass],type_ignores=[])),str(tools/'jellyfin_mind.py'),'exec'),namespace)
        provider=namespace['JellyfinMind']();provider.records={123:{}};provider.restore={}
        provider._numbers=lambda value:[int(str(entry).rsplit('.',1)[1]) for entry in (value if isinstance(value,list) else [value]) if entry]
        provider.native_downloads=lambda:SimpleNamespace(claims=lambda *args:False)
        provider.on_demand=self.catalog
        native=dict(type='episodeGuide1Info',availableEpisodeCount=3)
        calls=[]
        provider.episode_guide_reply=lambda request,body:calls.append((request,body)) or native
        request=dict(type='episodeGuide1InfoGet',collectionId='tivo:cl.123')
        self.assertTrue(provider.handles(request['type'],request))
        self.assertIs(provider.reply(request,body_id='tsn:fixture'),native)
        self.assertEqual(calls,[(request,'tsn:fixture')])


if __name__=='__main__':unittest.main()
