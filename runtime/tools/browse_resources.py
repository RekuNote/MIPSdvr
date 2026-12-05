"""Select the Premiere's existing captioned three-column Browse in session copies."""
from pathlib import Path
from central_menu_resources import LOCALES,Value,load,dump
KEY='ALLOW_THREE_COLUMN_FOR_POSTER_BROWSE_MIXED'
LOOK='GRID_CELL_LOOK'
CAPTION_LOOK='GRID_CELL_LOOK_POSTER_TITLE'
POSTER_LOOK='GRID_CELL_LOOK_FULL_POSTER'
CARD_BOUNDS={
    'MIDDLE_GRID_CELL_MOVIE_IMAGE_BOUNDS':('48; 13; 87; 130','8; 8; 167; 125'),
    'MIDDLE_GRID_CELL_TV_IMAGE_BOUNDS':('32; 13; 119; 89','8; 8; 167; 125'),
    'MIDDLE_GRID_CELL_MOVIE_TEXT_BOUNDS':('9; 145; 164; 33','8; 138; 166; 36'),
    'MIDDLE_GRID_CELL_TV_TEXT_BOUNDS':('9; 117; 164; 60','8; 138; 166; 36')}
RELATIVE='tvlib/locale/{}/com.tivo.encore.browse.ResBrowse.val'

def rewrite(original):
    values=load(original)
    if dump(values)!=original:raise ValueError('Browse locale does not round-trip')
    flag=values.get(KEY)
    if not isinstance(flag,Value) or flag.kind!=0 or flag.value not in ('false','true'):
        raise ValueError('Unrecognized original Browse layout resource')
    look,caption,poster=(values.get(key) for key in (LOOK,CAPTION_LOOK,POSTER_LOOK))
    if (any(not isinstance(value,Value) or value.kind!=6 for value in (look,caption,poster))
            or caption.value!='0' or poster.value!='1' or look.value not in (caption.value,poster.value)):
        raise ValueError('Unrecognized original Browse card styles')
    flag.value='true'
    look.value=caption.value
    for key,(original,target) in CARD_BOUNDS.items():
        bounds=values.get(key)
        if not isinstance(bounds,Value) or bounds.kind!=8 or bounds.value not in (original,target):
            raise ValueError('Unrecognized original Browse card bounds')
        bounds.value=target
    return dump(values)

def prepare(session,firmware):
    bindings=[]
    for locale in LOCALES:
        relative=RELATIVE.format(locale);source=Path(firmware)/relative
        if not source.is_file():continue
        target=Path(session)/('browse-'+locale+'.val')
        target.write_bytes(rewrite(source.read_bytes()));target.chmod(0o644)
        bindings.append((target,'/'+relative))
    return bindings
