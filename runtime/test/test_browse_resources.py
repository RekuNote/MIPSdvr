"""The native layout switch uses only an original session resource copy."""
from pathlib import Path
import sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from central_menu_resources import Value,load,dump
from browse_resources import KEY,LOOK,CAPTION_LOOK,POSTER_LOOK,CARD_BOUNDS,RELATIVE,prepare,rewrite

class BrowseResources(unittest.TestCase):
    def fixture(self,flag='false'):
        return dump({KEY:Value(0,flag),LOOK:Value(6,'1'),CAPTION_LOOK:Value(6,'0'),
                     POSTER_LOOK:Value(6,'1'),'UNTREATED':Value(4,'original fixture text'),
                     'MIDDLE_GRID_CELL_MOVIE_IMAGE_BOUNDS':Value(8,'48; 13; 87; 130'),
                     'MIDDLE_GRID_CELL_TV_IMAGE_BOUNDS':Value(8,'32; 13; 119; 89'),
                     'MIDDLE_GRID_CELL_MOVIE_TEXT_BOUNDS':Value(8,'9; 145; 164; 33'),
                     'MIDDLE_GRID_CELL_TV_TEXT_BOUNDS':Value(8,'9; 117; 164; 60')})
    def test_only_original_layout_and_card_style_change(self):
        result=load(rewrite(self.fixture()))
        self.assertEqual(result[KEY].value,'true')
        self.assertEqual(result[LOOK].value,result[CAPTION_LOOK].value)
        self.assertEqual(result[POSTER_LOOK].value,'1')
        self.assertEqual(result['UNTREATED'].value,'original fixture text')
        self.assertEqual(rewrite(rewrite(self.fixture())),rewrite(self.fixture()))
        before=load(self.fixture())
        self.assertEqual({key for key in before if dump({key:before[key]})!=dump({key:result[key]})},{KEY,LOOK,*CARD_BOUNDS})
    def test_larger_art_fits_card_and_does_not_overlap_caption(self):
        result=load(rewrite(self.fixture()))
        for kind in ('MOVIE','TV'):
            image=list(map(int,result['MIDDLE_GRID_CELL_'+kind+'_IMAGE_BOUNDS'].value.split(';')))
            text=list(map(int,result['MIDDLE_GRID_CELL_'+kind+'_TEXT_BOUNDS'].value.split(';')))
            self.assertGreaterEqual(image[2],160);self.assertGreaterEqual(image[3],120)
            self.assertLessEqual(image[0]+image[2],175)
            self.assertLessEqual(image[1]+image[3],text[1])
            self.assertLessEqual(text[1]+text[3],178)
    def test_unrecognized_image_geometry_is_rejected(self):
        values=load(self.fixture());values['MIDDLE_GRID_CELL_MOVIE_IMAGE_BOUNDS']=Value(8,'0; 0; 900; 700')
        with self.assertRaises(ValueError):rewrite(dump(values))
    def test_unknown_firmware_is_rejected(self):
        with self.assertRaises(ValueError):rewrite(dump({'other':Value(0,'false')}))
        with self.assertRaises(ValueError):rewrite(self.fixture('unknown'))
    def test_unknown_caption_style_and_missing_enum_are_rejected(self):
        values=load(self.fixture());values[LOOK].value='2'
        with self.assertRaises(ValueError):rewrite(dump(values))
        values=load(self.fixture());del values[CAPTION_LOOK]
        with self.assertRaises(ValueError):rewrite(dump(values))
    def test_firmware_input_stays_unchanged_and_output_is_only_in_session(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);firmware=root/'firmware';session=root/'session';session.mkdir()
            relative=RELATIVE.format('en_us_720p_domestic');source=firmware/relative
            source.parent.mkdir(parents=True);original=self.fixture();source.write_bytes(original)
            bindings=prepare(session,firmware)
            self.assertEqual(len(bindings),1);target,guest=bindings[0]
            self.assertEqual(target.parent,session);self.assertEqual(guest,'/'+relative)
            self.assertEqual(source.read_bytes(),original)
            self.assertEqual(load(target.read_bytes())[KEY].value,'true')
            self.assertEqual(load(target.read_bytes())[LOOK].value,'0')
if __name__=='__main__':unittest.main(verbosity=2)
