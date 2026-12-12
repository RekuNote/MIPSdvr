"""Original SQL object-name/IDL contract; no native or runtime actions."""
from pathlib import Path
import copy,os,sys,unittest

TOOLS=Path(__file__).resolve().parents[1]/'tools';sys.path.insert(0,str(TOOLS))
import native_rating_metadata as metadata
import native_rating_queue as queue


def dto():
    series={'.type':'TvDbSeries','objectName':'0/101','serverId':'101','seriesTitle':'Owned film',
        'isEpisodic':False,'vSeriesGenre':[],'vThumbData':[{'.type':'TvDbThumbsInfo','type':3,'nThumb':-2}]}
    program={'.type':'TvDbProgram','objectName':'102','title':'Owned film','series':series,
        **{name:[] for name in ('vActor','vAdvisory','vChoreographer','vDirector','vExecProducer',
                              'vProgramGenre','vGuestStar','vHost','vProducer','vWriter')}}
    return {'.type':'TvPvrRecordingDataServiceResponse','program':program,'trailers':[],
        'isPpv':False,'isUpcomingShowing':False}


class NativeObjectNames(unittest.TestCase):
    def test_queue_accepts_native_program_and_sql_series_names_only(self):
        self.assertEqual(queue.program(dto()['program'])['objectName'],'102')
        for name in ('102/-1','102/0','0102','0','-102','2147483648'):
            with self.subTest(name=name):
                value=copy.deepcopy(dto()['program']);value['objectName']=name
                with self.assertRaises(ValueError):queue.program(value)
        for name in ('101','101/-1','101/0','0/0101','0/0','0/-101','0/2147483648','1/101'):
            with self.subTest(series_name=name):
                value=copy.deepcopy(dto()['program']);value['series']['objectName']=name
                with self.assertRaises(ValueError):queue.program(value)


class NativeWireNames(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',TOOLS.parent/'research/extracted/root'))
        registry=firmware/'tvlib/idl/all.tvbin'
        if not registry.is_file():raise unittest.SkipTest('original firmware fixture not supplied')
        from idl_wire import Codec
        cls.codec=Codec(registry)

    def output(self,value):
        return 'OPENTE3_NATIVE_RATING_PROGRAM series=101 program=102 wire='+self.codec.encode(value).hex()+'\n'

    def test_original_idl_delivers_exact_whole_ids_and_current_rating(self):
        value=metadata.response(self.output(dto()),self.codec)
        self.assertEqual(value['objectName'],'102')
        self.assertEqual(value['series']['objectName'],'0/101')
        self.assertEqual(value['series']['vThumbData'][0]['nThumb'],-2)
        value=dto();value['program']['objectName']='102/-1'
        with self.assertRaisesRegex(ValueError,'identities changed'):
            metadata.response(self.output(value),self.codec)
        for name in ('101','0/999'):
            value=dto();value['program']['series']['objectName']=name
            with self.assertRaisesRegex(ValueError,'identities changed'):
                metadata.response(self.output(value),self.codec)

    def test_set_thumbs_keeps_exact_native_series_name_on_original_wire(self):
        native=metadata.response(self.output(dto()),self.codec)
        for rating in (2,-2,0):
            request={'.type':'TvPvrSetThumbsInfo','type':2,'objectName':native['series']['objectName'],
                'newThumbs':{'.type':'TvDbThumbsInfo','type':3,'nThumb':rating}}
            decoded=self.codec.decode(self.codec.encode(request))
            self.assertEqual(decoded['objectName'],'0/101')
            self.assertEqual(decoded['newThumbs']['nThumb'],rating)

    def test_original_error_type_and_status_survive_decode(self):
        value={'.type':'TvPvrRecordingDataServiceError','status':1}
        with self.assertRaisesRegex(ValueError,r'type=TvPvrRecordingDataServiceError, status=1'):
            metadata.response(self.output(value),self.codec)


if __name__=='__main__':unittest.main(verbosity=2)
