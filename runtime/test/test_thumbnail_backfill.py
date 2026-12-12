"""Whole foreground, cheap blurred backfill and original portrait card mode."""
from collections import OrderedDict
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image,ImageDraw,ImageOps
PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'tools'))
import art_crop,art_crop_ocr,discovery_cards
from jellyfin_artwork import Artwork


def picture(size):
    image=Image.new('RGB',size,'gold');draw=ImageDraw.Draw(image)
    draw.rectangle((0,0,size[0]//4-1,size[1]-1),fill='red')
    draw.rectangle((size[0]*3//4,0,size[0]-1,size[1]-1),fill='blue')
    output=io.BytesIO();image.save(output,'PNG');return output.getvalue()


class ThumbnailBackfill(unittest.TestCase):
    def test_entire_foreground_is_pixel_exact_and_only_small_background_is_blurred(self):
        original_filter=Image.Image.filter;blurred=[]
        def filtering(image,operation):
            blurred.append(image.size);return original_filter(image,operation)
        for size in ((800,200),(200,800)):
            image=Image.open(io.BytesIO(picture(size))).convert('RGB')
            with patch.object(Image.Image,'filter',filtering):result=art_crop.fit_with_blur(image)
            foreground=ImageOps.contain(image,(480,360),Image.Resampling.LANCZOS)
            x=(480-foreground.width)//2;y=(360-foreground.height)//2
            self.assertEqual(result.crop((x,y,x+foreground.width,y+foreground.height)).tobytes(),foreground.tobytes())
            self.assertEqual(result.size,(480,360));self.assertGreater(max(result.getpixel((2,2))),80)
        self.assertEqual(blurred,[(120,90),(120,90)])

    def test_exact_four_by_three_needs_no_backfill(self):
        image=Image.open(io.BytesIO(picture((800,600)))).convert('RGB')
        with patch.object(Image.Image,'filter',side_effect=AssertionError('No blur when no fill is needed')):
            result=art_crop.fit_with_blur(image)
        expected=image.resize((480,360),Image.Resampling.LANCZOS)
        self.assertEqual(result.tobytes(),expected.tobytes())

    def test_discovery_portrait_keeps_original_aspect_and_never_gets_a_wide_canvas(self):
        with (patch.object(art_crop,'enabled',return_value=False),
              patch.object(art_crop,'text_boxes',side_effect=AssertionError('No OCR request off')),
              patch.object(art_crop,'fit_with_blur',side_effect=AssertionError('Native portrait has its own layout'))):
            image=Image.open(io.BytesIO(discovery_cards.image(picture((340,500)),'Fixture')))
        self.assertLess(image.width,image.height)
        self.assertAlmostEqual(image.width/image.height,340/500,delta=.002)

    def art(self):
        art=Artwork.__new__(Artwork);art.port=11405;art.allowed=set();art.items={};art.remote={}
        art.cache=OrderedDict();art.lock=threading.Lock();art.image_locks={}
        art.queue_image=lambda key:None
        art.client=SimpleNamespace(url='https://fixture.invalid',user_id='fixture',authorization='fixture')
        art.source=SimpleNamespace(provider_image=lambda identity,wide:'remote:https://fixture.invalid/art')
        return art

    def response(self,data):
        response=io.BytesIO(data)
        response.headers=SimpleNamespace(get_content_type=lambda:'image/png')
        return response

    def test_old_wide_cached_portrait_profile_cannot_override_raw_source_orientation(self):
        art=self.art();item=dict(Id='a'*32,Name='Fixture',Type='Movie')
        old=hashlib.md5(('whole43-v4:discovery-native-v1:verified-provider-v2:'+item['Id']).encode()).hexdigest()
        art.cache[old]=picture((480,360))
        url=art.register(item,provider=True,discovery=True);key=url.rsplit('/',1)[1][:-4]
        self.assertNotEqual(old,key);self.assertEqual(art.current_key(old),key)
        with tempfile.TemporaryDirectory() as folder:
            with (patch.object(art_crop,'enabled',return_value=False),
                  patch.object(art_crop_ocr,'Service',side_effect=AssertionError('No OCR worker off')),
                  patch('jellyfin_library_cache.artwork_path',return_value=Path(folder)/'fresh.jpg'),
                  patch('jellyfin_artwork.urlopen',side_effect=lambda *args,**kwargs:self.response(picture((340,500)))) as fetch):
                output=art.image(old)
                self.assertLess(Image.open(io.BytesIO(output)).width,Image.open(io.BytesIO(output)).height)
                self.assertEqual(art.discovery_layout(url)['mode'],'P')
                self.assertEqual(art.image(key),output);self.assertEqual(fetch.call_count,1)

    def test_normal_backfill_is_cached_without_extra_fetch_or_ocr(self):
        art=self.art();item=dict(Id='b'*32,Name='Fixture',Type='Movie')
        url=art.register(item,provider=True);key=url.rsplit('/',1)[1][:-4]
        with tempfile.TemporaryDirectory() as folder:
            with (patch.object(art_crop,'enabled',return_value=False),
                  patch.object(art_crop,'text_boxes',side_effect=AssertionError('No OCR request off')),
                  patch.object(art_crop,'fit_with_blur',wraps=art_crop.fit_with_blur) as fit,
                  patch('jellyfin_library_cache.artwork_path',return_value=Path(folder)/'fresh.jpg'),
                  patch('jellyfin_artwork.urlopen',side_effect=lambda *args,**kwargs:self.response(picture((800,200)))) as fetch):
                first=art.image(key);second=art.image(key)
                self.assertEqual(first,second);self.assertEqual(fetch.call_count,1);self.assertEqual(fit.call_count,1)
        rendered=Image.open(io.BytesIO(first));self.assertGreater(max(rendered.getpixel((240,20))),100)


if __name__=='__main__':unittest.main()
