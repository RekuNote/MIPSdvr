"""Wine palette overlays for original firmware widgets, never the final frame.

Only locale colours and named UI textures change. Fonts, programme artwork,
video and the original renderer are left to the firmware. Separate scoped
adapters theme original functional icons and warm the original TiVo shape.
The original VHD/resources remain read-only; generated textures are per-session.
"""
import io
import math
import re
from pathlib import Path,PurePosixPath

from central_menu_resources import LOCALES,load,dump

CENTRE=(54,25,37)
EDGE=(28,13,19)
PANEL=(23,10,16)
BORDER=(173,120,149)
SELECTION=(103,13,14)
SELECTED_BORDER=(236,28,36)
VIDEO_FRAME=(173,120,149)
MINIPLAYER_STROKE=(97,92,95)
MINIPLAYER_OUTLINE_RADIUS=16
MINIPLAYER_SHADOW_OPACITY=.20
DISCOVERY_CARD_BORDER=(100,96,99)
DISCOVERY_CARD_BACKGROUND=(15,10,14)
DISCOVERY_CARD_TEXT=0xd7d4d7
INACTIVE_RIGHT_CAP_INSET=8
# The original right-cap bleed follows its measured canvas width, so padding
# that canvas cannot shorten the painted row. Only this original left-list
# bound needs 13 fewer pixels to meet the adjoining active row.
INACTIVE_LEFT_LIST_ORIGINAL='125; 55; 225; 431'
INACTIVE_LEFT_LIST_WINE='125; 55; 212; 431'
INACTIVE_MENU_OPACITY=.5
THUMBNAIL_FRAME=0x452533
# Original generic thumbnails, never provider/programme artwork. Their native
# title text is a separate firmware overlay and is not part of these images.
FALLBACK_TEXTURES={
    **{f'tivo_hd_image_default_tv_{w}x{h}_any.png':(w,h)
       for w,h in ((93,70),(119,89),(139,104),(167,125),(200,150),(267,200))},
    **{f'tivo_hd_image_default_movie_{w}x{h}_any.png':(w,h)
       for w,h in ((87,130),(83,125),(70,104),(133,200),(124,186),(100,150))},
    **{f'tivo_hd_image_default_folder_{w}x{h}_any.png':(w,h)
       for w,h in ((180,150),(167,125),(100,150))},
    **{f'tivo_hd_image_default_person_{w}x{h}_any.png':(w,h)
       for w,h in ((94,125),(78,104),(53,70),(150,200))},
    'tivo_hd_image_default_category_180x150_any.png':(180,150),
}
ASSET_ROOT=Path('tvlib/assets')
LOCALE_ROOT=Path('tvlib/locale')
IMAGE_ROOT='com/tivo/applib/ResAppLibImages/applib/images/'
SHORT_LIST_SEPARATOR=IMAGE_ROOT+'argon_image_divider_450x8_any.png'
VOD_BANNER_IMAGE=IMAGE_ROOT+'minos_image_vod_banner_1280x150.png'
STORE_ROOT='com/tivo/applib/screenthemes/ResScreenThemes/images/'
ENCORE_ROOT='com/tivo/encore/ResEncoreImages/encore/images/'
DISCOVERY_PREVIEW_TEXTURES={
    'argon_image_discovery_bar_panel_left_508x39_any.png':(508,39),
    'argon_image_discovery_bar_panel_mid_45x415_any.png':(45,415),
    'argon_image_discovery_bar_panel_right_727x43_any.png':(727,43),
}
ENCORE_DECORATIVE={
    'DISCOVERY_BAR_LINE_IMAGE':'beam',
    **{key:'discovery_preview' for key in (
        'DISCOVERY_BAR_PREVIEW_PANE_LEFT_IMAGE','DISCOVERY_BAR_PREVIEW_PANE_MID_IMAGE',
        'DISCOVERY_BAR_PREVIEW_PANE_RIGHT_IMAGE')},
    **{key:'video_frame' for key in (
        'VIDEO_WINDOW_TOP_LEFT_CORNER','VIDEO_WINDOW_TOP_RIGHT_CORNER',
        'VIDEO_WINDOW_BOTTOM_LEFT_CORNER','VIDEO_WINDOW_BOTTOM_RIGHT_CORNER',
        'VIDEO_WINDOW_TOP_EDGE','VIDEO_WINDOW_BOTTOM_EDGE','VIDEO_WINDOW_LEFT_EDGE','VIDEO_WINDOW_RIGHT_EDGE')},
    **{key:'discovery_card' for key in (
        'DISCOVERY_BAR_CELL_BACKGROUND_IMAGE_LEFT','DISCOVERY_BAR_CELL_BACKGROUND_IMAGE_MIDDLE',
        'DISCOVERY_BAR_CELL_BACKGROUND_IMAGE_RIGHT')},
    **{key:'selected' for key in (
        'DISCOVERY_BAR_HIGHLIGHTER_LEFT_CAP','DISCOVERY_BAR_HIGHLIGHTER_MIDDLE_CAP','DISCOVERY_BAR_HIGHLIGHTER_RIGHT_CAP',
        'HIGHLIGHTER_LEFT_CAP','HIGHLIGHTER_MIDDLE_CAP','HIGHLIGHTER_RIGHT_CAP')},
}
GHOST_TEXTURES=frozenset((
    'minos_hd_image_highlighter_ghost_part_left_any.png',
    'minos_hd_image_highlighter_ghost_part_middle_any.png',
    'minos_hd_image_highlighter_ghost_part_right_any.png',
    'argon_image_highlighter_ghost_part_left_20x50_any.png',
    'argon_image_highlighter_ghost_part_middle_1000x50_any.png',
    'argon_image_highlighter_ghost_part_right_20x50_any.png',
    'minos_image_keyboard_highlighter_ghost.png',
    'minos_image_highlighter_sorting_pill_ghost_74x50_any.png',
    'argon_image_highlighter_ghost_season_picker_group_120x42_any.png',
    'argon_image_highlighter_ghost_season_picker_group_md_91x42_any.png',
))
MENU_GHOST_TEXTURES=frozenset(name for name in GHOST_TEXTURES
    if name.startswith(('minos_hd_image_highlighter_ghost_part_',
                        'argon_image_highlighter_ghost_part_')))
