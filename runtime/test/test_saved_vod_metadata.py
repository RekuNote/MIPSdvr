"""A completed VOD copy publishes recording and native Info showing together."""
import ast,json,os,sys,tempfile,time,unittest,uuid
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
TOOLS=Path(__file__).resolve().parents[1]/'tools';sys.path.insert(0,str(TOOLS))
def methods(path,klass,names,globals):
    tree=ast.parse(path.read_text());node=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==klass)
    node.body=[n for n in node.body if isinstance(n,ast.FunctionDef) and n.name in names]
    exec(compile(ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[])),str(path),'exec'),globals)
    return globals[klass]
class Codec:
    def encode(self,value):return json.dumps(value).encode()

class SavedVodMetadata(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.session='20261204-160000-fixture'
        self.etc=self.root/'linuxfs/sessions'/self.session/'etc';self.etc.mkdir(parents=True)
        (self.root/'viewer-session.json').write_text(json.dumps({'session_id':self.session}))
        env={'uuid':uuid,'os':os,'json':json,'time':time,'datetime':datetime,
             'title_year':lambda source,series_title=False:(source['Name'],source.get('ProductionYear'))}
        mind=methods(TOOLS/'jellyfin_mind.py','JellyfinMind',('publish_recording_map','native_recording','_recording_state'),env)
        mind._codec=Codec();self.mind=mind();self.number=0x40000001
        demand=methods(TOOLS/'jellyfin_ondemand.py','OnDemand',('publish_asset','playback_position'),
            {'uuid':uuid,'os':os,'json':json,'time':time,'resume_position':lambda item:None})
        self.mind.on_demand=demand();self.mind.on_demand._vod_codec=Codec()
        self.item={'Id':uuid.UUID(int=11).hex,'Name':'Saved film','Type':'Movie','_local_download':True,
            'RunTimeTicks':14480000000,'Overview':'The supplied complete synopsis.','ProductionYear':2014,
            'PremiereDate':'2014-11-07T00:00:00Z','DateCreated':'2026-12-04T15:08:18Z'}
        self.mind.records={self.number:self.item}
        self.patch=patch.dict(sys.modules,{'setup_linux_translation':SimpleNamespace(data_root=lambda:self.root)})
        self.patch.start();self.addCleanup(self.patch.stop)
        # This fixture checks the completed metadata DTO, using a JSON codec.
        # Native rating queue/IDL delivery has its own real-firmware tests.
        def delivered(root,session,item,target,showing,codec,**options):
            target.write_bytes(codec.encode(showing));return True
        delivery=patch('native_rating_delivery.publish_showing',side_effect=delivered)
        delivery.start();self.addCleanup(delivery.stop)
    def publish(self):
        self.mind.publish_recording_map()
        return json.loads((self.etc/'opente3-jellyfin-recordings'/f'{self.number}.idl').read_text())
    def test_recording_and_info_share_saved_identity_duration_and_synopsis(self):
        record=self.publish()
        showing=json.loads((self.etc/'opente3-jellyfin-vod'/(self.item['Id']+'.idl')).read_text())
        self.assertEqual(record['showing']['program']['title'],'Saved film')
        self.assertEqual(showing['program']['description'],self.item['Overview'])
        self.assertEqual(record['recordedDuration'],showing['duration'])
        self.assertEqual(showing['duration']['nanoseconds'],1448000000000)
        self.assertIn(self.item['Id'],(self.etc/'opente3-jellyfin-vod-map.tsv').read_text())
    def test_saved_recording_date_uses_completion_and_retains_original_movie_year(self):
        record=self.publish();start=record['startTime']['nanoseconds']//10**9
        self.assertEqual(datetime.fromtimestamp(start,timezone.utc).year,2026)
        self.assertEqual(record['showing']['program']['movieYear'],2014)
    def test_other_native_recording_sources_do_not_gain_an_unrequested_ip_metadata_file(self):
        self.item.pop('_local_download');self.publish()
        self.assertFalse((self.etc/'opente3-jellyfin-vod').exists())
    def test_saved_copy_native_recording_carries_same_permitted_resume_as_vod(self):
        self.mind.on_demand.playback_position=lambda item,native=False:871234
        record=self.publish()
        self.assertEqual(record['vBookmark'],[{'.type':'TvDbBookmark','objectName':'',
            'time':{'.type':'TvBusDuration','nanoseconds':871234000000}}])
        showing=(self.etc/'opente3-jellyfin-vod-map.tsv').read_text().split()
        self.assertEqual(showing[-1],'871234')
    def test_absent_zero_invalid_or_out_of_duration_position_has_no_native_bookmark(self):
        duration=self.item['RunTimeTicks']//10000
        for position in (None,0,-1,True,duration,duration+1,2**31):
            with self.subTest(position=position):
                self.mind.on_demand.playback_position=lambda item,native=False:position
                self.assertEqual(self.publish()['vBookmark'],[])
    def test_saved_native_bookmark_round_trips_original_idl_schema(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',TOOLS.parent/'research/extracted/root'))
        registry=firmware/'tvlib/idl/all.tvbin'
        if not registry.is_file():self.skipTest('original firmware fixture not supplied')
        from idl_wire import Codec as WireCodec
        codec=WireCodec(registry);type(self.mind)._codec=codec
        self.mind.on_demand.playback_position=lambda item,native=False:871234
        value=codec.decode(self.mind.native_recording(self.number,self.item,1448))
        self.assertEqual(value['vBookmark'][0]['time']['nanoseconds'],871234000000)
        self.assertEqual(value['vBookmark'][0]['.type'],'TvDbBookmark')
        self.assertEqual(value['objectName'],f'{self.number}/-1')
if __name__=='__main__':unittest.main(verbosity=2)
