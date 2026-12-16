"""Original native identities and pages survive insertion of local copies."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import ast,asyncio,importlib,json,sys,tempfile,threading,time,unittest,uuid
TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
from native_download_inventory import NativeDownloads,MAX_PREFIX
from native_genres import GENRES,owned_category_ids
from jellyfin_torrents import scoped as torrents_scoped

# Execute these exact production routing methods without importing unrelated
# artwork/Pillow transports. The inventory itself is the production module.
tree=ast.parse((TOOLS/'jellyfin_mind.py').read_text())
klass=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='JellyfinMind')
klass.body=[n for n in klass.body if isinstance(n,ast.FunctionDef) and n.name in ('native_downloads','torrents_request','handles','reply')]
namespace={'native_dvr':lambda:True,'torrents_scoped':torrents_scoped}
exec(compile(ast.fix_missing_locations(ast.Module(body=[klass],type_ignores=[])),str(TOOLS/'jellyfin_mind.py'),'exec'),namespace)


def downloaded(i,title,**fields):
    return {'Id':uuid.UUID(int=i).hex,'Name':title,'Type':'Movie','_local_download':True,
            'DateCreated':'2026-12-04 12:00:00',**fields}


class Provider(namespace['JellyfinMind']):
    def __init__(self,native=(),downloads=()):
        self.native=list(native);self.downloaded=list(downloads);self.calls=[]
        self.records={};self.ids={};self.restore={};self.lock=threading.RLock()
        self.adapted=[]
        self.on_demand=SimpleNamespace(handles=lambda r:False,reply=lambda r:{'type':'unhandled'})
        self.native_reader=self.read_native
        self.helper=NativeDownloads(self,lambda:list(self.downloaded))
        self._native_download_inventory=self.helper

    def adapt_response(self,response):
        self.adapted.append(response);return response

    def remember(self,row):
        n=self.ids.setdefault(row['Id'],0x40000000+(int(uuid.UUID(row['Id']))&0x0fffffff))
        self.records[n]=deepcopy(row);return n

    def item(self,n,body):
        row=self.records[n];folder=row.get('Type')=='Series'
        return {'type':'myShowsItem','myShowsItemId':f'tivo:{"cl" if folder else "rc"}.{n}',
                'title':row.get('SeriesName',row['Name']),'isFolder':folder,
                'count':row.get('RecursiveItemCount',1),'startTime':row['DateCreated'],'bodyId':body}

    def recording(self,n,body):
        row=self.item(n,body);return {**row,'type':'recording','recordingId':f'tivo:rc.{n}'}

    def read_native(self,request):
        self.calls.append(deepcopy(request));kind=request['type']
        key='recording' if kind=='recordingSearch' else 'myShowsItem'
        explicit=request.get('objectIdAndType') or request.get('myShowsItemId') or request.get('recordingId') or request.get('collectionId')
        wanted=explicit if isinstance(explicit,list) else [explicit] if explicit else []
        if wanted:
            selected=[]
            for identity in wanted:
                selected.extend((wire,row) for wire,row in self.native if str(identity) in (wire,row.get('myShowsItemId'),row.get('recordingId')))
        else:
            offset=int(request.get('offset',0));count=min(50,int(request.get('count',100)))
            selected=self.native[offset:offset+count]
        if request.get('format')=='idSequence':
            # Original firmware's flags can remain false even at the short
            # last page; the native ID is deliberately unrelated to rc.N.
            return {'type':'idSequence','objectIdAndType':[wire for wire,_ in selected],
                    'isTop':False,'isBottom':False}
        return {'type':'recordingList' if kind=='recordingSearch' else 'myShowsItemList',
                key:[deepcopy(row) for _,row in selected]}


def native(i,title,folder=False):
    return (str((17<<32)|i) if folder else str(i),
            {'type':'myShowsItem','myShowsItemId':f'tivo:{"cl" if folder else "rc"}.{10000+i}',
             'title':title,'isFolder':folder,'count':3 if folder else 0,
             'startTime':f'2026-12-03 12:{i%60:02d}:00','recordingId':f'tivo:rc.{10000+i}'})


class HybridTests(unittest.TestCase):
    def setUp(self):
        self.p=Provider([native(1,'Alpha',True),native(2,'Charlie'),native(3,'Echo')],
                        [downloaded(1,'Bravo'),downloaded(2,'Delta')])

    def request(self,**changes):
        return {'type':'myShowsItemSearch','bodyId':'-','orderBy':['title'],'offset':0,'count':50,**changes}

    def test_production_routing_claims_local_inventory_and_keeps_native_filters(self):
        request=self.request(format='idSequence')
        self.assertTrue(self.p.handles(request['type'],request))
        self.assertEqual(len(self.p.reply(request)['objectIdAndType']),5)
        self.assertFalse(self.p.handles('recordingFilterSearch',{'type':'recordingFilterSearch'}))
        self.assertFalse(self.p.handles('myShowsItemSearch',self.request(parentMyShowsItemId='tivo:cl.10001')))
        self.assertEqual(len(self.p.adapted),1)

    def test_native_wire_ids_are_never_derived_from_trio_recording_ids(self):
        reply=self.p.reply(self.request(format='idSequence'))
        self.assertEqual(reply['objectIdAndType'],[str((17<<32)|1),str((18<<32)|0x40000001),
            '2',str((18<<32)|0x40000002),'3'])
        self.assertNotIn(str((18<<32)|10002),reply['objectIdAndType'])
        self.assertTrue(reply['isTop']);self.assertTrue(reply['isBottom'])

    def test_full_rows_and_native_folder_metadata_unchanged(self):
        before=deepcopy(self.p.native)
        rows=self.p.reply(self.request())['myShowsItem']
        self.assertEqual([r['title'] for r in rows],['Alpha','Bravo','Charlie','Delta','Echo'])
        self.assertEqual([r for r in rows if r['title'] in ('Alpha','Charlie','Echo')],[r for _,r in before])
        self.assertEqual(self.p.native,before)

    def test_pages_slice_after_merge_without_duplicates_or_skips(self):
        pages=[self.p.reply(self.request(offset=n,count=2,format='idSequence')) for n in (0,2,4,6)]
        self.assertEqual([v for p in pages for v in p['objectIdAndType']],
                         self.p.reply(self.request(format='idSequence'))['objectIdAndType'])
        self.assertFalse(pages[0]['isBottom']);self.assertTrue(pages[-1]['isBottom'])

    def test_late_local_title_does_not_jump_into_earlier_native_page(self):
        self.p.downloaded=[downloaded(1,'Zulu')]
        self.assertEqual([r['title'] for r in self.p.reply(self.request(count=2))['myShowsItem']],['Alpha','Charlie'])
        self.assertEqual([r['title'] for r in self.p.reply(self.request(offset=2,count=2))['myShowsItem']],['Echo','Zulu'])

    def test_native_prefix_queries_are_bounded_fifty_rows(self):
        p=Provider([native(i,f'A{i:04}') for i in range(1,124)],[downloaded(1,'A0000')])
        reply=p.reply(self.request(offset=100,count=20,format='idSequence'))
        self.assertEqual(reply['objectIdAndType'],[str(i) for i in range(100,120)])
        scans=[q for q in p.calls if q.get('format')=='idSequence']
        self.assertEqual([q['count'] for q in scans],[50,50,20])
        self.assertTrue(all(q['count']<=50 for q in scans))

    def test_mixed_object_resolution_preserves_exact_native_ids_and_request_order(self):
        self.p.helper.refresh();local=str((18<<32)|0x40000001)
        request=self.request(objectIdAndType=['2',local,str((17<<32)|1)])
        rows=self.p.reply(request)['myShowsItem']
        self.assertEqual([r['title'] for r in rows],['Charlie','Bravo','Alpha'])
        self.assertEqual(self.p.calls[-1]['objectIdAndType'],['2',str((17<<32)|1)])
        wire=self.p.reply({**request,'format':'idSequence'})['objectIdAndType']
        self.assertEqual(wire,['2',local,str((17<<32)|1)])

    def test_local_only_recording_details_never_scan_remote_inventory(self):
        self.p.helper.refresh();request={'type':'recordingSearch','recordingId':'tivo:rc.1073741825'}
        self.assertTrue(self.p.handles(request['type'],request))
        reply=self.p.reply(request)
        self.assertEqual(reply['recording'][0]['recordingId'],request['recordingId'])
        self.assertEqual(self.p.calls,[])

    def test_unknown_sort_filters_categories_or_large_pages_pass_through(self):
        for change in ({'orderBy':['duration']},{'filter':['not-native-id']},{'categoryId':['bad-category']},
                       {'filter':[{'filterType':'unknown'}]},{'offset':MAX_PREFIX,'count':1},
                       {'count':0},{'format':'unrecognized'}):
            with self.subTest(change=change):
                self.assertFalse(self.p.handles('myShowsItemSearch',self.request(**change)))

    def test_original_native_only_requests_pass_through(self):
        self.assertFalse(self.p.handles('myShowsItemSearch',self.request(objectIdAndType=['2'])))
        self.assertFalse(self.p.handles('recordingSearch',{'type':'recordingSearch','recordingId':'tivo:rc.10002'}))

    def test_wrong_object_type_cannot_claim_a_local_identity(self):
        self.p.helper.refresh()
        for value in (str((17<<32)|0x40000001),str(0x40000001),'invalid',
                      str(-3221225471),str(2**64+0x40000001)):
            self.assertFalse(self.p.handles('myShowsItemSearch',self.request(objectIdAndType=[value])))

    def test_only_verified_completed_local_items_appear(self):
        self.p.downloaded.append(downloaded(3,'Remote DVR',_local_download=False))
        self.p.downloaded.append(downloaded(4,'Series catalog',Type='Series'))
        rows=self.p.reply(self.request())['myShowsItem']
        self.assertNotIn('Remote DVR',[r['title'] for r in rows])
        self.assertNotIn('Series catalog',[r['title'] for r in rows])
        self.p.downloaded=[]
        self.assertEqual(self.p.reply(self.request())['myShowsItem'],[r for _,r in self.p.native])
        self.assertFalse(self.p.handles('recordingSearch',{'type':'recordingSearch','recordingId':'tivo:rc.1073741825'}))

    def test_native_errors_are_not_replaced_with_fake_empty_inventory(self):
        error={'type':'error','code':'internalError'};self.p.native_reader=lambda request:error
        self.assertIs(self.p.reply(self.request()),error)

    def test_deleted_state_does_not_gain_completed_downloads(self):
        rows=self.p.reply(self.request(state=['deleted']))['myShowsItem']
        self.assertEqual([r['title'] for r in rows],['Alpha','Charlie','Echo'])

    def test_local_series_folder_count_children_and_flatten(self):
        series=uuid.UUID(int=99).hex
        self.p.downloaded=[downloaded(i,f'Episode {i}',Type='Episode',SeriesName='Local Series',SeriesId=series)
                           for i in (1,2)]
        rows=self.p.reply(self.request())['myShowsItem'];folder=next(r for r in rows if r['title']=='Local Series')
        self.assertTrue(folder['isFolder']);self.assertEqual(folder['count'],2)
        sequence=self.p.reply(self.request(format='idSequence'))['objectIdAndType']
        self.assertIn(str((17<<32)|int(folder['myShowsItemId'].rsplit('.',1)[1])),sequence)
        children=self.p.reply(self.request(parentMyShowsItemId=folder['myShowsItemId']))['myShowsItem']
        self.assertEqual(len(children),2);self.assertFalse(any(r['isFolder'] for r in children))
        self.assertFalse(any(r['title']=='Local Series' and r['isFolder'] for r in self.p.reply(self.request(flatten=True))['myShowsItem']))
        detail={'type':'recordingSearch','collectionId':folder['myShowsItemId']}
        self.assertEqual(len(self.p.reply(detail)['recording']),2)

    def test_native_relative_order_is_preserved_even_when_special_rows_differ(self):
        self.p.native.reverse();before=[r['myShowsItemId'] for _,r in self.p.native]
        result=self.p.reply(self.request())['myShowsItem']
        self.assertEqual([r['myShowsItemId'] for r in result if r['myShowsItemId'] in before],before)

    def test_claims_never_reads_disk_or_publishes_recording_maps(self):
        self.p.helper.items=lambda:(_ for _ in ()).throw(AssertionError('No filesystem work in handles'))
        self.assertTrue(self.p.handles('myShowsItemSearch',self.request()))
        self.assertFalse(self.p.handles('recordingSearch',{'type':'recordingSearch','recordingId':'tivo:rc.1073741825'}))

    def test_event_loop_claims_while_worker_waits_for_original_reply(self):
        self.p.helper.refresh()
        async def run():
            waiting=threading.Event();release=threading.Event();original=self.p.read_native
            def reader(request):
                waiting.set()
                if not release.wait(2):raise AssertionError('Event loop could not deliver the original reply')
                return original(request)
            self.p.native_reader=reader
            work=asyncio.create_task(asyncio.to_thread(self.p.reply,self.request()))
            self.assertTrue(await asyncio.to_thread(waiting.wait,1))
            # A timer bounds failures in an old implementation that blocks
            # this event loop before it can release the upstream response.
            timer=threading.Timer(1,release.set);timer.start()
            try:
                at=time.monotonic()
                self.assertTrue(self.p.handles('myShowsItemSearch',self.request()))
                self.assertTrue(self.p.handles('recordingSearch',{'type':'recordingSearch','recordingId':'tivo:rc.1073741825'}))
                self.assertLess(time.monotonic()-at,.1)
                release.set();reply=await asyncio.wait_for(work,1)
                self.assertEqual(len(reply['myShowsItem']),5)
            finally:release.set();timer.cancel()
        asyncio.run(run())


class ExplicitBookmarkTests(unittest.TestCase):
    def setUp(self):
        self.p=Provider([native(1,'Alpha',True),native(2,'Charlie'),native(3,'Zulu')])
        self.series=0x20000001;self.movie=0x20000002;self.resolved=[]
        self.catalog=SimpleNamespace(bookmarks={},items={})
        def ensure(n):
            self.assertIn(str(n),self.catalog.bookmarks)
            self.resolved.append(n)
            if n not in self.catalog.items:raise OSError('Saved provider is offline')
        self.catalog.ensure_item=ensure
        self.p.on_demand=self.catalog
        self.add(self.series,'One Day at a Time','Series')

    def add(self,n,title,kind):
        self.catalog.bookmarks[str(n)]={'collectionId':f'tivo:cl.{n}','contentId':f'tivo:ct.{n}',
            'createDate':'2026-12-05 05:53:02'}
        self.catalog.items[n]={'Id':uuid.UUID(int=n).hex,'Name':title,'Type':kind,'Overview':'Saved description'}

    def request(self,**changes):
        return {'type':'myShowsItemSearch','orderBy':['title'],'offset':0,'count':50,**changes}

    def test_explicit_series_is_visible_with_no_local_downloads(self):
        rows=self.p.reply(self.request())['myShowsItem']
        self.assertEqual([r['title'] for r in rows],['Alpha','Charlie','One Day at a Time','Zulu'])
        saved=rows[2]
        self.assertEqual(saved['myShowsItemId'],f'tivo:cl.{self.series}')
        self.assertEqual(saved['collectionType'],'series')
        self.assertEqual(saved['description'],'Saved description')
        self.assertFalse(saved['isFolder']);self.assertEqual(saved['attribute'],['tvSeries'])
        self.assertEqual([r for r in rows if r['title']!='One Day at a Time'],[r for _,r in self.p.native])

    def test_saved_series_group_child_query_completes_without_fabricating_recordings(self):
        self.p.helper.refresh()
        request=self.request(parentMyShowsItemId=f'tivo:cl.{self.series}')
        self.assertTrue(self.p.handles('myShowsItemSearch',request))
        calls=len(self.p.calls)
        reply=self.p.reply(request)
        self.assertEqual(reply['myShowsItem'],[]);self.assertTrue(reply['isBottom'])
        self.assertEqual(len(self.p.calls),calls)
        self.assertFalse(self.p.handles('recordingSearch',{'type':'recordingSearch','collectionId':f'tivo:cl.{self.series}'}))

    def test_series_group_sequence_and_mixed_resolution_keep_native_ids(self):
        wire=str((17<<32)|self.series)
        result=self.p.reply(self.request(format='idSequence'))
        self.assertEqual(result['objectIdAndType'],[str((17<<32)|1),'2',wire,'3'])
        request=self.request(objectIdAndType=[wire,'2',str((17<<32)|1)])
        self.assertTrue(self.p.handles('myShowsItemSearch',request))
        rows=self.p.reply(request)['myShowsItem']
        self.assertEqual([r['title'] for r in rows],['One Day at a Time','Charlie','Alpha'])
        self.assertEqual(self.p.calls[-1]['objectIdAndType'],['2',str((17<<32)|1)])

    def test_explicit_locator_resolves_with_request_body_and_original_series_id(self):
        self.p.helper.refresh()
        request=self.request(myShowsItemId=f'tivo:cl.{self.series}')
        self.assertTrue(self.p.handles('myShowsItemSearch',request))
        rows=self.p.reply(request,body_id='tsn:test-body')['myShowsItem']
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['bodyId'],'tsn:test-body')
        self.assertEqual(rows[0]['collectionId'],f'tivo:cl.{self.series}')
        self.assertNotIn('contentId',rows[0])

    def test_only_saved_items_enter_inventory_and_older_movie_bookmark_is_preserved(self):
        self.add(self.movie,'Older bookmark','Movie')
        self.catalog.items[0x20000003]={'Name':'Unsaved library series','Type':'Series'}
        rows=self.p.reply(self.request())['myShowsItem']
        self.assertNotIn('Unsaved library series',[r['title'] for r in rows])
        self.assertEqual({r['collectionType'] for r in rows if r['myShowsItemId'].startswith('tivo:ctl.')},{'movie'})
        self.assertEqual(next(r for r in rows if r['title']=='One Day at a Time')['collectionType'],'series')
        self.assertEqual(set(self.resolved),{self.series,self.movie})

    def test_unavailable_saved_item_does_not_discard_recordings_or_other_bookmarks(self):
        self.add(self.movie,'Unavailable old bookmark','Movie')
        del self.catalog.items[self.movie]
        rows=self.p.reply(self.request())['myShowsItem']
        self.assertEqual([r['title'] for r in rows],['Alpha','Charlie','One Day at a Time','Zulu'])

    def test_removed_bookmark_disappears_without_replacing_native_inventory(self):
        self.p.reply(self.request())
        self.catalog.bookmarks.clear()
        self.assertEqual(self.p.reply(self.request())['myShowsItem'],[r for _,r in self.p.native])
        self.assertFalse(self.p.handles('myShowsItemSearch',self.request(myShowsItemId=f'tivo:cl.{self.series}')))

    def test_filtered_and_deleted_recording_queries_do_not_gain_bookmarks(self):
        self.p.helper.refresh()
        self.assertFalse(self.p.handles('recordingSearch',{'type':'recordingSearch','recordingId':f'tivo:rc.{self.series}'}))
        for changes in ({'filter':[{'filterType':'suggestions'}]},{'categoryId':['tivo:ca.1']}):
            reply=self.p.reply(self.request(**changes))
            self.assertEqual(reply['myShowsItem'],[row for _,row in self.p.native])
        self.assertFalse(self.p.handles('myShowsItemSearch',self.request(parentMyShowsItemId='tivo:cl.10001')))
        self.assertEqual(self.p.reply(self.request(state=['deleted']))['myShowsItem'],[r for _,r in self.p.native])

    def test_wrong_id_type_never_claims_a_bookmark(self):
        self.p.helper.refresh()
        for identity in (str((18<<32)|self.series),str((313<<32)|self.series),str((12<<32)|self.series),str(self.series)):
            self.assertFalse(self.p.handles('myShowsItemSearch',self.request(objectIdAndType=[identity])))
        for identity in (f'tivo:rc.{self.series}',f'tivo:ctl.{self.series}'):
            self.assertFalse(self.p.handles('myShowsItemSearch',self.request(myShowsItemId=identity)))

    def test_claims_uses_immutable_snapshot_without_bookmark_metadata_or_disk_reads(self):
        self.p.helper.refresh()
        self.catalog.ensure_item=lambda n:(_ for _ in ()).throw(AssertionError('No metadata work in claims'))
        self.p.helper.items=lambda:(_ for _ in ()).throw(AssertionError('No disk work in claims'))
        self.assertTrue(self.p.handles('myShowsItemSearch',self.request(objectIdAndType=[str((17<<32)|self.series)])))

    def test_native_downloads_and_bookmarks_paginate_together_without_gaps(self):
        self.p.downloaded=[downloaded(9,'Bravo')]
        self.add(self.movie,'Echo bookmark','Movie')
        all_ids=self.p.reply(self.request(format='idSequence'))['objectIdAndType']
        pages=[self.p.reply(self.request(offset=at,count=2,format='idSequence')) for at in (0,2,4)]
        self.assertEqual([identity for page in pages for identity in page['objectIdAndType']],all_ids)
        self.assertEqual(len(all_ids),6)
        self.assertTrue(pages[-1]['isBottom'])

    def test_actual_inline_native_movies_filter_uses_label_id_with_owned_receipt(self):
        self.add(self.movie,'Saved movie','Movie')
        native_filter=dict(type='recordingFilter',active=True,recordingFilterId='tivo:rfs.4',
                           filterType='category',source=dict(type='categoryFilterSource',categoryId=['tivo:ca.1006'],title='Movies'))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'category-ids.json'
            categories={str(label):1201+index for index,(label,_) in enumerate(GENRES)}
            path.write_text(json.dumps(dict(version=1,root=1200,categories=categories)))
            self.p.helper.category_ids=lambda:owned_category_ids(path)
            reply=self.p.reply(self.request(filter=[native_filter]))
            self.assertEqual([row['title'] for row in reply['myShowsItem']],['Alpha','Charlie','Saved movie','Zulu'])
            self.assertTrue(all(query['filter']==[native_filter] for query in self.p.calls))
            self.assertFalse(any(query['type']=='recordingFilterSearch' for query in self.p.calls))
            # MFS fsids are ownership evidence, never interchangeable with
            # the original label identities supplied by the native client.
            for identity in ('tivo:ca.1201','tivo:ca.7890'):
                other={**native_filter,'source':{**native_filter['source'],'categoryId':[identity]}}
                self.assertEqual(self.p.reply(self.request(filter=[other]))['myShowsItem'],[row for _,row in self.p.native])
            path.unlink()
            self.assertEqual(self.p.reply(self.request(filter=[native_filter]))['myShowsItem'],[row for _,row in self.p.native])

    def test_original_empty_id_sequence_omits_repeated_field_but_still_merges_saved_movie(self):
        self.add(self.movie,'Saved movie','Movie')
        self.p.helper.category_ids=lambda:{'tivo:ca.1006':1006}
        native_filter=dict(type='recordingFilter',active=True,recordingFilterId='tivo:rfs.4',
            filterType='category',source=dict(type='categoryFilterSource',categoryId=['tivo:ca.1006'],title='Movies'))
        original={'type':'idSequence','isTop':False,'isBottom':False}
        calls=[]
        def empty(request):calls.append(deepcopy(request));return deepcopy(original)
        self.p.native_reader=empty
        request=self.request(filter=native_filter,count=1000,format='idSequence',flatten=False,noLimit=True)
        reply=self.p.reply(request)
        self.assertEqual(reply['objectIdAndType'],[str((12<<32)|self.movie)])
        self.assertTrue(reply['isTop']);self.assertTrue(reply['isBottom'])
        self.assertEqual(len(calls),1);self.assertEqual(calls[0]['count'],50)
        self.assertEqual(original,{'type':'idSequence','isTop':False,'isBottom':False})
        # Prefix paging occurs after the original-empty/local merge.
        self.assertEqual(self.p.reply({**request,'offset':1,'count':1})['objectIdAndType'],[])
        self.assertEqual([row['title'] for row in self.p.reply({**request,'format':'record'})['myShowsItem']],['Saved movie'])
        for malformed in (None,'not-an-array',{'unexpected':1}):
            invalid={**original,'objectIdAndType':malformed}
            self.p.native_reader=lambda request,invalid=invalid:deepcopy(invalid)
            self.assertEqual(self.p.reply(request),invalid)

    def test_provider_hot_reload_refreshes_genre_mapping_before_inventory_import(self):
        # Execute the actual provider dependency reload order. A stale mapping
        # function retained by from-import must be replaced at that boundary.
        import native_genres
        import native_download_inventory
        original=native_genres.owned_category_ids
        try:
            native_genres.owned_category_ids=lambda *args:{'stale':1006}
            native_download_inventory.owned_category_ids=native_genres.owned_category_ids
            dependencies=ast.parse((TOOLS/'jellyfin_mind.py').read_text())
            calls=[node for node in dependencies.body if isinstance(node,ast.Expr) and
                   isinstance(node.value,ast.Call) and isinstance(node.value.func,ast.Attribute) and
                   node.value.func.attr=='reload' and len(node.value.args)==1 and
                   isinstance(node.value.args[0],ast.Name) and node.value.args[0].id in ('native_genres','native_download_inventory')]
            context={'importlib':importlib,'native_genres':native_genres,'native_download_inventory':native_download_inventory}
            exec(compile(ast.fix_missing_locations(ast.Module(body=calls,type_ignores=[])),'actual-provider-reloads','exec'),context)
            self.assertIs(native_download_inventory.owned_category_ids,native_genres.owned_category_ids)
            self.assertNotEqual(native_download_inventory.owned_category_ids(Path('/missing/receipt')),{'stale':1006})
        finally:
            native_genres.owned_category_ids=original
            native_download_inventory.owned_category_ids=original


class NativeFilterMerging(unittest.TestCase):
    def setUp(self):
        self.p=Provider([native(1,'Native folder',True)],
            [downloaded(1,'Movie'),downloaded(2,'Sports',Type='Video',Genres=['Sport']),
             downloaded(3,'Adult animation',Type='Video',Genres=['Animation']),
             downloaded(4,'Kids episode',Type='Episode',Genres=['Children'],UserData={'PlaybackPositionTicks':20},RunTimeTicks=100)])
        self.p.helper.category_ids=lambda:{'tivo:ca.1006':1006,'tivo:ca.1009':1009,'tivo:ca.22':22}
        self.filters=[{'type':'recordingFilter','recordingFilterId':'tivo:rfs.91','filterType':'category',
                       'source':{'type':'categoryFilterSource','categoryId':['tivo:ca.1006']}}]
        self.metadata_calls=[];original=self.p.read_native
        def read(request):
            if request['type']=='recordingFilterSearch':
                self.metadata_calls.append(deepcopy(request))
                return {'type':'recordingFilterList','recordingFilter':deepcopy(self.filters)}
            return original(request)
        self.p.native_reader=read

    def request(self,**extra):return dict(type='myShowsItemSearch',bodyId='test',schemaVersion=25,
                                         offset=0,count=50,orderBy=['title'],**extra)
    def titles(self,**extra):return [row['title'] for row in self.p.reply(self.request(**extra))['myShowsItem']]

    def test_native_filter_id_resolves_original_descriptor_and_keeps_original_native_query(self):
        self.assertEqual(self.titles(filter=['tivo:rfs.91']),['Movie','Native folder'])
        self.assertEqual(len(self.metadata_calls),1)
        self.assertTrue(all(query['filter']==['tivo:rfs.91'] for query in self.p.calls))
        self.titles(filter=['tivo:rfs.91']);self.assertEqual(len(self.metadata_calls),1)
        self.assertFalse(self.p.handles('recordingFilterSearch',{'type':'recordingFilterSearch'}))

    def test_native_descriptor_lookup_respects_original_record_format_maximum_fifty(self):
        original=self.p.native_reader
        def bounded(request):
            if request['type']=='recordingFilterSearch' and request.get('count',1)>50:
                return {'type':'error','code':'badArgument'}
            return original(request)
        self.p.native_reader=bounded
        self.assertEqual(self.titles(filter=['tivo:rfs.91']),['Movie','Native folder'])
        self.assertEqual(self.metadata_calls[0]['count'],50)

    def test_category_uses_native_label_ids_and_never_mfs_object_ids(self):
        self.assertEqual(self.titles(categoryId=['tivo:ca.1009']),['Native folder','Sports'])
        self.assertEqual(self.titles(categoryId=['tivo:ca.1202']),['Native folder'])
        self.assertEqual(self.titles(categoryId=['tivo:ca.22']),['Kids episode','Native folder'])

    def test_unknown_or_failed_native_filter_never_leaks_unfiltered_local_titles(self):
        self.assertEqual(self.titles(filter=['tivo:rfs.999']),['Native folder'])
        self.p.native_reader=lambda request:{'type':'error','code':'internalError'}
        self.assertEqual(self.p.reply(self.request(filter=['tivo:rfs.999'])),{'type':'error','code':'internalError'})

    def test_partial_view_requires_real_unfinished_position_and_excludes_finished_or_unplayed(self):
        self.assertEqual(self.titles(filterType='partiallyViewed'),['Kids episode','Native folder'])
        self.p.downloaded[-1]['UserData']['PlaybackPositionTicks']=100
        self.assertEqual(self.titles(filterType='partiallyViewed'),['Native folder'])
        self.p.downloaded[-1]['UserData']={'PlaybackPositionTicks':20,'Played':True}
        self.assertEqual(self.titles(filterType='partiallyViewed'),['Native folder'])

    def test_saved_series_and_actual_download_folder_are_tv_series_without_catalog_import(self):
        n=0x20000001
        self.p.on_demand=SimpleNamespace(bookmarks={str(n):{'collectionId':f'tivo:cl.{n}','createDate':'2026-12-05'}},
            items={n:{'Id':uuid.UUID(int=n).hex,'Name':'Saved series','Type':'Series'},
                   n+1:{'Name':'Unsaved series','Type':'Series'}},ensure_item=lambda n:None)
        self.assertEqual(self.titles(filterType='episodicShows'),['Kids episode','Native folder','Saved series'])

    def test_group_category_matches_child_facts_and_filters_paginate_after_merge(self):
        identity=uuid.UUID(int=55).hex
        self.p.downloaded=[downloaded(1,'One',Type='Episode',SeriesName='Series',SeriesId=identity,Genres=['Children']),
                           downloaded(2,'Two',Type='Episode',SeriesName='Series',SeriesId=identity)]
        request=self.request(categoryId=['tivo:ca.22'])
        reply=self.p.reply(request)['myShowsItem'];self.assertEqual([row['title'] for row in reply],['Native folder','Series'])
        pages=[self.p.reply({**request,'count':1,'offset':i,'format':'idSequence'}) for i in (0,1)]
        self.assertEqual(sum((page['objectIdAndType'] for page in pages),[]),self.p.reply({**request,'format':'idSequence'})['objectIdAndType'])

    def test_filter_metadata_cache_and_owned_ids_are_not_shared_between_provider_instances(self):
        self.titles(filter=['tivo:rfs.91'])
        other=Provider([],self.p.downloaded)
        other.helper.category_ids=lambda:{'tivo:ca.1009':1009}
        other_filters=[{**self.filters[0],'source':{'type':'categoryFilterSource','categoryId':['tivo:ca.1009']}}]
        other.native_reader=lambda request:({'type':'recordingFilterList','recordingFilter':other_filters}
            if request['type']=='recordingFilterSearch' else {'type':'idSequence','objectIdAndType':[],'isBottom':True})
        self.assertEqual([row['title'] for row in other.reply(self.request(filter=['tivo:rfs.91']))['myShowsItem']],['Sports'])

    def test_devices_providers_and_suggestions_are_not_fabricated_from_local_inventory(self):
        for kind in ('otherBodies','videoProviders','suggestions','goingAwaySoon'):
            with self.subTest(kind=kind):self.assertEqual(self.titles(filterType=kind),['Native folder'])


if __name__=='__main__':unittest.main()