INPUT_TEXTURES=frozenset((
    'argon_image_keyboard_input_bg_225x48_any.png',
    'argon_image_keyboard_input_bg_ext_265x48_any.png',
    'argon_image_keyboard_input_bg_765x48_any.png',
    'argon_image_keyboard_input_wide_805_805x48_any.png',
    'argon_image_input_104x93_any.png','argon_image_input_100x70_any.png',
    'argon_image_pin_input_100x140_any.png',
))
POPUP_TEXTURES={
    **{f'argon_image_panel_overlay_part_{part}_30x30_any.png':((30,30),edges) for part,edges in (
        ('top_left',('top','left')),('top_right',('top','right')),
        ('bottom_left',('bottom','left')),('bottom_right',('bottom','right')))},
    **{f'argon_image_panel_overlay_part_edge_{part}_{size}_any.png':(dimensions,(part,))
       for part,size,dimensions in (('top','1046x30',(1046,30)),('bottom','1046x30',(1046,30)),
                                    ('left','30x610',(30,610)),('right','30x610',(30,610)))},
    **{f'tivo_hd_image_panel_osd_part_{part}_any.png':(dimensions,edges) for part,dimensions,edges in (
        ('top_left',(25,32),('top','left')),('top_right',(25,32),('top','right')),
        ('bottom_left',(25,30),('bottom','left')),('bottom_right',(25,30),('bottom','right')),
        ('edge_top',(1000,32),('top',)),('edge_bottom',(1000,30),('bottom',)),
        ('edge_left',(25,700),('left',)),('edge_right',(25,700),('right',)))},
}
OPAQUE_MODAL_COLOURS=frozenset(('OVERLAY_MIDDLE_COLOR','ENCORE_COLOR_OVERLAY_CONTENTS_BACKGROUND',
    'COLOR_OVERLAY_BACKGROUND','COLOR_OVERLAY_SECONDARY_BACKGROUND','COLOR_OVERLAY_TITLE_BACKGROUND'))


def inactive_highlight(size,cap_side=None):
    """Native-size inactive row: full plum fill, warm one-pixel outline.

    RiVo's inactive selection is a vertically shaded rounded row. The stock
    ghost sprite's left/right alpha fade is deliberately not retained here.
    Caps meet the tiled middle without vertical seams or changed coordinates.
    The 720p right cap stops eight pixels before its unchanged canvas edge,
    meeting the adjoining active bar without moving either native widget.
    """
    from PIL import Image,ImageDraw
    width,height=size;scale=4;radius=min(8,height/5)
    painted_width=width-INACTIVE_RIGHT_CAP_INSET if cap_side=='right' and size==(20,50) else width
    masks=[]
    for inset in (0,1):
        mask=Image.new('L',(painted_width*scale,height*scale))
        left=right=0
        if cap_side=='left':right=radius+2
        elif cap_side=='right':left=radius+2
        elif width>=1000 or width<=2:left=right=radius+2
        ImageDraw.Draw(mask).rounded_rectangle(
            (int((-left+inset)*scale),inset*scale,
             int((painted_width+right-inset)*scale)-1,(height-inset)*scale-1),
            radius=(radius-inset)*scale,fill=255)
        native=Image.new('L',size)
        native.paste(mask.resize((painted_width,height),Image.Resampling.LANCZOS),(0,0))
        masks.append(native)
    outer,inner=masks;image=Image.new('RGBA',size);pixels=[]
    stops=((0,.20),(1/3,.30),(2/3,.05),(1,.10))
    for y in range(height):
        position=y/max(1,height-1)
        first,last=next((a,b) for a,b in zip(stops,stops[1:]) if a[0]<=position<=b[0])
        amount=first[1]+(last[1]-first[1])*(position-first[0])/(last[0]-first[0])
        fill=tuple(round(base+(255-base)*amount) for base in PANEL)
        for x in range(width):
            alpha=outer.getpixel((x,y));inside=inner.getpixel((x,y))
            edge=(alpha-inside)/alpha if alpha else 0
            colour=tuple(round(a+(b-a)*edge) for a,b in zip(fill,BORDER))
            pixels.append((*colour,alpha))
    image.putdata(pixels);return image


