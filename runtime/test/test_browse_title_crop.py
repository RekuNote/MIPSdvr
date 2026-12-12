"""Provider title preference, bounded source framing, and authorized URL continuity."""
import hashlib,io,json,sys,tempfile,types,unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen
from PIL import Image,ImageDraw
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import art_crop
from jellyfin_source import ApiSource
from jellyfin_artwork import Artwork

def tsv(words):
    header='level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'
    return (header+''.join(f'5\t1\t1\t1\t1\t{i}\t{x}\t{y}\t{w}\t{h}\t{confidence}\t{text}\n'
                          for i,(text,x,y,w,h,confidence) in enumerate(words,1))).encode()

class TitleCrop(unittest.TestCase):
    def setUp(self):
        choice=patch.object(art_crop,'enabled',return_value=True);choice.start();self.addCleanup(choice.stop)

    def test_block_ocr_recovers_complete_two_line_logo(self):
        calls=[]
        def recognize(command,**kwargs):
            psm=command[command.index('--psm')+1];calls.append(psm)
            words=[('Bad',263,857,173,115,97)]
            if psm=='6':words.insert(0,('Breaking',144,740,395,115,96))
            return types.SimpleNamespace(stdout=tsv(words))
        with patch.object(art_crop.shutil,'which',return_value='fixture'),patch.object(art_crop.subprocess,'run',side_effect=recognize):
            boxes=art_crop._recognize_text_boxes(Image.new('RGB',(680,1000)),'Breaking Bad',focus_title=True)
        self.assertEqual(calls,['11','6']);self.assertTrue(boxes)
        box=art_crop.framing((680,1000),boxes,focus_title=True)
        self.assertLessEqual(box[0],144);self.assertGreaterEqual(box[2],539)
        self.assertLessEqual(box[1],740);self.assertGreaterEqual(box[3],972)

    def test_quiet_border_crops_whole_contrasting_art_without_blur(self):
        image=Image.new('RGB',(780,440),(2,2,18));ImageDraw.Draw(image).rectangle((235,70,610,335),fill='gold')
        raw=io.BytesIO();image.save(raw,'PNG')
        bounds=art_crop.quiet_border_bounds(image);self.assertIsNotNone(bounds)
        self.assertLessEqual(bounds[0],235);self.assertGreaterEqual(bounds[2],610)
        with patch.object(art_crop,'text_boxes',return_value=[]),patch.object(art_crop.ImageOps,'contain',side_effect=AssertionError('Unexpected fitted/blurred fallback')):
            result=Image.open(io.BytesIO(art_crop.crop_4x3(raw.getvalue(),'Stylized title',focus_title=True)))
        self.assertEqual(result.size,(480,360))

    def test_detailed_full_frame_and_uniform_blank_keep_safe_fit(self):
        image=Image.effect_noise((400,500),90).convert('RGB')
        self.assertIsNone(art_crop.quiet_border_bounds(image))
        self.assertIsNone(art_crop.quiet_border_bounds(Image.new('RGB',(400,500),'navy')))

    def test_contrasting_art_at_edge_is_not_trimmed(self):
        image=Image.new('RGB',(780,440),'navy');ImageDraw.Draw(image).rectangle((0,40,600,400),fill='gold')
        self.assertIsNone(art_crop.quiet_border_bounds(image))

    def test_normal_crop_never_uses_new_quiet_border_fallback(self):
        image=Image.new('RGB',(780,440),'navy');raw=io.BytesIO();image.save(raw,'PNG')
        with patch.object(art_crop,'text_boxes',return_value=[]),patch.object(art_crop,'quiet_border_bounds',side_effect=AssertionError('Normal profile changed')):
            self.assertTrue(art_crop.crop_4x3(raw.getvalue(),'Fixture'))

    def source(self,images):
        source=ApiSource.__new__(ApiSource)
        source.client=types.SimpleNamespace(get=lambda *args,**kwargs:{'Images':images})
        return source

    def image(self,kind,name,language='en',width=680,height=1000):
        return dict(Type=kind,Url='https://fixture.invalid/'+name,Language=language,Width=width,Height=height)

    def test_browse_prefers_original_titled_poster_to_untitled_backdrop(self):
        source=self.source([self.image('Backdrop','scenery.jpg',width=1920,height=1080),self.image('Primary','poster.jpg')])
        self.assertEqual(source.provider_image('fixture',True),'crop43:https://fixture.invalid/scenery.jpg')
        self.assertEqual(source.provider_image_for_browse('fixture'),'crop43:https://fixture.invalid/poster.jpg')

    def test_titled_landscape_thumb_takes_priority_over_portrait(self):
        source=self.source([self.image('Primary','poster.jpg'),self.image('Thumb','title.jpg',width=780,height=439)])
        self.assertEqual(source.provider_image_for_browse('fixture'),'crop43:https://fixture.invalid/title.jpg')

    def test_candidate_list_is_bounded_and_does_not_change_normal_provider_choice(self):
        source=self.source([self.image('Primary',f'poster-{n}.jpg') for n in range(8)])
        self.assertEqual(len(source.provider_image_candidates_for_browse('fixture')),3)
        source=self.source([self.image('Primary','poster.jpg'),self.image('Thumb','title.jpg',width=780,height=439)])
        self.assertEqual(source.provider_image_candidates_for_browse('fixture'),['crop43:https://fixture.invalid/title.jpg','crop43:https://fixture.invalid/poster.jpg'])

    def test_ocr_deadline_stops_additional_processes(self):
        times=iter([0,0,0,4])
        with patch.object(art_crop.shutil,'which',return_value='fixture'),patch.object(art_crop.time,'monotonic',side_effect=lambda:next(times,4)),patch.object(art_crop.subprocess,'run',return_value=types.SimpleNamespace(stdout=tsv([]))) as process:
            self.assertEqual(art_crop._recognize_text_boxes(Image.new('RGB',(680,1000)),'Fixture',focus_title=True),[])
        self.assertEqual(process.call_count,1)

    def provider_worker(self):
        from collections import OrderedDict
        import threading
        art=Artwork.__new__(Artwork)
        art.cache=OrderedDict();art.lock=threading.Lock();art.remote={};art.allowed=set()
        art.items={'fixture':{'Id':'a'*32,'Name':'Fixture','_providerArt':True,'_focusTitle':True}}
        art.source=types.SimpleNamespace(
            enrich_metadata=lambda item,**kwargs:{'Id':item['Id'],'Name':item['Name']},
            provider_image_candidates_for_browse=lambda *args:['remote:https://fixture.invalid/edge','remote:https://fixture.invalid/center'])
        return art

    def test_worker_keeps_focus_after_enrichment_and_chooses_centered_title(self):
        import jellyfin_artwork as module
        art=self.provider_worker();seen=[]
        class Response:
            headers=types.SimpleNamespace(get_content_type=lambda:'image/jpeg')
            def __init__(self,data):self.data=data
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,length):return self.data
        def request(request,**kwargs):
            data=request.full_url.rsplit('/',1)[1].encode();seen.append(data);return Response(data)
        def crop(data,title):return data+b'-crop',(True,-.35 if data==b'edge' else -.04,.6)
        with patch.object(module,'urlopen',side_effect=request),patch.object(module,'ranked_browse_crop',side_effect=crop):
            self.assertEqual(art._image('fixture'),b'center-crop')
        self.assertEqual(seen,[b'edge',b'center']);self.assertEqual(art.cache['fixture'],b'center-crop')

    def test_worker_continues_when_first_provider_image_is_unavailable(self):
        import jellyfin_artwork as module
        art=self.provider_worker()
        class Response:
            headers=types.SimpleNamespace(get_content_type=lambda:'image/jpeg')
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,length):return b'center'
        with patch.object(module,'urlopen',side_effect=[OSError('fixture'),Response()]),patch.object(module,'ranked_browse_crop',return_value=(b'valid-crop',(True,-.04,.6))):
            self.assertEqual(art._image('fixture'),b'valid-crop')

    def test_worker_rejects_untitled_thumbnail_in_favor_of_complete_poster_title(self):
        import jellyfin_artwork as module
        art=self.provider_worker()
        class Response:
            headers=types.SimpleNamespace(get_content_type=lambda:'image/jpeg')
            def __init__(self,data):self.data=data
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,length):return self.data
        with patch.object(module,'urlopen',side_effect=[Response(b'thumb'),Response(b'poster')]),patch.object(module,'ranked_browse_crop',side_effect=[(b'untitled',(False,-1,0)),(b'complete',(True,-.1,.6))]):
            self.assertEqual(art._image('fixture'),b'complete')

    def test_previous_focused_url_requires_registered_item_and_serves_new_crop(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        art=Artwork(types.SimpleNamespace(),port=0,local_logo_root=Path(temp.name))
        self.addCleanup(art.fetchers.shutdown,True);self.addCleanup(art.server.server_close);self.addCleanup(art.server.shutdown)
        identity='a'*32
        old=hashlib.md5(('text43-v3:browse-title43-v1:verified-provider-v2:'+identity).encode()).hexdigest()
        url='http://127.0.0.1:'+str(art.port)+'/art/'+old+'.jpg'
        with self.assertRaises(HTTPError) as error:urlopen(url,timeout=2)
        self.assertEqual(error.exception.code,404)
        raw=io.BytesIO();Image.new('RGB',(480,360),'gold').save(raw,'JPEG');data=raw.getvalue();seen=[]
        art._image=lambda key:seen.append(key) or data
        focused=art.register({'Id':identity,'Name':'Fixture'},provider=True,focus_title=True)
        new=focused.rsplit('/',1)[1][:-4]
        self.assertNotEqual(old,new)
        with urlopen(url,timeout=2) as response:self.assertEqual(response.read(),data)
        self.assertTrue(seen);self.assertEqual(set(seen),{new})
        self.assertIn(old,art.allowed);self.assertIn(new,art.allowed)

if __name__=='__main__':unittest.main(verbosity=2)
