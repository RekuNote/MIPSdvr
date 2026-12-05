"""Original native identities and pages survive insertion of local copies."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import ast,asyncio,sys,threading,time,unittest,uuid
TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
from native_download_inventory import NativeDownloads,MAX_PREFIX

# Execute these exact production routing methods without importing unrelated
# artwork/Pillow transports. The inventory itself is the production module.
tree=ast.parse((TOOLS/'jellyfin_mind.py').read_text())
klass=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='JellyfinMind')
klass.body=[n for n in klass.body if isinstance(n,ast.FunctionDef) and n.name in ('native_downloads','handles','reply')]
namespace={'native_dvr':lambda:True}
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
        for change in ({'orderBy':['duration']},{'filter':['tivo:rfs.7']},{'categoryId':['tivo:ca.1']},
                       {'filter':[{'filterType':'suggestions'}]},{'offset':MAX_PREFIX,'count':1},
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


if __name__=='__main__':unittest.main()
