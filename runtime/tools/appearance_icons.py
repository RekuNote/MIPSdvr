"""Finite Wine overlays for original Encore semantic icons.

The supplied Rivo assets contain no recording, Series Link or folder glyphs.
Keep the firmware silhouettes and recolour their cool decorative accents.
Red recording, green keep, amber warning and blue transfer badges stay intact.
No branding, fonts, provider logos, poster art or final-frame pixels are inputs.
"""
import io
import re
from pathlib import Path

from central_menu_resources import LOCALES,load

IMAGE_ROOT='com/tivo/applib/ResAppLibImages/applib/images/'
RESOURCE='com.tivo.applib.ResAppLibImages.val'
WARM_WHITE=(235,230,233)
FOLDER_DARK=(62,31,47)
FOLDER_LIGHT=(203,173,189)

# Exact filenames from the HD resource table; not filename pattern matching.
# Each is a 40x40 standalone PNG, not a poster or a region of an image atlas.
ICON_ROLES={
    'minos_hd_icon_on_disk_sm_en.png':'glyph',
    'minos_hd_icon_single_explicit_record_any.png':'glyph',
    'minos_hd_icon_single_explicit_download_any.png':'glyph',
    'minos_hd_icon_season_pass.png':'glyph',
    'minos_hd_icon_season_pass_download.png':'glyph',
    'minos_hd_icon_seasonpass_wishlist.png':'glyph',
    'minos_icon_wishlist_sm_any.png':'glyph',
    'minos_hd_icon_folder_sm_any.png':'folder',
    'tivo_hd_icon_folder_sm_any.png':'folder',
    'minos_hd_icon_info_folder_sm_any.png':'folder',
    'minos_hd_icon_wishlist_folder_sm_any.png':'folder',
    'minos_hd_icon_recording_now_folder_sm_en.png':'folder',
    'minos_hd_icon_downloading_now_folder_sm_any.png':'folder',
    'minos_hd_icon_mail_messages_sm_any.png':'mail',
}
DECORATIVE={
    'minos_hd_icon_hd_en.png':('badge',(40,40)),
    'minos_hd_icon_hd_sm_en.png':('badge',(35,36)),
    'minos_hd_icon_uhd_sm_en.png':('badge',(35,36)),
    'qm_icon_hd.png':('badge',(37,24)),
    'tivo_hd_icon_offer_free_en.png':('badge',(96,40)),
    'argon_image_highlighter_arrow_left_27x28_any.png':('hint',(27,28)),
    'argon_image_highlighter_arrow_right_27x28_any.png':('hint',(27,28)),
    'argon_image_highlighter_arrow_left_control_26x29_any.png':('hint',(26,29)),
    'argon_image_highlighter_arrow_right_control_26x29_any.png':('hint',(26,29)),
}
LOADING_ASSETS={
    **{f'tvlib/assets/com/tivo/encore/ResEncoreImages/encore/images/tivo_hd_image_loading_indicator_{frame:02d}_any.png':
       (80,80) for frame in range(1,9)},
    **{f'tvlib/assets/{IMAGE_ROOT}tivo_hd_image_loading_indicator_sm_{frame:02d}_any.png':
       (40,40) for frame in range(1,9)},
    **{f'tvres/cablecardatsc2_TiVo/enUS/atlas_uicommon/img/Hd/domestic/loading_indicator_{frame:02d}.png':
       (80,80) for frame in range(1,9)},
}


def loading_texture(original,expected):
    """Pointwise warm-white palette for original animation frames, no redraw."""
    from PIL import Image
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.size!=expected or expected not in ((40,40),(80,80)):
            raise ValueError('Unexpected native loading frame')
        image=source.convert('RGBA')
    pixels=[]
    for r,g,b,a in image.getdata():
        if a and b>r+12 and b>=g:
            # A fixed scale across every frame keeps the authored bright head
            # and dim tail rotating; do not normalise each frame separately.
            colour=tuple(round(value*max(r,g,b)/255) for value in WARM_WHITE)
            pixels.append((*colour,a))
        else:pixels.append((r,g,b,a))
    image.putdata(pixels);output=io.BytesIO();image.save(output,format='PNG', compress_level=1);return output.getvalue()


def white_badge(original):
    """Retain original lettering contrast, alpha and badge silhouette.

    The native blue badge encodes both its dark inset and pale text in blue.
    Mapping every blue pixel to one grey erased the HD/UHD lettering.
    """
    from collections import Counter
    from PIL import Image,ImageFilter
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or not 0<source.width<=128 or not 0<source.height<=64:
            raise ValueError('Unexpected native badge resource')
        image=source.convert('RGBA')
    pixels=list(image.getdata());alpha=image.getchannel('A')
    inner=alpha.filter(ImageFilter.MinFilter(3))
    blue=lambda p:p[3]>0 and p[2]>p[0]+12 and p[2]>=p[1]
    colours=Counter(p[:3] for p in pixels if blue(p) and p[3]>=128)
    if not colours:return original
    base=colours.most_common(1)[0][0]
    luminance=lambda p:(p[0]*299+p[1]*587+p[2]*114)/1000
    low=luminance(base);high=max(luminance(p) for p in pixels if blue(p))
    result=[]
    for index,pixel in enumerate(pixels):
        if not blue(pixel):result.append(pixel);continue
        r,g,b,a=pixel;x,y=index%image.width,index//image.width
        shade=max(0,min(1,(luminance(pixel)-low)/max(1,high-low)))
        value=round(235*shade)
        # Keep the authored outer coverage; the inset remains dark while the
        # existing glyphs and a thin silhouette edge become neutral white.
        if a>=128 and inner.getpixel((x,y))<max(0,a-40):value=235
        result.append((value,value,value,a))
    image.putdata(result);output=io.BytesIO();image.save(output,format='PNG', compress_level=1);return output.getvalue()


