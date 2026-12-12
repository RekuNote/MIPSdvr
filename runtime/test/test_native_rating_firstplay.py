"""First playback receives late identity without a second UI selection."""
from pathlib import Path
import copy,json,sys,tempfile,threading,time,unittest
TOOLS=Path(__file__).resolve().parents[1]/'tools';sys.path.insert(0,str(TOOLS))
import native_rating_client as client
import native_rating_queue as queue
import native_rating_delivery as delivery

ITEM={'Type':'Movie','Id':'11111111111111111111111111111111','Name':'Owned film','_server':'synthetic'}
LEASE='firstplay-fixture'
class Codec:
    def encode(self,value):return json.dumps(value,sort_keys=True).encode()
def showing():return {'.type':'TvDbShowing','objectName':'','time':{'nanoseconds':123},
    'duration':{'nanoseconds':456},'program':{'.type':'TvDbProgram','objectName':'','title':'Source title','movieYear':2024}}
def native():return {'.type':'TvDbProgram','objectName':'202','title':'Must not replace source title',
    'series':{'.type':'TvDbSeries','objectName':'0/201','serverId':'201','vThumbData':[]}}


class FirstPlay(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.gate=threading.Event();self.messages=[]
        (self.root/'viewer-session.json').write_text(json.dumps({'running':True,'session_id':LEASE}))
        db=self.root/'linuxfs/runtime/db';db.mkdir(parents=True);(db/'UserDb.sqlite').write_bytes(b'synthetic-fence')
        self.target=self.root/'linuxfs/sessions'/LEASE/'etc/opente3-jellyfin-vod'/(ITEM['Id']+'.idl')
        self.target.parent.mkdir(parents=True);state=self.root/'state';state.mkdir()
        def process(*a):self.gate.wait(2);return native()
        self.queue=queue.RatingQueue(LEASE,process,lambda *a:None,queue.TicketStore(state/'tickets',check_owner=False),revision=lambda:'native:1')
        def transport(root,lease,message,timeout):self.messages.append(copy.deepcopy(message));return self.queue.handle(message)
        self.reader=client.RatingClient(self.root,transport=transport)
        client._clients[str(self.root.resolve())]=self.reader

    def tearDown(self):
        self.gate.set();self.queue.close()
        end=time.monotonic()+2
        while delivery._active and time.monotonic()<end:time.sleep(.01)
        client._clients.clear();self.temp.cleanup()

    def wait(self,condition):
        end=time.monotonic()+2
        while not condition():self.assertLess(time.monotonic(),end);time.sleep(.01)

    def publish(self,value=None,pending=True):
        delivery.publish_showing(self.root,LEASE,ITEM,self.target,value or showing(),Codec(),allow_pending=pending)

    def test_late_cold_completion_updates_only_existing_selected_asset(self):
        value=showing();started=time.monotonic()
        value['program']=client.enrich_program(value['program'],ITEM,self.root,LEASE,wait=.01)
        self.assertLess(time.monotonic()-started,.1)
        self.publish(value);self.assertEqual(json.loads(self.target.read_text()),value)
        self.gate.set();self.wait(lambda:self.target.with_suffix('.rating').exists())
        result=json.loads(self.target.read_text())
        self.assertEqual(result['program']['objectName'],'202')
        self.assertEqual(result['program']['series']['objectName'],'0/201')
        result['program']['objectName']='';result['program'].pop('series')
        self.assertEqual(result,value)
        self.assertEqual(sum(row['op']=='submit' for row in self.messages),1)
        self.assertEqual(len({row['id'] for row in self.messages}),1)
        proof=self.target.with_suffix('.rating').read_text().splitlines()
        self.assertTrue(proof[0].startswith('OPENTE3_NATIVE_RATING 1 '))
        self.assertEqual(proof[1].split()[0],'UserDb.sqlite')

    def test_new_publication_cancels_old_generation_without_bulk_work(self):
        self.publish();self.wait(lambda:len(self.messages)>0)
        changed=showing();changed['program']['title']='Later authorized publication'
        self.publish(changed,pending=False);self.gate.set()
        self.wait(lambda:not delivery._active)
        self.assertEqual(json.loads(self.target.read_text()),changed)
        self.assertFalse(self.target.with_suffix('.rating').exists())
        self.assertEqual(sum(row['op']=='submit' for row in self.messages),1)

    def test_changed_session_prevents_late_publication(self):
        self.publish();self.wait(lambda:len(self.messages)>0)
        (self.root/'viewer-session.json').write_text(json.dumps({'running':True,'session_id':'new-session'}))
        self.gate.set();self.wait(lambda:not delivery._active)
        self.assertEqual(json.loads(self.target.read_text()),showing())
        self.assertFalse(self.target.with_suffix('.rating').exists())


if __name__=='__main__':unittest.main(verbosity=2)