def inactive_menu_texture(original,name):
    """Translucent native HD menu pieces, with the original rounded cap.

    Keep the original image dimensions: native BarHighlighter's right bleed
    can follow its cap width, cancelling an extra transparent canvas inset.
    """
    from PIL import Image
    base=PurePosixPath(name).name
    if base not in MENU_GHOST_TEXTURES:raise ValueError('Unknown inactive menu piece')
    side=highlighter_cap_side(name)
    size=(1000,50) if 'middle' in base else (20,50)
    with Image.open(io.BytesIO(original)) as source:
        # Accept an already-prepared older session, but restore its original
        # twenty-pixel canvas. Fresh firmware always supplies the native size.
        allowed=(size,(33,50)) if side=='right' else (size,)
        if source.format!='PNG' or source.size not in allowed:raise ValueError('Unexpected inactive menu canvas')
    image=inactive_highlight(size,side)
    image.putalpha(image.getchannel('A').point(lambda value:round(value*INACTIVE_MENU_OPACITY)))
    output=io.BytesIO();image.save(output,format='PNG', compress_level=1);return output.getvalue()

# The colour table owns only decorative colours. Signal/status, remote-key,
# subtitle and recording colours must keep their meaning in either theme.
BLUE_PALETTE={
    0x000d1a:0x170a10,0x0b1826:0x170a10,0x081324:0x170a10,
    0x091a2a:0x30252f,0x203040:0x361925,0x132435:0x30252f,
    0x14324b:0x170a10,0x12355c:0x170a10,0x224c89:0x30252f,
    0x40beff:0xffffff,0x83c1e5:0x9d7e8c,0x7d9cb3:0x9f7b93,
    0x006699:0x670d0e,
}


def _colour(key,value):
    # DiscoveryBarPreviewLayerView's solid drawer fill has no COLOR suffix.
    # It must meet the three original preview sprites in the same palette.
    if not isinstance(value,str) or ('COLOR' not in key.upper() and key!='DISCOVERY_BAR_PREVIEW_BACKGROUND_TONGUE'):return value
    match=re.fullmatch(r'0x([0-9a-fA-F]{6}|[0-9a-fA-F]{8})(\s*(?://.*)?)',value)
    if not match:return value
    if any(word in key.upper() for word in ('BUTTON_COLOR','METACRITIC','WARNING','CONFLICT','PROGRESS_BAR','RECORD','SIGNAL')):
        return value
    raw=int(match[1],16);rgb=raw&0xffffff;replacement=BLUE_PALETTE.get(rgb)
    if key in OPAQUE_MODAL_COLOURS:
        # These are the panel fills. The distinct ENCORE overlay backdrop,
        # COLOR_OVERLAY_DIMMER and image dimmers keep their authored alpha.
        return ('0xff000000' if len(match[1])==8 else '0x000000')+match[2]
    # Browse's foreground is independent of Encore font-style FocusedColor.
    # Search paints matched title prefixes with its separate hover colour;
    # the general 0x006699 mapping would hide them in the red selected fill.
    if key in ('ENCORE_COLOR_FOCUSED_TEXT','COLOR_HIGHLIGHTED_TEXT','COLOR_FOCUSED_TEXT_STORE_FRONT_A',
               'KEYWORD_HIGHLIGHT_COLOR_HOVER',
               'COLOR_FOCUSED_TEXT_STORE_FRONT_DEFAULT') or (key.upper().endswith('FOCUSEDCOLOR') and rgb==0):
        replacement=0xffffff
    elif key in ('ENCORE_COLOR_DISCOVERY_TEXT','ENCORE_COLOR_DISCOVERY_REASON_TEXT',
                 'EncoreFontDiscoveryBar_Color','EncoreFontDiscoveryBarReason_Color'):
        replacement=DISCOVERY_CARD_TEXT
    elif key=='DISCOVERY_BAR_VIEW_CONTAINER_COLOR':replacement=0x0f0a0e
    elif 'CLOCK' in key.upper():replacement=0x9d7e8c
    elif key in ('COLOR_PRIMARY_TEXT','ENCORE_COLOR_NORMAL_TEXT') or (key.startswith('EncoreFont') and key.endswith('_Color') and rgb==0xebebeb):
        replacement=0xffffff
    elif key in ('ENCORE_COLOR_HIGHLIGHTED_ITEM','COLOR_HIGHLIGHT','COLOR_HIGHLIGHTED_ITEM_STORE_FRONT_DEFAULT','COLOR_HIGHLIGHTED_ITEM_STORE_FRONT_A'):
        replacement=0xec1c24
    elif key in ('COLOR_BACKGROUND','COLOR_GUIDE_BACKGROUND','COLOR_SEARCH_BACKGROUND'):
        replacement=0x1c0d13
    elif key in ('COLOR_IMAGE_PREVIEW_BACKGROUND','ENCORE_COLOR_PREVIEW_PANE_HEADER_BACKGROUND',
                 'PREVIEW_BACKGROUND_COLOR_STORE_FRONT_DEFAULT','PREVIEW_BACKGROUND_COLOR_STORE_FRONT_A'):
        # The native rounded preview header/frame surrounds programme art.
        # Discovery cards have their own resources and keep their own border.
        replacement=THUMBNAIL_FRAME
    elif key in ('COLOR_GUIDE_PROGRAM_CELL','COLOR_GUIDE_PROGRAM_CELL_PAST',
                 'COLOR_GUIDE_CHANNEL_CELL','COLOR_GUIDE_TIME_CELL','COLOR_OVERLAY_SECONDARY_BACKGROUND'):
        replacement=0x170a10
    elif key in ('COLOR_INFO_BANNER_BACKGROUND','COLOR_TRICKPLAY_BACKGROUND','COLOR_OSD_BACKGROUND',
                 'COLOR_OVERLAY_BACKGROUND','COLOR_VIDEO_PANEL_BACKGROUND','COLOR_ONE_LINE_GUIDE_HEADER_BACKGROUND'):
        replacement=0x30252f
    if replacement is None:return value
    alpha=(raw&0xff000000) if len(match[1])==8 else 0
    return '0x'+format(alpha|replacement,'08x' if len(match[1])==8 else '06x')+match[2]