def icon_role(key,value):
    if not isinstance(value,str) or any(word in key.upper() for word in
        ('BRANDING','LOGO','FONT','POSTER','ARTWORK')):return None
    match=re.fullmatch(re.escape(IMAGE_ROOT)+r'([^/]+)@([0-9]+),([0-9]+)',value)
    if not match:return None
    size=tuple(map(int,match.groups()[1:]));name=match[1]
    if size==(40,40) and name in ICON_ROLES:return ICON_ROLES[name]
    role,expected=DECORATIVE.get(name,(None,None))
    return role if size==expected else None


def transform_icon(original,role):
    """Preserve alpha and all non-blue status pixels byte for byte."""
    from PIL import Image
    if role not in ('folder','glyph','badge','hint','mail'):raise ValueError('Unknown semantic icon role')
    with Image.open(io.BytesIO(original)) as source:
        sizes={size for name,(kind,size) in DECORATIVE.items() if kind==role} if role in ('badge','hint') else {(40,40)}
        if source.format!='PNG' or source.size not in sizes:raise ValueError('Unexpected HD icon resource')
        image=source.convert('RGBA')
    pixels=list(image.getdata())
    if role=='badge':return white_badge(original)
    if role=='hint':
        # Rivo's actual popup hint uses neutral RGB223 with its authored
        # translucency. Preserve native geometry and alpha, not blue bevels.
        result=[(223,223,223,a) for r,g,b,a in pixels]
        image.putdata(result);output=io.BytesIO();image.save(output,format='PNG', compress_level=1);return output.getvalue()
    def eligible(pixel):
        r,g,b,a=pixel
        # A folder's dark-blue transfer badge has no green component; keep it.
        return a>0 and b>r+15 and b>=g and (g>r+10 if role=='folder' else g>=r)
    peak=max((max(pixel[:3]) for pixel in pixels if eligible(pixel)),default=0)
    if not peak:return original
    result=[]
    for pixel in pixels:
        if not eligible(pixel):result.append(pixel);continue
        r,g,b,a=pixel
        if role=='folder':
            amount=(r*299+g*587+b*114)/255000
            colour=tuple(round(dark+(light-dark)*amount) for dark,light in zip(FOLDER_DARK,FOLDER_LIGHT))
        else:
            white=(235,235,235) if role=='mail' else WARM_WHITE
            colour=tuple(round(value*max(r,g,b)/peak) for value in white)
        result.append((*colour,a))
    image.putdata(result);output=io.BytesIO();image.save(output,format='PNG', compress_level=1);return output.getvalue()


def prepare(session,firmware,overlays=(),config=None):
    from appearance import resolve
    if resolve(config)['theme']!='wine_red':return []
    session,firmware=Path(session),Path(firmware)
    staged={guest:Path(path) for path,guest in overlays}
    candidates={}
    for locale in LOCALES:
        relative=Path('tvlib/locale')/locale/RESOURCE
        source=staged.get('/'+relative.as_posix(),firmware/relative)
        if not source.is_file():continue
        try:mapping=load(source.read_bytes())
        except (ValueError,IndexError,KeyError,UnicodeError):continue
        for key,entry in mapping.items():
            role=icon_role(key,entry.value)
            if role:candidates[entry.value.split('@',1)[0]]=role
    binds=[]
    for name,role in sorted(candidates.items()):
        relative=Path('tvlib/assets')/name;guest='/'+relative.as_posix()
        source=staged.get(guest,firmware/relative)
        if not source.is_file():continue
        original=source.read_bytes()
        try:rewritten=transform_icon(original,role)
        except (ValueError,OSError):continue
        if rewritten==original:continue
        target=session/'appearance-icons-wine'/relative
        target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(rewritten)
        binds.append((target,guest))
    for name,expected in sorted(LOADING_ASSETS.items()):
        relative=Path(name);guest='/'+relative.as_posix()
        source=staged.get(guest,firmware/relative)
        if not source.is_file():continue
        original=source.read_bytes()
        try:rewritten=loading_texture(original,expected)
        except (ValueError,OSError):continue
        if rewritten==original:continue
        target=session/'appearance-icons-wine'/relative
        target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(rewritten)
        binds.append((target,guest))
    from appearance_thumbs import prepare as prepare_thumbs
    binds.extend(prepare_thumbs(session,firmware,overlays,config))
    return binds


prepare_icons=prepare
