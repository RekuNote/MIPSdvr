"""Cold receipt delivery and native preference invalidation; no native actions."""
from pathlib import Path
import ast,copy,errno,json,os,struct,sys,tempfile,threading,time,unittest
from unittest.mock import patch

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
import native_rating_client as client
import native_rating_queue as queue
import native_rating_revision as revision

ITEM={'Type':'Movie','Id':'11111111111111111111111111111111','Name':'Synthetic film'}
LEASE='synthetic-delivery-test'


def dto(value):
    return {'.type':'TvDbProgram','objectName':'202','series':{'.type':'TvDbSeries',
        'objectName':'0/201','serverId':'201','vThumbData':[{'.type':'TvDbThumbsInfo','type':3,'nThumb':value}]}}


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.root=Path(self.temporary.name)
        (self.root/'viewer-session.json').write_text(json.dumps({'running':True,'session_id':LEASE}))
        self.queues=[];self.gates=[]

    def tearDown(self):
        for gate in self.gates:gate.set()
        for work in self.queues:work.close()
        self.temporary.cleanup()

    def setup_queue(self,processor,token,*,old_completed=False):
        parent=self.root/('store'+str(len(self.queues)));parent.mkdir()
        work=queue.RatingQueue(LEASE,processor,lambda lease:None,queue.TicketStore(parent/'tickets',check_owner=False),
            revision=token,clock=(lambda:time.time()-60) if old_completed else time.time)
        self.queues.append(work);messages=[]
        def transport(root,lease,message,timeout):messages.append(copy.deepcopy(message));return work.handle(message)
        return work,client.RatingClient(self.root,transport=transport),messages

    def finish(self,work):
        deadline=time.monotonic()+2
        while work.jobs.unfinished_tasks:
            self.assertLess(time.monotonic(),deadline);time.sleep(.002)

    def test_late_cold_completion_delivers_without_second_native_operation(self):
        gate=threading.Event();self.gates.append(gate);calls=[]
        def process(*args):calls.append(args);gate.wait(2);return dto(2)
        work,reader,messages=self.setup_queue(process,lambda:'preferences:1',old_completed=True)
        self.assertIsNone(reader.program(ITEM,'synthetic',LEASE,wait=0))
        gate.set();self.finish(work)
        value=reader.program(ITEM,'synthetic',LEASE,wait=0)
        self.assertEqual(value['series']['vThumbData'][0]['nThumb'],2)
        self.assertEqual(len(calls),1)
        self.assertEqual([m['op'] for m in messages],['submit','status'])
        self.assertEqual(messages[0]['id'],messages[1]['id'])

    def test_changed_native_preferences_never_return_cached_thumbs(self):
        state={'revision':1,'thumb':2};calls=[]
        def process(*args):calls.append(args);return dto(state['thumb'])
        work,reader,messages=self.setup_queue(process,lambda:'preferences:'+str(state['revision']))
        self.assertEqual(reader.program(ITEM,'synthetic',LEASE,wait=.2)['series']['vThumbData'][0]['nThumb'],2)
        state.update(revision=2,thumb=-2)
        # Bulk publication may validate an old receipt, but cannot submit work.
        self.assertIsNone(reader.program(ITEM,'synthetic',LEASE,wait=None))
        self.assertEqual(len(calls),1)
        fresh=reader.program(ITEM,'synthetic',LEASE,wait=.2)
        self.assertEqual(fresh['series']['vThumbData'][0]['nThumb'],-2)
        self.assertEqual(len(calls),2)

    def test_write_during_native_query_invalidates_its_result(self):
        state=[1]
        def process(*args):state[0]+=1;return dto(2)
        work,reader,messages=self.setup_queue(process,lambda:'preferences:'+str(state[0]))
        self.assertIsNone(reader.program(ITEM,'synthetic',LEASE,wait=0));self.finish(work)
        answer=work.handle({'op':'status','session':LEASE,'id':messages[0]['id']})
        self.assertEqual(answer['state'],'stale');self.assertNotIn('program',answer)
        self.assertIsNone(reader.program(ITEM,'synthetic',LEASE,wait=0))

    def test_fuller_metadata_resolves_prior_ticket_before_new_submission(self):
        calls=[]
        work,reader,messages=self.setup_queue(lambda item,*a:calls.append(item) or dto(1),lambda:'preferences:1')
        self.assertIsNone(reader.program(ITEM,'synthetic',LEASE,wait=0));self.finish(work)
        fuller=dict(ITEM,Overview='Authorized detail metadata')
        value=reader.program(fuller,'synthetic',LEASE,wait=.2)
        self.assertIsNotNone(value);self.assertEqual(len(calls),2)
        self.assertEqual([m['op'] for m in messages[:3]],['submit','status','submit'])
        self.assertEqual(messages[0]['id'],messages[1]['id'])
        self.assertNotEqual(messages[1]['id'],messages[2]['id'])

    def test_revision_parser_filters_non_preference_writes_and_fails_closed(self):
        watch=revision.PreferenceRevision.__new__(revision.PreferenceRevision)
        watch.valid=True;watch.counter=0;watch.epoch='synthetic';watch.lock=threading.Lock();watch.fd=999999
        def event(name,mask=revision._MODIFY):
            raw=name.encode()+b'\0';raw+=b'\0'*((-len(raw))%4)
            return struct.pack('iIII',1,mask,0,len(raw))+raw
        changes=event('PgDb_1.sqlite-wal')+event('UserDb_1.sqlite-shm')+event('UserDb_1.sqlite-wal')
        with patch.object(revision.os,'read',side_effect=[changes,BlockingIOError(errno.EAGAIN,'empty')]):
            self.assertEqual(watch.token(),'synthetic:1')
        watch.events(event('',revision._OVERFLOW));self.assertIsNone(watch.token())

    def test_details_prefetch_does_not_wait_behind_another_client_request(self):
        reader=client.RatingClient(self.root,transport=lambda *a:self.fail('No transport while lock is busy'))
        entered=threading.Event();release=threading.Event();self.gates.append(release)
        def hold():
            with reader.lock:entered.set();release.wait(2)
        thread=threading.Thread(target=hold);thread.start();self.assertTrue(entered.wait(1))
        try:
            started=time.monotonic()
            self.assertIsNone(reader.program(ITEM,'synthetic',LEASE,wait=0))
            self.assertLess(time.monotonic()-started,.1)
        finally:release.set();thread.join(timeout=1)

    def test_only_resolved_single_leaf_details_prefetch(self):
        source=ast.parse((TOOLS/'jellyfin_ondemand.py').read_text())
        method=next(n for c in source.body if isinstance(c,ast.ClassDef) and c.name=='OnDemand'
                    for n in c.body if isinstance(n,ast.FunctionDef) and n.name=='content_reply')
        namespace={};exec(compile(ast.fix_missing_locations(ast.Module(body=[method],type_ignores=[])),'details','exec'),namespace)
        class Details:
            items={1:dict(ITEM,Type='Movie'),2:dict(ITEM,Type='Episode')}
            resolved=[]
            def content(self,number):self.resolved.append(number);return {'contentId':number}
        details=Details();prefetch=[]
        with patch.object(client,'prefetch_program',side_effect=lambda item:prefetch.append((item,list(details.resolved)))):
            namespace['content_reply'](details,{'contentId':['tivo:ct.1']},0,50)
            self.assertEqual(len(prefetch),1);self.assertEqual(prefetch[0][1],[1])
            prefetch.clear()
            namespace['content_reply'](details,{'contentId':['tivo:ct.1','tivo:ct.2']},0,50)
            namespace['content_reply'](details,{'contentId':['tivo:ct.1'],'format':'idSequence'},0,50)
            self.assertFalse(prefetch)


if __name__=='__main__':unittest.main()
