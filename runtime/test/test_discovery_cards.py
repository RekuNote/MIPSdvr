"""Original portrait/wide view contracts and isolated authenticated art profiles."""
from collections import OrderedDict
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import hashlib,io,os,shutil,struct,subprocess,sys,tempfile,threading,time,unittest,uuid
from PIL import Image,ImageDraw
PROJECT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(PROJECT/'tools'))
import art_crop,discovery_cards
from central_menu_resources import load
from jellyfin_artwork import Artwork
from jellyfin_ondemand import OnDemand
from mips_elf import MipsElf

def picture(size):
    image=Image.new('RGB',size,'navy');ImageDraw.Draw(image).rectangle((size[0]//4,size[1]//4,size[0]*3//4,size[1]*3//4),fill='gold')
    output=io.BytesIO();image.save(output,'JPEG');return output.getvalue()

class DiscoveryCards(unittest.TestCase):
    def test_original_resource_has_portrait_and_native_title_geometry(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))
        for locale in ('en_us_720p_domestic','en_ca_720p_domestic'):
            values=load((firmware/'tvlib/locale'/locale/'com.tivo.encore.discovery.ResCandy.val').read_bytes())
            for key,value in {'IMAGE_MOVIE_NON_EPISODIC_WIDTH':'83','IMAGE_MOVIE_NON_EPISODIC_HEIGHT':'125',
                'IMAGE_SERIES_OR_EPISODE_WIDTH':'167','IMAGE_SERIES_OR_EPISODE_HEIGHT':'125',
                'VIEW_MOVIE_SUBTEXT_LINES':'5','VIEW_MOVIE_SUBTEXT_BOUNDS':'94; 11; 82; 117'}.items():
                self.assertEqual(values[key].value,value,key)
        elf=MipsElf((firmware/'tvbin/haxeapps/tivo_tcdui/tcdui').read_bytes())
        for address,value in {0x41a4acc:0x1c52644,0x4bc7bd0:0x1c52644,
            0x1c52644:0x3c1c02f8,0x1c52648:0x279cb330,0x1c5264c:0x0399e021,0x1c52650:0x27bdff58,
            0x1c73424:0xafc200c8, # Original Widget retains the same Info/action model at +200.
            0x1c736cc:0x0320f809, # Original native view receives title + year callback.
            0x1c96f28:0xae020020,0x1c96f34:0xae020024,
            0x1c96ff4:0x24060337,0x1c98838:0x2406033a,0x20f217c:0x24060190}.items():
            self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],value,hex(address))

    def test_safe_wide_pixels_and_safe_portrait_crops_stay_identical(self):
        with patch.object(art_crop,'LOW_END',False),patch.object(art_crop,'text_boxes',return_value=[]):
            wide=picture((480,360));self.assertEqual(discovery_cards.image(wide,'Fixture'),art_crop.crop_4x3(wide,'Fixture'))
        boxes=[(220,440,460,530)]
        with patch.object(art_crop,'enabled',return_value=True),patch.object(art_crop,'text_boxes',return_value=boxes):
            portrait=picture((680,1000));self.assertEqual(discovery_cards.image(portrait,'Fixture'),art_crop.crop_4x3(portrait,'Fixture'))

    def test_uncroppable_portrait_remains_portrait_without_blurred_canvas(self):
        with (patch.object(art_crop,'LOW_END',False),patch.object(art_crop,'text_boxes',return_value=[]),
             patch.object(art_crop.ImageFilter,'GaussianBlur',side_effect=AssertionError('no blurred portrait canvas'))):
            result=Image.open(io.BytesIO(discovery_cards.image(picture((680,1000)),'Fixture')))
        self.assertLess(result.width,result.height);self.assertLessEqual(result.width,480);self.assertLessEqual(result.height,720)

    def test_art_profile_does_not_replace_normal_or_browse_images(self):
        art=Artwork.__new__(Artwork);art.allowed=set();art.items={};art.port=11405;art.queue_image=lambda key:None
        item=dict(Id=uuid.UUID(int=1).hex,Name='Fixture')
        normal=art.register(item,provider=True);browse=art.register(item,provider=True,focus_title=True);native=art.register(item,provider=True,discovery=True)
        self.assertEqual(len({normal,browse,native}),3)
        key=native.rsplit('/',1)[1][:-4];art.lock=threading.Lock();art.cache=OrderedDict({key:picture((340,500))})
        self.assertEqual(art.discovery_layout(native),dict(mode='P',width=340,height=500))
        self.assertIsNone(art.discovery_layout(normal));self.assertEqual(art.register(item,provider=True),normal)

    def source(self):
        return SimpleNamespace(provider_section='jellyfin',client=SimpleNamespace(url='https://fixture.invalid',user_id='fixture',authorization='fixture'))

    def test_receipt_requires_exact_proxy_key_and_current_account_scope(self):
        source=self.source();item=dict(Id=uuid.UUID(int=1).hex,_server='jellyfin')
        url='http://10.0.2.2:11405/art/'+'a'*32+'.jpg'
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);self.assertTrue(discovery_cards.publish(536870913,url,'P',source,item,root))
            fields=(root/'536870913.discovery').read_text().split()
            self.assertEqual(fields[:3],['1','P','a'*32]);self.assertEqual(fields[3],(root/'discovery.scope').read_text().strip())
            self.assertTrue(time.time()<int(fields[4])<=time.time()+1201)
            self.assertFalse(discovery_cards.publish(536870913,url+'?token=excluded','P',source,item,root))
            prior=fields[3];source.client.user_id='other'
            self.assertTrue(discovery_cards.publish(536870913,url,'W',source,item,root))
            self.assertNotEqual(prior,(root/'discovery.scope').read_text().strip())
            unknown=SimpleNamespace(sources=[('jellyfin',source)],owner={})
            self.assertFalse(discovery_cards.publish(536870913,url,'P',unknown,dict(item,_server='unknown'),root))

    def test_native_cards_keep_real_series_movie_ids_actions_and_flyouts(self):
        demand=OnDemand.__new__(OnDemand);demand.lock=threading.RLock();demand.source=self.source()
        rows=[dict(Id=uuid.UUID(int=n).hex,Name=f'Fixture {n}',Type='Series' if n==4 else 'Movie',ProductionYear=2012,_server='jellyfin') for n in range(1,5)]
        before=deepcopy(rows);urls={row['Id']:'http://10.0.2.2:11405/art/'+f'{n:032x}'+'.jpg' for n,row in enumerate(rows,1)}
        demand.discovery_picks=lambda count:[('ON DEMAND','On Demand',536870912+n,row) for n,row in enumerate(rows,1)]
        demand.artwork=SimpleNamespace(status=lambda url:'ready',discovery_layout=lambda url:dict(mode='P' if url==urls[rows[3]['Id']] else 'W',width=340 if url==urls[rows[3]['Id']] else 480,height=500 if url==urls[rows[3]['Id']] else 360))
        demand.images=lambda row,**kwargs:dict(image=[dict(type='image',imageType=kind,imageUrl=urls[row['Id']],width=480,height=360) for kind in ('showcaseBanner','tvShowSeriesLogo','moviePoster')])
        with patch('usb_update_state.active',return_value=False),patch('host_controls.discovery_preferences',return_value=(True,True,True)),patch.object(discovery_cards,'capable',return_value=True),patch.object(discovery_cards,'publish',return_value=True):
            reply=demand.discovery(dict(type='candyBarGet',screenIdentifier=dict(screenName='fixture')))
        self.assertEqual(len(reply['candy']),4);self.assertEqual(rows,before)
        for n,candy in enumerate(reply['candy'],1):
            self.assertEqual(candy['identifier']['collectionType'],'series' if n==4 else 'movie')
            self.assertEqual(candy['identifier']['collectionId'],f'tivo:cl.{536870912+n}')
            self.assertEqual(candy['selectAction'],dict(type='collectionDetailUiAction',collectionId=f'tivo:cl.{536870912+n}'))
            self.assertEqual(candy['flyout']['collectionType'],'series' if n==4 else 'movie')
            self.assertEqual(candy['image'],candy['authoredImage'])
        self.assertEqual(reply['candy'][3]['image'][0]['width'],340)

    def test_compiled_native_adapter_changes_only_presentation_fields(self):
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').exists():compiler='C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler);env=dict(os.environ,PATH=str(Path(compiler).parent)+os.pathsep+os.environ.get('PATH',''))
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/('cards.exe' if os.name=='nt' else 'cards')
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror',str(Path(__file__).with_suffix('.c')),'-o',str(target)],env=env,check=True,capture_output=True,text=True)
            result=subprocess.run([str(target),folder],env=env,check=True,capture_output=True,text=True)
            self.assertIn('preserve real info, actions and every non-layout byte',result.stdout)

if __name__=='__main__':unittest.main()