def rewrite_locale(original,resource_name=None):
    mapping=load(original)
    changed=False
    for key,entry in mapping.items():
        replacement=_colour(key,entry.value)
        if (resource_name=='com.tivo.applib.templates.ResLayouts.val' and
            key=='NARROW_LEFT_LEFTPANE_LIST_AREA' and entry.kind==8 and
            entry.value==INACTIVE_LEFT_LIST_ORIGINAL):
            replacement=INACTIVE_LEFT_LIST_WINE
        elif key=='DISCOVERY_BAR_FORMAT' and entry.value in ('DiscoveryBarBackgroundImagesHorizontalLine',
                                                         'DiscoveryBarColorComponentFillNoHorizontalLine'):
            # Its image factory owns the individual card outlines. The
            # separate shadow/line controls below suppress decorative beams.
            replacement='DiscoveryBarBackgroundImagesHorizontalLine'
        elif key=='DISCOVERY_BAR_SHADOW_EFFECT' and entry.value in ('TRUE','FALSE'):
            replacement='FALSE'
        elif entry.kind in (4,5) and isinstance(entry.value,str):
            # Restore the ineffective older cap padding in both startup
            # arrays and scalar aliases when updating an existing session.
            values=entry.value.split(';') if entry.kind==5 else [entry.value]
            for index,value in enumerate(values):
                name,separator,dimensions=value.rpartition('@')
                if (separator and dimensions=='33,50' and
                    PurePosixPath(name).name in MENU_GHOST_TEXTURES and
                    highlighter_cap_side(name)=='right'):
                    values[index]=name+'@20,50'
            replacement=';'.join(values) if entry.kind==5 else values[0]
        if replacement!=entry.value:entry.value=replacement;changed=True
    if not changed:return original
    result=dump(mapping)
    verified=load(result)
    # A few original keyboard strings encode unreserved '~' as %7E. Haxe's
    # URL decoder accepts both forms; verify their values, not escape spelling.
    if list(mapping)!=list(verified) or any((item.kind,item.value)!=(verified[key].kind,verified[key].value)
                                           for key,item in mapping.items()):
        raise ValueError('Theme locale changed unrelated value semantics')
    return result


