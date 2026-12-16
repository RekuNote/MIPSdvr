"""Wine rating icons from the original regional artwork in the user's VHD.

Only standalone rating-count textures are substituted. The original widgets,
resource dimensions, remote-button hints and Blue theme remain unchanged.
No artwork is included in the application source or factory configuration.
"""
import io
from pathlib import Path

TVRES='tvres/cablecardatsc2_TiVo/enUS/'
SOURCE_ROOT=TVRES+'soma_uicommon/img/Sd/virgindvb/'
APP_ROOT='tvlib/assets/com/tivo/applib/ResAppLibImages/applib/images/'


def source_name(direction,count):
    if direction not in ('up','down') or count not in (1,2,3):raise ValueError('Native rating count')
    word='Up' if direction=='up' else 'Dn'
    suffix=9 if direction=='up' and count==3 else 8
    return f'thumb{word}{count}_240_{suffix}_c.png'


def targets():
    result={}
    for direction in ('up','down'):
        for count in (1,2,3):
            role=(direction,count)
            for name in (f'minos_icon_thumbs_{direction}_{count}_any.png',
                         f'minos_icon_thumbs_{direction}_{count}_bod_any.png',
                         f'tivo_hd_icon_thumbs_{direction}_{count}_bod_any.png'):
                result[APP_ROOT+name]=role
            result[TVRES+'atlas_video/img/bannerControlHd/domestic/'+
                   f'tivo_hd_icon_thumbs_{direction}_{count}_bod_any.png']=role
            short='up' if direction=='up' else 'dn'
            for prefix in ('cb','smg'):
                result[TVRES+f'atlas_video/img/{prefix}_thumbs{count}{short}_v2027_c.png']=role
            for region in ('domestic','onodvb','comhemdvb'):
                result[TVRES+f'soma_uicommon/img/Sd/{region}/'+source_name(direction,count)]=role
            result[TVRES+f'soma_uicommon/img/Sd/domestic/thumb_{count}{short}_sm_240_1_c.png']=role
    return result


def texture(original,regional,count):
    from PIL import Image,ImageOps
    with Image.open(io.BytesIO(original)) as image:
        if image.format!='PNG' or not 0<image.width<=160 or not 0<image.height<=96:
            raise ValueError('Unexpected native rating texture')
        size=image.size
    with Image.open(io.BytesIO(regional)) as image:
        if image.format!='PNG' or image.size!=(42+9*(count-1),42):
            raise ValueError('Unexpected regional rating artwork')
        image=image.convert('RGBA')
    fitted=ImageOps.contain(image,size,Image.Resampling.LANCZOS)
    result=Image.new('RGBA',size)
    result.alpha_composite(fitted,((size[0]-fitted.width)//2,(size[1]-fitted.height)//2))
    output=io.BytesIO();result.save(output,format='PNG', compress_level=1);return output.getvalue()


def prepare(session,firmware,overlays=(),config=None):
    from appearance import resolve
    if resolve(config)['theme']!='wine_red':return []
    session,firmware=Path(session),Path(firmware)
    staged={guest:Path(path) for path,guest in overlays}
    sources={};binds=[]
    for relative,role in targets().items():
        direction,count=role
        if role not in sources:
            path=firmware/SOURCE_ROOT/source_name(direction,count)
            try:sources[role]=path.read_bytes() if path.stat().st_size<=65536 else None
            except OSError:sources[role]=None
        if sources[role] is None:continue
        guest='/'+relative;source=staged.get(guest,firmware/relative)
        try:
            if source.stat().st_size>65536:continue
            rewritten=texture(source.read_bytes(),sources[role],count)
        except (ValueError,OSError):continue
        target=session/'appearance-thumbs-wine'/relative
        target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(rewritten)
        binds.append((target,guest))
    return binds
