"""Browse focus retains complete title regions and independent artwork caches."""
import io,sys,threading,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from PIL import Image,ImageDraw
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import art_crop
from jellyfin_artwork import Artwork
from jellyfin_ondemand import OnDemand

class BrowseArtwork(unittest.TestCase):
    def test_focus_enlarges_title_without_clipping_any_word(self):
        boxes=[(550,650,850,730),(880,650,1040,730)]
        ordinary=art_crop.framing((1920,1080),boxes)
        focused=art_crop.framing((1920,1080),boxes,focus_title=True)
        self.assertLess(focused[2]-focused[0],ordinary[2]-ordinary[0])
        for left,top,right,bottom in boxes:
            self.assertLessEqual(focused[0],left);self.assertGreaterEqual(focused[2],right)
            self.assertLessEqual(focused[1],top);self.assertGreaterEqual(focused[3],bottom)
        self.assertAlmostEqual((focused[2]-focused[0])/(focused[3]-focused[1]),4/3,places=2)
    def test_edge_titles_stay_inside_source_and_complete(self):
        for bounds in ((0,0,350,120),(1350,850,1595,895),(30,100,1580,850)):
            box=art_crop.framing((1600,900),[bounds],focus_title=True)
            if box is None:continue  # Fit is required when the complete title cannot fit.
            self.assertGreaterEqual(box[0],0);self.assertGreaterEqual(box[1],0)
            self.assertLessEqual(box[2],1600);self.assertLessEqual(box[3],900)
            self.assertLessEqual(box[0],bounds[0]);self.assertGreaterEqual(box[2],bounds[2])
    def test_unknown_or_too_tall_title_is_never_partially_cropped(self):
        self.assertIsNone(art_crop.framing((800,1200),[],focus_title=True))
        self.assertIsNone(art_crop.framing((800,1200),[(20,0,780,1200)],focus_title=True))
    def test_actual_pixels_gain_title_area_even_for_existing_four_by_three(self):
        image=Image.new('RGB',(1600,1200),'navy')
        ImageDraw.Draw(image).rectangle((600,850,1000,940),fill='yellow')
        raw=io.BytesIO();image.save(raw,'PNG')
        with patch.object(art_crop,'enabled',return_value=True),patch.object(art_crop,'text_boxes',return_value=[(600,850,1000,940)]):
            normal=Image.open(io.BytesIO(art_crop.crop_4x3(raw.getvalue(),'Fixture')))
            focused=Image.open(io.BytesIO(art_crop.crop_4x3(raw.getvalue(),'Fixture',focus_title=True)))
        def yellow(picture):return sum(r>180 and g>180 and b<80 for r,g,b in picture.getdata())
        self.assertEqual(focused.size,(480,360));self.assertGreater(yellow(focused),yellow(normal)*2)
    def test_browse_cache_does_not_replace_other_screens_crop(self):
        art=Artwork.__new__(Artwork);art.allowed=set();art.items={};queued=[];art.queue_image=queued.append;art.port=11405
        item={'Id':uuid.UUID(int=1).hex,'Name':'Fixture'}
        normal=art.register(item,provider=True);focused=art.register(item,provider=True,focus_title=True)
        self.assertNotEqual(normal,focused)
        self.assertEqual(art.register(item,provider=True),normal)
        self.assertEqual(sorted(row['_focusTitle'] for row in art.items.values()),[False,True])
    def test_mix_and_its_collection_use_same_focused_art(self):
        demand=OnDemand.__new__(OnDemand);item={'Id':uuid.UUID(int=1).hex,'Name':'Fixture','Type':'Movie'}
        demand.items={1:item};demand.ensure_item=lambda number:None;calls=[]
        demand.collection=lambda number,**kw:calls.append(('collection',kw['focus_title'])) or {}
        demand.images=lambda item,**kw:calls.append(('images',kw.get('focus_title',False))) or {}
        demand.availability=lambda number:{}
        demand.mix(1)
        self.assertEqual(calls,[('collection',True),('images',True)])

if __name__=='__main__':unittest.main(verbosity=2)