def transform_image(original,role,cap_side=None):
    """Return same-sized native sprites; preserve every transparent cutout.

    Named active-panel fill/stroke opacity follows the reference's solid
    panel and border. Other roles retain the original alpha byte-for-byte.
    """
    from PIL import Image,ImageFilter
    if role not in ('background','panel','active_panel','modal_frame','input','discovery_card','discovery_preview','selected','ghost','beam','video_frame','list_separator'):raise ValueError('Unknown theme texture role')
    if cap_side not in (None,'left','right','both'):raise ValueError('Unknown highlighter cap side')
    with Image.open(io.BytesIO(original)) as source:
        width,height=source.size
        if source.format!='PNG' or not 0<width<=4096 or not 0<height<=2160 or width*height>4096*2160:
            raise ValueError('Unexpected firmware UI texture')
        image=source.convert('RGBA')
    alpha=image.getchannel('A')
    if role=='list_separator':
        if (width,height)!=(450,8):raise ValueError('Unrecognized native short list separator')
        # ResWidgets.LIST_DOTTED_SEPARATOR is the short (type0) line above
        # Apps' first focused row. Its authored row3 is blue RGB51/153/255;
        # row2 is a dark shadow. Retain the exact alpha ramp and both rows.
        result=Image.new('RGBA',(width,height))
        result.putdata([(*( (0,0,0) if max(r,g,b)<64 else (255,255,255)),a) for r,g,b,a in image.getdata()])
    elif role=='discovery_preview':
        if (width,height) not in DISCOVERY_PREVIEW_TEXTURES.values():
            raise ValueError('Unrecognized native discovery preview frame')
        # These three authored pieces carry the drawer's blue inner edge and
        # raised silver shine. A flat Wine palette removes that decoration
        # while keeping every native corner, cutout and shadow alpha exact.
        result=Image.new('RGBA',(width,height),(*PANEL,255))
    elif role=='discovery_card':
        # Keep the original three-piece rounded frame. The reference uses a
        # neutral grey outline over a nearly black card, without the blue
        # side-cap flare. Programme art/text remain separate native widgets.
        if (width,height) not in ((4,158),(180,158)):
            raise ValueError('Unrecognized native discovery card frame')
        if width==4:
            straight=[image.getpixel((x,20)) for x in range(width)]
            for y in range(76,83):
                for x,pixel in enumerate(straight):image.putpixel((x,y),pixel)
        pixels=[]
        for r,g,b,a in image.getdata():
            colour=DISCOVERY_CARD_BACKGROUND if width==180 and (r,g,b,a)==(13,25,35,255) else DISCOVERY_CARD_BORDER
            pixels.append((*colour,a))
        result=Image.new('RGBA',(width,height));result.putdata(pixels)
        alpha=result.getchannel('A')
    elif role=='background':
        radius=math.hypot(width/2,height/2) or 1
        pixels=[]
        for y in range(height):
            for x in range(width):
                position=math.hypot(x-(width-1)/2,y-(height-1)/2)/radius
                amount=max(0,min(1,(position-.30)/.40))
                pixels.append(tuple(round(a+(b-a)*amount) for a,b in zip(CENTRE,EDGE)))
        result=Image.new('RGB',(width,height));result.putdata(pixels);result=result.convert('RGBA')
    elif role=='selected':
        # MinFilter clamps sprite boundaries: adjoining left/middle/right caps
        # have no invented vertical seams. The native alpha keeps rounded caps.
        eroded=alpha.filter(ImageFilter.MinFilter(5));pixels=[]
        for index,(r,g,b,a) in enumerate(image.getdata()):
            x,y=index%width,index//width
            # MinFilter clamps at the bitmap edge: an opaque outer cap side
            # otherwise loses its red outline between the rounded corners.
            outer=(cap_side in ('left','both') and x<2 or cap_side in ('right','both') and x>=width-2)
            edge=(a>0 and (outer or y<2 or y>=height-2 or eroded.getpixel((x,y))<max(0,a-40)))
            pixels.append((*SELECTED_BORDER,a) if edge else (*SELECTION,a))
        result=Image.new('RGBA',(width,height));result.putdata(pixels)
    elif role=='beam':
        # Wine Red Home has no decorative discovery-bar line.
        result=Image.new('RGBA',(width,height),(0,0,0,0))
        alpha=result.getchannel('A')
    elif role=='ghost' and (width,height) in ((20,50),(1000,50),(48,40),(74,50),(91,42),(120,42),
                                             (24,39),(1,39),(1,50),(10,50)):
        result=inactive_highlight((width,height),cap_side);alpha=result.getchannel('A')
    elif role in ('video_frame','ghost'):
        pixels=[];frame_alpha=[]
        for r,g,b,a in image.getdata():
            if role=='ghost':colour=(255,255,255)
            else:
                # Keep the authored bright outline separate from its halo
                # and opaque black inner edge. Flattening all three to the
                # same grey makes the outline disappear into the glow.
                if a==255 and max(r,g,b)==0:colour=(0,0,0)
                else:
                    colour=VIDEO_FRAME
                    if max(r,g,b)<70:a=round(a*.35)
            pixels.append((*colour,a))
            frame_alpha.append(a)
        result=Image.new('RGBA',(width,height));result.putdata(pixels)
        if role=='video_frame':alpha.putdata(frame_alpha)
    else:
        pixels=[];panel_alpha=[]
        for r,g,b,a in image.getdata():
            luminance=(r*299+g*587+b*114)/1000
            amount=max(0,min(1,(luminance-12)/223))
            colour=tuple(round(v+(w-v)*amount) for v,w in zip(PANEL,BORDER))
            if role in ('modal_frame','input'):
                # Native caps already contain a separate dark translucent
                # interior and bright edge. Keep authored alpha/geometry;
                # the body is black rather than an opaque purple rectangle.
                colour=tuple(round(c*amount) for c in BORDER)
            elif role=='active_panel':
                # The native centre is a translucent RGB12 fill drawn by the
                # widget itself. Its cap pixels must keep that same fill and
                # coverage. Only the border fades towards the Wine outline;
                # never turn just the bitmap's rectangular fill opaque.
                if luminance<=12:colour=(r,g,b)
                else:
                    colour=tuple(round(12+(edge-12)*amount) for edge in BORDER)
                    a=min(255,round(a*(1+(255/91-1)*amount)))
            pixels.append((*colour,a))
            panel_alpha.append(a)
        result=Image.new('RGBA',(width,height));result.putdata(pixels)
        if role=='active_panel':alpha.putdata(panel_alpha)
    # Background textures may contain transparent safe-area edges as well.
    result.putalpha(alpha)
    output=io.BytesIO();result.save(output,format='PNG', compress_level=1);return output.getvalue()


