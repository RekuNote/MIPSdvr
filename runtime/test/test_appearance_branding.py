import io,tempfile,unittest
from pathlib import Path
from PIL import Image
from appearance_branding import warm,prepare,HD_ROOT,HD_NAMES,SD,GUIDE

def png(size,colour):
    image=Image.new('RGBA',size,colour);out=io.BytesIO();image.save(out,format='PNG');return out.getvalue()

class BrandingTests(unittest.TestCase):
    def test_warm_original_silhouette_preserves_size_and_alpha(self):
        raw=png((3,2),(135,150,160,117));result=Image.open(io.BytesIO(warm(raw)))
        self.assertEqual(result.size,(3,2));r,g,b,a=result.getpixel((1,1))
        self.assertGreater(r,g);self.assertGreater(g,b);self.assertEqual(a,117)

    def test_sd_mask_changes_only_original_bright_logo_pixels(self):
        image=Image.new('RGBA',(160,120),(15,25,45,255));image.putpixel((100,80),(80,140,180,220))
        raw=io.BytesIO();image.save(raw,format='PNG')
        result=Image.open(io.BytesIO(warm(raw.getvalue(),raw.getvalue())))
        self.assertNotEqual(result.getpixel((100,80)),image.getpixel((100,80)))
        self.assertEqual(result.getpixel((100,80))[3],220)
        self.assertEqual(result.getpixel((99,80)),image.getpixel((99,80)))
        self.assertEqual(result.getpixel((10,10)),image.getpixel((10,10)))

    def test_only_explicit_original_branding_paths_are_overlaid(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'firmware';session=Path(folder)/'session'
            logo=root/HD_ROOT/HD_NAMES[0];logo.parent.mkdir(parents=True);raw=png((2,2),(120,130,140,200));logo.write_bytes(raw)
            other=logo.with_name('unrelated-logo.png');other.write_bytes(raw)
            binds=prepare(session,root)
            self.assertEqual([guest for _,guest in binds],['/'+(HD_ROOT/HD_NAMES[0]).as_posix()])
            self.assertEqual(logo.read_bytes(),raw);self.assertEqual(other.read_bytes(),raw)

    def test_banner_warms_only_original_logo_mask_and_keeps_purple_background(self):
        mask=Image.new('RGBA',(114,114),(18,35,52,255));mask.putpixel((45,50),(135,144,153,230))
        current=Image.new('RGBA',mask.size,(48,37,47,255));current.putpixel((45,50),(135,144,153,230))
        original=io.BytesIO();mask.save(original,format='PNG');source=io.BytesIO();current.save(source,format='PNG')
        result=Image.open(io.BytesIO(warm(source.getvalue(),original.getvalue(),header=True)))
        r,g,b,a=result.getpixel((45,50));self.assertGreater(r,g);self.assertGreater(g,b);self.assertEqual(a,230)
        self.assertEqual(result.getpixel((90,50)),(48,37,47,255))

    def test_native_guide_logo_receives_same_warm_tint(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'firmware';session=Path(folder)/'session'
            logo=root/GUIDE;logo.parent.mkdir(parents=True)
            raw=png((230,125),(135,150,160,117));logo.write_bytes(raw)
            binds=prepare(session,root)
            self.assertEqual([guest for _,guest in binds],['/'+GUIDE.as_posix()])
            result=Image.open(binds[0][0]).convert('RGBA')
            self.assertEqual(result.size,(230,125))
            r,g,b,a=result.getpixel((100,60))
            self.assertGreater(r,g);self.assertGreater(g,b);self.assertEqual(a,117)
            self.assertEqual(logo.read_bytes(),raw)

if __name__=='__main__':unittest.main()
