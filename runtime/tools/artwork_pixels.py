"""Decode artwork for its actual display size before loading JPEG pixels."""
import io
from PIL import Image,ImageOps


def rgb(data,*,size=(960,720),draft=True):
    with Image.open(io.BytesIO(data)) as source:
        # JPEG can discard unneeded DCT detail during decoding. PNG has no
        # equivalent draft decoder. Request this before convert/transpose,
        # which load the full image. Keep full resolution for OCR coordinates.
        if draft and source.format=='JPEG':source.draft('RGB',size)
        return ImageOps.exif_transpose(source).convert('RGB')