def popup_frame_texture(original,name):
    from appearance_sd import modal_frame_texture
    size,edges=POPUP_TEXTURES[PurePosixPath(name).name]
    return modal_frame_texture(original,size,edges)


def fallback_texture(original,name):
    """Recolour only the authored blue generic-preview palette to Wine red."""
    from PIL import Image
    expected=FALLBACK_TEXTURES[PurePosixPath(name).name]
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.size!=expected:
            raise ValueError('Unrecognized native fallback thumbnail')
        image=source.convert('RGBA')
    pixels=[]
    for r,g,b,a in image.getdata():
        if a and b>r+4 and b>=g:
            # Keep each pixel's original maximum/minimum and coverage; only
            # its blue hue changes to the existing dark-red selection hue.
            # Black shadows, neutral details and any lettering stay exact.
            colour=(b,r,round(r+(b-r)*(SELECTION[2]-SELECTION[1])/
                              (SELECTION[0]-SELECTION[1])))
            pixels.append((*colour,a))
        else:pixels.append((r,g,b,a))
    image.putdata(pixels);output=io.BytesIO();image.save(output,format='PNG', compress_level=1)
    return output.getvalue()


def miniplayer_line_strength(distance):
    """One fine muted line with a short soft halo, separate from the video."""
    return min(1,.75*max(0,1-abs(distance))+.20*math.exp(-distance*distance/12.5))


def miniplayer_outline_distance(x,y,left,bottom):
    """Shared lower-left outline arc, tangent to the native straight slices.

    Only this decorative outline rounds. The firmware's video aperture
    remains rectangular, with no replacement Graphics mask.
    """
    cx,cy=left+MINIPLAYER_OUTLINE_RADIUS,bottom-MINIPLAYER_OUTLINE_RADIUS
    return math.hypot(x-cx,y-cy)-MINIPLAYER_OUTLINE_RADIUS if x<cx and y>cy else left-x if x<cx else y-bottom


