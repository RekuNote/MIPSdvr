"""Readable episode labels without changing provider IDs or stored metadata."""
import re
from pathlib import Path

ONEPASS_DATE_SEASON_KEY='MYSHOWS_ONEPASS_DATE_SEASON_BOUNDS'
ONEPASS_DATE_SEASON_ORIGINAL='660; 6; 10; 40'
ONEPASS_DATE_SEASON_READABLE='560; 6; 108; 40'


def prepare_resources(session,firmware,overlays=()):
    """Give the original OnePass date-row episode label its unused column.

    The native resource leaves only10px for a 24px-font S/E label, causing
    one-character wrapping. Keep its native text component/formatter and
    title/day/date positions; use the existing gap between title and day.
    Session copies apply in either theme; source resources remain read-only.
    """
    from central_menu_resources import LOCALES,load,dump
    session,firmware=Path(session),Path(firmware)
    staged={guest:Path(path) for path,guest in overlays};binds=[]
    for locale in LOCALES:
        relative=Path('tvlib/locale')/locale/'com.tivo.applib.widgets.ResButtons.val'
        guest='/'+relative.as_posix();source=staged.get(guest,firmware/relative)
        if not source.is_file():continue
        original=source.read_bytes();mapping=load(original)
        if dump(mapping)!=original:raise ValueError('Unknown original button locale encoding')
        entry=mapping.get(ONEPASS_DATE_SEASON_KEY)
        if entry is None or entry.value!=ONEPASS_DATE_SEASON_ORIGINAL:
            raise ValueError('Unknown original OnePass date-row label bounds')
        entry.value=ONEPASS_DATE_SEASON_READABLE
        rewritten=dump(mapping);verified=load(rewritten)
        if any((value.kind,value.value)!=(verified[key].kind,verified[key].value)
               for key,value in mapping.items()):raise ValueError('Unrelated button locale value changed')
        target=session/'episode-labels'/relative;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(rewritten);binds.append((target,guest))
    return binds

NUMBER=re.compile(r'(?i)(?:^|[ ._\-])s-?\d{1,3}e\d{1,4}(?:e\d{1,4})?(?=$|[ ._\-])')
EXTENSION=re.compile(r'(?i)\.(?:mkv|mp4|m4v|avi|ts|m2ts|mov|webm|mpg|mpeg)$')
TECH=re.compile(r'(?i)[ ._\-]+(?:\d{3,4}[pi]|web[ ._\-]?dl|webrip|bluray|hdtv|dvdrip|h[ .]?26[45]|x26[45]|hevc|aac|ac3|ddp\d?|dts)(?=[ ._\-]|$)')

def episode_title(item):
    name=str(item.get('Name') or '').strip()
    match=NUMBER.search(name)
    if not match:return name
    title=EXTENSION.sub('',name[match.end():]).strip(' ._-')
    title=TECH.split(title,maxsplit=1)[0]
    title=' '.join(re.sub(r'[._]+',' ',title).split()).strip(' -')
    if title:return title
    number=item.get('IndexNumber')
    return 'Episode '+str(number) if type(number) is int and number>=0 else 'Episode'
