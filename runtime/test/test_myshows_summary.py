"""Native preview wording uses verified available entries and stable folders."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import ast,os,shutil,subprocess,sys,tempfile,time,unittest,uuid
TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
from native_preview_counts import available_episodes,write_counts
from native_download_inventory import NativeDownloads
from native_recording_metadata import NativeRecordingMetadata
# Exercise the exact production availability predicate without loading image
# transports or touching a provider connection in this pure metadata fixture.
tree=ast.parse((TOOLS/'jellyfin_ondemand.py').read_text())
episode_list=next(node for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='EpisodeList')
catalog=next(node for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='OnDemand')
catalog.body=[node for node in catalog.body if isinstance(node,ast.FunctionDef) and node.name=='episode_guide_availability']
context={'TORRENT_PLAYBACK_PARTNER_ID':'tivo:pt.2','torrent_download':lambda item,section:False}
exec(compile(ast.fix_missing_locations(ast.Module(body=[episode_list,catalog],type_ignores=[])),str(TOOLS/'jellyfin_ondemand.py'),'exec'),context)
EpisodeList,OnDemand=context['EpisodeList'],context['OnDemand']

SERIES=uuid.UUID(int=100).hex
def episode(number,**fields):
    return dict(Id=uuid.UUID(int=number).hex,Type='Episode',SeriesId=SERIES,_server='jellyfin',
        MediaSources=[dict(MediaStreams=[dict(Type='Video',Width=1920,Height=1080)])],**fields)

class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.source=SimpleNamespace(provider_section='jellyfin',client=SimpleNamespace(url='http://fixture.invalid',user_id='fixture',authorization='fixture'))
        self.catalog=OnDemand.__new__(OnDemand);self.catalog.source=self.source
        self.catalog.partner_identity=lambda section:'tivo:pt.1'
        self.item=dict(Id=SERIES,Type='Series',Name='Fixture',_server='jellyfin',RecursiveItemCount=999,ProviderIds={'Tvdb':'100'})
        self.n=0x20000001;self.catalog.items={self.n:self.item};self.catalog.bookmarks={str(self.n):{}}
        self.rows=EpisodeList([episode(1),episode(2),episode(2),episode(3,CanPlay=False),
            episode(4,IsMissing=True),episode(5,IsVirtualItem=True),episode(6,PlayAccess='Denied'),
            episode(7,LocationType='Virtual'),episode(8,_metadata_only=True)])
        self.catalog.series_episodes=lambda item:self.rows

    def test_only_unique_playable_entries_count_not_recursive_total(self):
        self.assertEqual(available_episodes(self.catalog,self.item),(2,2))
        self.assertEqual(self.item['RecursiveItemCount'],999)

    def test_nonplayable_series_container_does_not_block_playable_children(self):
        self.assertEqual(available_episodes(self.catalog,dict(self.item,CanPlay=False)),(2,2))

    def test_pending_unavailable_or_wrong_account_entries_are_not_available(self):
        self.rows.pending=True;self.assertEqual(available_episodes(self.catalog,self.item),(-1,-1))
        self.rows.pending=False;self.rows.total=100;self.assertEqual(available_episodes(self.catalog,self.item),(-1,-1))
        self.catalog.series_episodes=lambda item:(_ for _ in ()).throw(OSError('offline'))
        self.assertEqual(available_episodes(self.catalog,self.item),(-1,-1))
        self.catalog.series_episodes=lambda item:EpisodeList([dict(episode(1),_server='other')])
        self.assertEqual(available_episodes(self.catalog,self.item),(-1,-1))

    def test_summary_never_probes_unknown_server_ownership(self):
        self.catalog.source=SimpleNamespace(sources=[('jellyfin',self.source)],owner={})
        self.catalog.series_episodes=lambda item:(_ for _ in ()).throw(AssertionError('no provider discovery'))
        self.assertEqual(available_episodes(self.catalog,self.item),(-1,-1))
        self.assertEqual(available_episodes(self.catalog,dict(self.item,CanPlay=False)),(-1,-1))

    def test_incomplete_cached_media_is_unknown_even_with_other_playable_rows(self):
        for missing in ({'MediaSources':[]},{'MediaSources':[{}]},{'MediaSources':[{'MediaStreams':[]}]},{'MediaSources':None}):
            self.rows[:]=[episode(1),dict(episode(2),**missing)]
            self.assertEqual(available_episodes(self.catalog,self.item),(-1,-1))
        self.rows[:]=[episode(1,CanPlay=False),episode(2,IsMissing=True)]
        self.assertEqual(available_episodes(self.catalog,self.item),(0,0))

    def test_native_mixed_requires_same_account_and_nonconflicting_provider_ids(self):
        provider=SimpleNamespace(on_demand=self.catalog)
        helper=NativeDownloads(provider,lambda:[]);helper.bookmarks={self.n:{}}
        helper.bookmark_counts={self.n:(9,7)}
        item=dict(type='myShowsItem',myShowsItemId='tivo:cl.123',collectionType='series',isFolder=True,count=3)
        original=deepcopy(item);metadata=dict(ProviderIds={'Tvdb':'100'})
        self.assertEqual(helper.native_preview_counts(item,metadata,self.source,2),(3,9,9))
        self.assertIsNone(helper.native_preview_counts(item,dict(ProviderIds={'Tvdb':'different'}),self.source,2))
        other=SimpleNamespace(client=SimpleNamespace(url='http://other.invalid',user_id='fixture',authorization='fixture'))
        self.assertIsNone(helper.native_preview_counts(item,metadata,other,2))
        self.catalog.bookmarks.clear();self.assertIsNone(helper.native_preview_counts(item,metadata,self.source,2))
        self.assertEqual(item,original)

    def test_existing_local_group_gets_split_sidecar_without_row_changes(self):
        provider=SimpleNamespace(on_demand=self.catalog,records={11:episode(1),12:episode(2),99:dict(self.item)})
        helper=NativeDownloads(provider,lambda:[]);helper.snapshot=(frozenset((11,12)),{99:(11,12)},frozenset((11,12,99)))
        helper.bookmark_counts={self.n:(9,7)};before=deepcopy(provider.records)
        with patch('native_preview_counts.write_counts') as write:helper._publish_preview_counts()
        self.assertEqual(write.call_args_list[0].args,(self.n,(0,9,7)))
        self.assertEqual(write.call_args_list[1].args,(99,(2,9,9)))
        self.assertEqual(provider.records,before)

    def test_saved_projection_keeps_native_count_and_separate_playable_facts(self):
        self.catalog.ensure_item=lambda number:None
        row=dict(type='myShowsItem',myShowsItemId=f'tivo:cl.{self.n}',collectionId=f'tivo:cl.{self.n}',
            title='Fixture',collectionType='series',isFolder=True,count=999)
        self.catalog.bookmark_item=lambda number,body:deepcopy(row)
        helper=NativeDownloads(SimpleNamespace(on_demand=self.catalog),lambda:[])
        with patch('native_download_inventory.write_bookmark_previews'):
            saved=helper._saved_bookmarks()
        self.assertEqual(saved[self.n],row)
        self.assertEqual(helper.bookmark_counts[self.n],(2,2))

    def test_published_counts_are_bounded_expiring_and_do_not_touch_other_sidecars(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'123.txt').write_text('3 2\nDrama\n')
            write_counts(123,(3,9,4),root)
            fields=(root/'123.counts').read_text().split()
            self.assertEqual(fields[:3],['3','9','4']);self.assertTrue(time.time()<int(fields[3])<=time.time()+121)
            write_counts(123,(3,2001,4),root);self.assertEqual((root/'123.counts').read_text().split(),fields)
            write_counts(123,None,root);self.assertFalse((root/'123.counts').exists())
            self.assertEqual((root/'123.txt').read_text(),'3 2\nDrama\n')

    def test_unknown_preserves_recent_verified_positive_without_extending_expiry(self):
        with tempfile.TemporaryDirectory() as folder,patch('native_preview_counts.time.time',return_value=1000):
            root=Path(folder);write_counts(123,(0,685,-1),root);verified=(root/'123.counts').read_text()
            with patch('native_preview_counts.time.time',return_value=1050):write_counts(123,(0,-1,-1),root)
            self.assertEqual((root/'123.counts').read_text(),verified)
            with patch('native_preview_counts.time.time',return_value=1121):write_counts(123,(0,-1,-1),root)
            self.assertEqual((root/'123.counts').read_text().split()[:3],['0','-1','-1'])

    def test_native_metadata_publishes_split_without_changing_original_folder_count(self):
        from concurrent.futures import Future
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);ready=Future();ready.set_result(dict(Name='Fixture',ProviderIds={'Tvdb':'100'}))
            adapter=NativeRecordingMetadata(self.source,None,root,preview_counts=lambda item,metadata,owner,hd:(3,9,-1))
            self.addCleanup(adapter.pool.shutdown)
            adapter.lookup=lambda item:('fixture',ready)
            row=dict(type='myShowsItem',myShowsItemId='tivo:cl.123',collectionId='tivo:cl.123',
                title='Fixture',collectionType='series',isFolder=True,count=3)
            before=deepcopy(row);result=adapter.adapt_item(row)
            self.assertEqual(result['count'],3);self.assertEqual(result['myShowsItemId'],row['myShowsItemId'])
            self.assertEqual(row,before)
            self.assertEqual((root/'jellyfin/native-myshows-previews/123.counts').read_text().split()[:3],['3','9','-1'])

    def test_production_native_formatter_and_expiry_parser(self):
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').exists():compiler='C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler)
        env=dict(os.environ,PATH=str(Path(compiler).parent)+os.pathsep+os.environ.get('PATH',''))
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/('summary.exe' if os.name=='nt' else 'summary')
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror',str(Path(__file__).with_suffix('.c')),'-o',str(target)],check=True,env=env,capture_output=True,text=True)
            result=subprocess.run([str(target)],check=True,env=env,capture_output=True,text=True)
            self.assertIn('VOD/mixed/DVR summary',result.stdout)

    def test_original_native_body_setters_reuse_cached_text_for_empty_strings(self):
        import struct
        from mips_elf import MipsElf
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',str(TOOLS.parent/'research/extracted/root')))
        elf=MipsElf((firmware/'tvbin/haxeapps/tivo_tcdui/tcdui').read_bytes())
        for address,instruction in {
            0x4a0aa54:0x2c8cec4, # Original group-population dispatch slot.
            0x2e457fc:0x8cd20004, # Body1 String length.
            0x2e45808:0x1240000b, # Empty String selects cached text.
            0x2e45838:0x8e270128,0x2e45840:0x8e23012c,
            0x2e45854:0x8e2500b4, # Original body1 component at view+180.
            0x2e45720:0x8cd20004,0x2e4572c:0x1240000b,
            0x2e4575c:0x8e270130,0x2e45764:0x8e230134,
            0x2e45778:0x8e2500b8, # Original body2 component at view+184.
        }.items():self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],instruction,hex(address))

if __name__=='__main__':unittest.main()