def video_frame_texture(original,name):
    """Keep the outer line/shadow and clear the measured inner black rim.

    The square native video-aperture adapter fills that exact rim space;
    removing decorative alpha alone must not leave an unfilled black gap.
    """
    from PIL import Image
    fixed={
        'tivo_hd_image_video_window_part_edge_top_any.png':((369,1),'black'),
        'tivo_hd_image_video_window_part_edge_right_any.png':((1,208),'black'),
        'tivo_hd_image_video_window_part_corner_top_right_any.png':((1,1),'black'),
        'tivo_hd_image_video_window_part_corner_top_left_any.png':((18,1),'top_left'),
        'tivo_hd_image_video_window_part_corner_bottom_right_any.png':((1,20),'bottom_right'),
        'argon_image_video_window_part_edge_left_18x208_any.png':((18,208),'left'),
        'argon_image_video_window_part_edge_bottom_388x20_any.png':((388,20),'bottom'),
        'argon_image_video_window_part_corner_bottom_left_18x20_any.png':((18,20),'bottom_left'),
    }
    pin=fixed.get(PurePosixPath(name).name)
    if pin is None:return transform_image(original,'video_frame')
    size,part=pin
    with Image.open(io.BytesIO(original)) as source:
        if source.format!='PNG' or source.size!=size:raise ValueError('Unrecognized native video frame slice')
        image=source.convert('RGBA')
    if part in ('black','top_left','bottom_right'):
        if set(image.getdata())!={(0,0,0,255)}:raise ValueError('Unrecognized native video frame boundary')
        # Only the pixels directly adjoining the video become transparent.
        # The rest of each corner is authored shadow, retained at20percent.
        for y in range(image.height):
            for x in range(image.width):
                rim=part=='black' or part=='top_left' and x==image.width-1 or part=='bottom_right' and y==0
                image.putpixel((x,y),(0,0,0,0 if rim else round(255*MINIPLAYER_SHADOW_OPACITY)))
        output=io.BytesIO();image.save(output,format='PNG', compress_level=1);return output.getvalue()
    pixels=[]
    for index,(r,g,b,a) in enumerate(image.getdata()):
        x,y=index%image.width,index//image.width
        if part=='left':distance=miniplayer_outline_distance(x,y-208,4,13)
        elif part=='bottom':distance=miniplayer_outline_distance(x+18,y,4,13)
        else:distance=miniplayer_outline_distance(x,y,4,13)
        # The enlarged native square aperture fills the removed inner rim.
        # The separate authored shadow keeps one fifth of its opacity.
        boundary=(part=='left' and x==image.width-1 or part=='bottom' and y==0 or
                  part=='bottom_left' and x==image.width-1 and y==0)
        if boundary and (r,g,b,a)==(0,0,0,255):pixels.append((0,0,0,0));continue
        line=miniplayer_line_strength(distance)
        shadow=round(a*MINIPLAYER_SHADOW_OPACITY)/255 if max(r,g,b)<70 else 0
        coverage=line+shadow*(1-line)
        alpha=round(coverage*255)
        colour=tuple(round(c*line/coverage) for c in MINIPLAYER_STROKE) if alpha else (0,0,0)
        pixels.append((*colour,alpha))
    image.putdata(pixels)
    out=io.BytesIO();image.save(out,format='PNG', compress_level=1);return out.getvalue()


def asset_role(key,value):
    """Only the original explicitly named decorative assets are eligible."""
    if not isinstance(value,str) or '@' not in value:return None
    name=value.split('@',1)[0]
    if name==SHORT_LIST_SEPARATOR:
        return 'list_separator' if key.upper() in ('ENCORE_LIST_DOTTED_SEPARATOR','LIST_DOTTED_SEPARATOR') and value.rpartition('@')[2]=='450,8' else None
    # The original provider/action page replaces Discovery with its own
    # top banner. It is a separate blue texture, not the main background.
    if name==VOD_BANNER_IMAGE:
        return 'background' if (key.upper() in ('VOD_BANNER_IMAGE','ENCORE_VOD_BANNER_IMAGE')
            and value.rpartition('@')[2]=='1280,150') else None
    if name.startswith(ENCORE_ROOT) and PurePosixPath(name).suffix=='.png':
        if any(part in ('..','.') for part in PurePosixPath(name).parts):raise ValueError('Unsafe theme texture path')
        role=ENCORE_DECORATIVE.get(key.upper())
        if role=='discovery_preview' and PurePosixPath(name).name not in DISCOVERY_PREVIEW_TEXTURES:return None
        return role
    if not name.startswith((IMAGE_ROOT,STORE_ROOT)) or PurePosixPath(name).suffix!='.png':return None
    if any(part in ('..','.') for part in PurePosixPath(name).parts):raise ValueError('Unsafe theme texture path')
    upper=key.upper()
    if name.startswith(IMAGE_ROOT) and PurePosixPath(name).name in FALLBACK_TEXTURES:return 'fallback'
    if any(word in upper for word in ('BRANDING','LOGO','ICON','FONT','ARTWORK','POSTER_ART')):return None
    if name.startswith(IMAGE_ROOT) and PurePosixPath(name).name in INPUT_TEXTURES:return 'input'
    if name.startswith(IMAGE_ROOT) and PurePosixPath(name).name in POPUP_TEXTURES:
        return 'modal_frame'
    if name.startswith(IMAGE_ROOT+'tivo_hd_image_panel_part_'):return 'active_panel'
    if upper in ('BACKGROUND_IMAGE','ENCORE_BACKGROUND_IMAGE','BACKGROUND_IMAGE_STORE_FRONT_A','BACKGROUND_IMAGE_STORE_FRONT_DEFAULT'):
        return 'background'
    if 'GHOST' in upper and 'HIGHLIGHTER' in upper:
        return 'ghost' if PurePosixPath(name).name in GHOST_TEXTURES else None
    if 'HIGHLIGHTER' in upper and 'ARROW' not in upper:return 'selected'
    if any(word in upper for word in ('PANEL_PART','PREVIEW_BACKGROUND','PREVIEW_PANE_','GRID_CELL_BACKGROUND','PERSON_IMAGE_BACKGROUND')):
        return 'panel'
    return None


