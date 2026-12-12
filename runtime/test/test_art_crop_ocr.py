"""Default-off framing and bounded background OCR, without running Tesseract."""
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch,mock_open
import configparser,hashlib,io,os,subprocess,sys,tempfile,threading,time,unittest
from PIL import Image,ImageDraw
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import art_crop,art_crop_ocr as ocr,discovery_cards,foreground_priority
from jellyfin_artwork import Artwork

def picture(size=(800,200)):
    image=Image.new('RGB',size,'gold');draw=ImageDraw.Draw(image)
    draw.rectangle((0,0,size[0]//5,size[1]-1),fill='red')
    draw.rectangle((size[0]*4//5,0,size[0]-1,size[1]-1),fill='blue')
    out=io.BytesIO();image.save(out,'PNG');return out.getvalue()

def eventually(predicate):
    until=time.monotonic()+2
    while not predicate():
        if time.monotonic()>until:raise AssertionError('Background fixture did not finish')
        time.sleep(.005)

class OffByDefault(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.root=Path(folder.name)
        self.config=self.root/'settings.ini';self.config.write_text('[appearance]\ntheme=blue\n')
        environment=patch.dict(os.environ,OPENTE3_CONFIG=str(self.config),OPENTE3_TRANSLATION_DATA=str(self.root))
        environment.start();self.addCleanup(environment.stop)

    def test_missing_invalid_and_explicit_off_fail_closed(self):
        for value in ('','garbage','false'):
            config=configparser.ConfigParser();config['appearance']={ocr.SETTING:value}
            self.assertEqual(ocr.preference(config),(False,0))
        self.assertFalse(ocr.enabled());self.assertEqual(art_crop.profile_version('Fixture'),'whole43-v5')

    def test_off_preserves_entire_foreground_with_blur_without_ocr_worker_or_cache(self):
        with (patch.object(ocr,'Service',side_effect=AssertionError('No worker off')),
              patch.object(art_crop,'text_boxes',side_effect=AssertionError('No OCR request off'))):
            for focused in (False,True):
                image=Image.open(io.BytesIO(art_crop.crop_4x3(picture(),'Fixture',focus_title=focused)))
                self.assertEqual(image.size,(480,360));self.assertGreater(max(image.getpixel((240,20))),100)
                self.assertGreater(image.getpixel((20,180))[0],180);self.assertGreater(image.getpixel((460,180))[2],180)
            portrait=Image.open(io.BytesIO(discovery_cards.image(picture((200,800)),'Fixture')))
            self.assertLess(portrait.width,portrait.height)
            self.assertEqual(ocr.boxes(Image.new('RGB',(10,10)),'Fixture'),[])
        self.assertFalse((self.root/'jellyfin').exists())

    def test_setting_saves_immediately_preserving_existing_values_and_generations(self):
        self.config.write_text('[appearance]\ntheme=blue\nlayout=tivo_central\n[jellyfin]\naccess_token=fixture\n')
        ocr.set_enabled(True);on=art_crop.profile_version('Fixture');self.assertIn('text-optin-v1-g1',on)
        self.assertIsNone(ocr._service)
        ocr.set_enabled(False);self.assertEqual(art_crop.profile_version('Fixture'),'whole43-v5')
        ocr.set_enabled(True);self.assertIn('text-optin-v1-g3',art_crop.profile_version('Fixture'))
        from debian_config import read_settings
        config=read_settings();self.assertEqual(config['appearance']['theme'],'blue');self.assertEqual(config['appearance']['layout'],'tivo_central')
        self.assertEqual(config['jellyfin']['access_token'],'fixture')
        ocr.set_enabled(False)

    def art(self):
        art=Artwork.__new__(Artwork);art.port=11405;art.allowed=set();art.items={};art.remote={}
        art.cache=OrderedDict();art.lock=threading.Lock();art.image_locks={};art.queue_image=lambda key:None
        return art

    def test_old_hotloaded_normal_and_browse_urls_do_not_serve_cropped_cache(self):
        art=self.art();item=dict(Id='a'*32,Name='Fixture')
        for profile,fields in (('',{}),(':browse-title43-v2',{'_focusTitle':True}),(':discovery-native-v1',{'_discoveryCard':True})):
            old=hashlib.md5(('text43-v3'+profile+':verified-provider-v2:'+item['Id']).encode()).hexdigest()
            art.items[old]=dict(item,_providerArt=True,**fields);art.allowed.add(old);art.cache[old]=b'old-cropped'
            art._image=Mock(return_value=b'whole-original')
            self.assertNotEqual(art.current_key(old),old)
            self.assertEqual(art.image(old),b'whole-original');art._image.assert_called_once()

    def test_toggle_rebinds_retained_item_remote_and_future_urls(self):
        from concurrent.futures import Future
        art=self.art();item=dict(Id='a'*32,Name='Fixture');future=Future()
        ocr.set_enabled(True)
        keys=[art.register(item),art.register_url('https://fixture.invalid/image',True,'Fixture'),art.register_future('private-id',future,'Fixture')]
        keys=[url.rsplit('/',1)[1][:-4] for url in keys]
        ocr.set_enabled(False)
        for key in keys:
            current=art.current_key(key);self.assertNotEqual(current,key);self.assertIn(current,art.allowed)
        self.assertTrue(all(value is future for value,title in art.metadata_futures.values()))

class BackgroundOCR(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.root=Path(folder.name)
        for context in (patch.object(ocr,'enabled',return_value=True),patch.object(art_crop,'enabled',return_value=True),
                        patch.object(ocr,'resources_available',return_value=True),patch.object(ocr,'_demote')):
            context.start();self.addCleanup(context.stop)
        self.image=Image.new('RGB',(800,600),'gold')

    def service(self):
        service=ocr.Service(self.root)
        def close():
            service.close()
            if service.thread:service.thread.join(2)
        self.addCleanup(close);return service

    def test_image_call_returns_while_one_deduplicated_ocr_is_blocked(self):
        service=self.service();entered=threading.Event();release=threading.Event();calls=[]
        self.addCleanup(release.set)
        def recognize(image,title,**kwargs):
            calls.append((image.size,title));entered.set();release.wait(1);return [(16,12,320,240)]
        with patch.object(ocr,'_service',service),patch.object(art_crop,'_recognize_text_boxes',side_effect=recognize):
            start=time.monotonic();result=art_crop.crop_4x3(picture(),'Fixture',focus_title=True)
            self.assertLess(time.monotonic()-start,.5);self.assertTrue(result);self.assertTrue(entered.wait(1))
            for _ in range(8):self.assertEqual(art_crop.text_boxes(Image.open(io.BytesIO(picture())),' FIXTURE ',content=picture()),[])
            self.assertEqual(len(calls),1);release.set();eventually(lambda:bool(service.results))
            self.assertTrue(art_crop.text_boxes(Image.open(io.BytesIO(picture())),'Fixture',content=picture()))
            self.assertEqual(len(calls),1);self.assertEqual(service.revision('fixture'),1)

    def test_negative_cache_is_shared_and_no_failed_ocr_is_repeated(self):
        calls=Mock(return_value=[]);first=self.service()
        first.get(self.image,'Fixture',b'content',calls);eventually(lambda:bool(first.results))
        for _ in range(10):self.assertEqual(first.get(self.image,'Fixture',b'content',calls),[])
        second=self.service();second.get(self.image,'Fixture',b'content',calls);eventually(lambda:bool(second.results))
        self.assertEqual(calls.call_count,1);self.assertEqual(second.revision('fixture'),0)
        second.get(self.image,'Other title',b'content',calls);eventually(lambda:calls.call_count==2)
        second.get(self.image,'Other title',b'changed',calls);eventually(lambda:calls.call_count==3)

    def test_positive_content_cache_survives_service_reload_and_scales_boxes(self):
        call=Mock(return_value=[(64,48,320,240)]);first=self.service()
        first.get(self.image,'Fixture',b'content',call);eventually(lambda:bool(first.results))
        second=self.service();second.get(self.image,'Fixture',b'content',call);eventually(lambda:bool(second.results))
        self.assertEqual(call.call_count,1)
        self.assertEqual(second.get(self.image,'Fixture',b'content',call),[(80,60,400,300)])
        self.assertEqual(second.revision('fixture'),1)

    def test_host_lock_bounds_two_services_to_one_ocr_child(self):
        first=self.service();second=self.service();entered=threading.Event();release=threading.Event();active=[]
        self.addCleanup(release.set)
        def recognize(*args,**kwargs):
            active.append(1);self.assertEqual(len(active),1);entered.set();release.wait(1);active.pop();return []
        call=Mock(side_effect=recognize)
        first.get(self.image,'Fixture',b'content',call);self.assertTrue(entered.wait(1))
        second.get(self.image,'Fixture',b'content',call);time.sleep(.03);self.assertEqual(call.call_count,1)
        release.set();eventually(lambda:bool(first.results) and bool(second.results));self.assertEqual(call.call_count,1)

    def test_load_defers_and_queue_sample_memory_is_bounded(self):
        service=self.service();call=Mock(return_value=[])
        with patch.object(ocr,'resources_available',return_value=False):
            for n in range(20):service.get(self.image,'Fixture',str(n).encode(),call)
            time.sleep(.03);self.assertEqual(len(service.pending),8);call.assert_not_called()
            self.assertTrue(all(max(job[2].size)<=640 for job in service.pending.values()))
            with service.lock:
                for key,job in list(service.pending.items()):service.pending[key]=(*job[:4],time.monotonic()-21)
            service.wake.set();eventually(lambda:not service.pending);call.assert_not_called()

    def test_disable_cancels_active_and_drops_pending_without_positive_cache(self):
        service=self.service();entered=threading.Event()
        def recognize(*args,cancelled,**kwargs):
            entered.set();eventually(cancelled);return [(0,0,20,20)]
        service.get(self.image,'Fixture',b'one',recognize);self.assertTrue(entered.wait(1))
        service.get(self.image,'Fixture',b'two',recognize);service.close();service.thread.join(2)
        self.assertFalse(service.thread.is_alive());self.assertFalse(service.pending);self.assertFalse(service.results)

    def test_positive_revision_and_result_bookkeeping_are_bounded(self):
        service=self.service()
        for n in range(600):service.remember(str(n),'fixture',[(0,0,1,1)])
        self.assertEqual(len(service.seen),512);self.assertEqual(len(service.results),256)

    def test_ocr_child_is_demoted_before_input_and_killed_on_deadline(self):
        events=[]
        class Process:
            pid=123;returncode=None;killed=False
            def communicate(self,data=None,timeout=None):
                if self.killed:return b'',b''
                events.append('input');raise subprocess.TimeoutExpired('fixture',timeout)
            def poll(self):return 0 if self.killed else None
            def kill(self):self.killed=True;events.append('kill')
        process=Process()
        with (patch.object(ocr.subprocess,'Popen',return_value=process),patch.object(ocr,'_demote',side_effect=lambda pid:events.append('demote')),
              patch.object(ocr.time,'monotonic',side_effect=[0,0,3])):
            with self.assertRaises(subprocess.TimeoutExpired):ocr.limited_run(['fixture'],input=b'image',timeout=1,env={},check=True,stdout=-1,stderr=-3,cancelled=lambda:False,deadline=2)
        self.assertEqual(events,['demote','input','kill'])

    def test_cancellation_kills_child_before_any_image_input(self):
        process=Mock(pid=123);process.poll.return_value=None
        with patch.object(ocr.subprocess,'Popen',return_value=process):
            with self.assertRaises(ocr.Cancelled):ocr.limited_run(['fixture'],input=b'image',timeout=1,env={},check=True,stdout=-1,stderr=-3,cancelled=lambda:True,deadline=time.monotonic()+1)
        process.kill.assert_called_once();self.assertEqual(process.communicate.call_args.kwargs,{'timeout':.3})

    def test_priority_refresher_preserves_explicit_idle_worker(self):
        process=self.root/'101';(process/'task/102').mkdir(parents=True);(process/'cmdline').write_bytes(b'python3\0mind_bridge.py\0')
        constants=dict(SCHED_IDLE=5,SCHED_BATCH=3,SCHED_RR=2,SCHED_FIFO=1,SCHED_RESET_ON_FORK=0x40000000,PRIO_PROCESS=0)
        with (patch.multiple(foreground_priority.os,create=True,**constants),patch.object(foreground_priority.os,'sched_getscheduler',return_value=5,create=True),
              patch.object(foreground_priority.os,'getpriority',return_value=19,create=True),patch.object(foreground_priority.os,'sched_setscheduler',create=True) as change):
            self.assertEqual(foreground_priority.apply(self.root),0);change.assert_not_called()

if __name__=='__main__':unittest.main()
