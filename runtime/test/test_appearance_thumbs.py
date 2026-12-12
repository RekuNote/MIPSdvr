import configparser,io,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import appearance_thumbs as thumbs


def png(size,colour):
    output=io.BytesIO();Image.new('RGBA',size,colour).save(output,format='PNG');return output.getvalue()


class RatingTextures(unittest.TestCase):
    def test_count_and_direction_use_correct_regional_source_without_changing_canvas(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);firmware=root/'firmware';session=root/'session';originals={}
            for index,(relative,role) in enumerate(thumbs.targets().items()):
                path=firmware/relative;path.parent.mkdir(parents=True,exist_ok=True)
                originals[path]=png((64,40),(0,150,0,255));path.write_bytes(originals[path])
            for direction in ('up','down'):
                for count in (1,2,3):
                    path=firmware/thumbs.SOURCE_ROOT/thumbs.source_name(direction,count)
                    path.parent.mkdir(parents=True,exist_ok=True)
                    path.write_bytes(png((42+9*(count-1),42),(count*60,255 if direction=='up' else 0,240,255)))
            with patch('appearance.resolve',return_value={'theme':'wine_red'}):binds=thumbs.prepare(session,firmware)
            self.assertEqual(len(binds),60)
            for path,guest in binds:
                direction,count=thumbs.targets()[guest[1:]]
                with Image.open(path) as image:
                    self.assertEqual(image.size,(64,40))
                    self.assertEqual(image.getpixel((32,20)),(count*60,255 if direction=='up' else 0,240,255))
            for path,raw in originals.items():self.assertEqual(path.read_bytes(),raw)

    def test_blue_never_reads_assets_or_writes_overlay(self):
        with patch('appearance.resolve',return_value={'theme':'blue'}),patch.object(Path,'read_bytes',side_effect=AssertionError):
            self.assertEqual(thumbs.prepare('/missing/session','/missing/firmware'),[])

    def test_missing_or_wrong_regional_art_preserves_original(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);firmware=root/'firmware'
            relative=next(iter(thumbs.targets()));path=firmware/relative
            path.parent.mkdir(parents=True);raw=png((40,40),(0,255,0,255));path.write_bytes(raw)
            source=firmware/thumbs.SOURCE_ROOT/thumbs.source_name('up',1)
            source.parent.mkdir(parents=True);source.write_bytes(png((100,100),(255,255,255,255)))
            with patch('appearance.resolve',return_value={'theme':'wine_red'}):self.assertEqual(thumbs.prepare(root/'session',firmware),[])
            self.assertEqual(path.read_bytes(),raw)


if __name__=='__main__':unittest.main()
