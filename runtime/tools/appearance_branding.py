"""A slightly warm tint for the original TiVo silhouette in Wine Red.

Original shapes, sizes and alpha remain exact. No branding is replaced.
"""
import io
from pathlib import Path

HD_ROOT=Path('tvlib/assets/com/tivo/applib/ResAppLibImages/applib/images')
HD_NAMES=('minos_hd_image_primary_brand_logo_230x125_any.png',)
SD=Path('tvres/cablecardatsc2_TiVo/enUS/silicon/img/Sd/domestic/standard_background_480p.png')
HEADER=Path('tvres/cablecardatsc2_TiVo/enUS/atlas_video/img/bannerControlHd/domestic/Header.png')
GUIDE=Path('tvres/cablecardatsc2_TiVo/enUS/atlas_video/img/Hd/domestic/Logo_Primary.png')


def warm(original,mask_original=None,header=False):
    from PIL import Image
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.width>4096 or source.height>2160:
            raise ValueError('Unexpected TiVo branding texture')
        image=source.convert('RGBA')
    mask=None
    if mask_original is not None:
        with Image.open(io.BytesIO(mask_original)) as source:mask=source.convert('RGBA')
        if mask.size!=image.size:raise ValueError('Branding dimensions changed')
    pixels=[]
    for index,(r,g,b,a) in enumerate(image.getdata()):
        if mask is not None:
            x,y=index%image.width,index//image.width
            mr,mg,mb,ma=mask.getpixel((x,y))
            selected=(24<=x<78 and 12<=y<86 and mr>=70 and 0<=mg-mr<=14 and 0<=mb-mg<=14) if header else (
                85<=x<138 and 70<=y<100 and mg>=70 and mb>=90 and mb>mr)
            if not selected:
                pixels.append((r,g,b,a));continue
            r,g,b=mr,mg,mb
        luminance=(r*299+g*587+b*114)/1000
        pixels.append((min(255,round(luminance*1.04)),min(255,round(luminance*.99)),
                       min(255,round(luminance*.94)),a))
    image.putdata(pixels);output=io.BytesIO();image.save(output,format='PNG', compress_level=1)
    return output.getvalue()


def prepare(session,firmware,overlays=()):
    session,firmware=Path(session),Path(firmware)
    staged={guest:Path(path) for path,guest in overlays};binds=[]
    output=session/'appearance-branding-wine'
    for relative in (*(HD_ROOT/name for name in HD_NAMES),SD,HEADER,GUIDE):
        original=firmware/relative;guest='/'+relative.as_posix()
        if not original.is_file():continue
        source=staged.get(guest,original)
        target=output/relative;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(warm(source.read_bytes(),original.read_bytes() if relative in (SD,HEADER) else None,relative==HEADER))
        binds.append((target,guest))
    return binds