def highlighter_cap_side(name):
    """Native caps expose one side; the standalone keyboard key exposes both."""
    base=PurePosixPath(name).name
    if base=='minos_hd_image_keyboard_highlighter_any.png':return 'both'
    for side in ('left','right'):
        if 'part_'+side in base or re.search(r'_'+side+r'(?:_\d+x\d+)?(?:_any)?\.png$',base):return side
    return None


def embedded_alternates(mapping):
    """Use the firmware's Virgin/Sky nine-slice shapes when dimensions agree.

    Its existing palette is blue/gold, so these are geometric sources for
    Wine Red, not a claim that a complete Wine Red skin was in the image.
    Branding and full backgrounds are deliberately excluded.
    """
    result={}
    for key,entry in mapping.items():
        if not key.endswith('_STORE_FRONT_DEFAULT'):continue
        other=mapping.get(key.removesuffix('_DEFAULT')+'_A')
        role=asset_role(key,entry.value)
        if not other or role not in ('panel','selected','ghost') or asset_role(key,other.value)!=role:continue
        if not other.value.startswith(STORE_ROOT+'virgin_sky_'):continue
        result[entry.value.split('@',1)[0]]=other.value.split('@',1)[0]
    return result


def prepare(session,firmware,overlays=(),config=None):
    from appearance import resolve
    if resolve(config)['theme']!='wine_red':return []
    session,firmware=Path(session),Path(firmware)
    staged={guest:Path(path) for path,guest in overlays}
    output=session/'appearance-wine';output.mkdir(exist_ok=True)
    binds=[];assets={};alternates={}
    for locale in LOCALES:
        for source in sorted((firmware/LOCALE_ROOT/locale).glob('*.val')):
            relative=source.relative_to(firmware);guest='/'+relative.as_posix()
            original=staged.get(guest,source).read_bytes()
            # Every original locale file in this firmware uses ValFileValue.
            # A different firmware resource is not a palette candidate.
            try:mapping=load(original)
            except (ValueError,IndexError,KeyError,UnicodeError):continue
            rewritten=rewrite_locale(original,source.name)
            if rewritten!=original:
                target=output/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(rewritten)
                binds.append((target,guest))
            if source.name in ('com.tivo.applib.ResAppLibImages.val','com.tivo.applib.sharedassets.ResCommon.val',
                               'com.tivo.applib.screenthemes.ResScreenThemes.val','com.tivo.applib.sharedassets.ResSkin.val',
                               'com.tivo.encore.ResEncoreImages.val','com.tivo.encore.layers.ResLayers.val',
                               'com.tivo.encore.discovery.ResDiscovery.val'):
                alternates.update(embedded_alternates(mapping))
                for key,entry in mapping.items():
                    role=asset_role(key,entry.value)
                    if role:assets[entry.value.split('@',1)[0]]=role
    for name,role in sorted(assets.items()):
        relative=ASSET_ROOT/Path(name);source=firmware/relative
        if not source.is_file():continue
        target=output/relative;target.parent.mkdir(parents=True,exist_ok=True)
        raw=staged.get('/'+relative.as_posix(),source).read_bytes()
        alternate=alternates.get(name)
        if alternate and (firmware/ASSET_ROOT/alternate).is_file():
            from PIL import Image
            candidate=(firmware/ASSET_ROOT/alternate).read_bytes()
            with Image.open(io.BytesIO(raw)) as normal,Image.open(io.BytesIO(candidate)) as embedded:
                if normal.size==embedded.size:
                    # Alternate palette detail must not replace the original
                    # renderer's cutout/clip mask, even at identical sizes.
                    coloured=embedded.convert('RGBA');coloured.putalpha(normal.convert('RGBA').getchannel('A'))
                    buffer=io.BytesIO();coloured.save(buffer,format='PNG', compress_level=1);raw=buffer.getvalue()
        if role=='ghost' and PurePosixPath(name).name in MENU_GHOST_TEXTURES:rewritten=inactive_menu_texture(raw,name)
        elif role=='modal_frame':rewritten=popup_frame_texture(raw,name)
        elif role=='fallback':rewritten=fallback_texture(raw,name)
        elif role=='video_frame':rewritten=video_frame_texture(raw,name)
        else:rewritten=transform_image(raw,role,highlighter_cap_side(name) if role in ('selected','ghost') else None)
        target.write_bytes(rewritten)
        binds.append((target,'/'+relative.as_posix()))
    from appearance_sd import prepare as prepare_sd
    binds.extend(prepare_sd(session,firmware,(*overlays,*binds)))
    from appearance_icons import prepare as prepare_icons
    binds.extend(prepare_icons(session,firmware,overlays=(*overlays,*binds),config=config))
    from appearance_branding import prepare as prepare_branding
    binds.extend(prepare_branding(session,firmware,overlays=(*overlays,*binds)))
    # Composition is ordered above; each guest target is mounted exactly once
    # using its final prepared version (not multiple ambiguous bind layers).
    return list({guest:(path,guest) for path,guest in binds}.values())
