"""Derived channel genres for the original UK Guide channel surfer.

These are the original Premiere serviceTheme IDs, confirmed from the native
GetStringForChannelGenre/PresentationDocument resource bindings. This module
never writes a firmware database, channel number, tune route or user flag.
HD and Favourites retain their original native selection paths.
"""
import os
from pathlib import Path
import re
import tempfile
import unicodedata
import uuid

CATEGORIES = {'kids':5,'lifestyle':6,'movies':7,'music':8,'news':9,'sport':10,'documentaries':18}
OTHERS = 0
LIMIT = 10000
HEADER = 'OPENTE3_CHANNEL_CATEGORIES\t1\n'
RELATIVE = Path('run/opente3-channel-categories.tsv')

METADATA = (
    ('movies',r'\b(?:movies?|films?|cinema)\b'),
    ('sport',r'\b(?:sports?|football|cricket|rugby|motorsport|racing|tennis|golf|basketball|baseball|hockey|wrestling|boxing)\b'),
    ('kids',r'\b(?:kids?|children|childrens|cartoons?|preschool)\b'),
    ('music',r'\b(?:music|musical|concerts?)\b'),
    ('news',r'\b(?:news|current affairs|business news)\b'),
    ('lifestyle',r'\b(?:lifestyle|cooking|food|gardening|home improvement|travel)\b'),
    ('documentaries',r'\b(?:documentar(?:y|ies)|history|science|nature|wildlife|factual)\b'),
)
NETWORKS = (
    ('movies',r'\b(?:sky cinema|film ?4|talking pictures|great movies|movies? (?:greats|classic|hits)|pluto (?:tv )?(?:movies|cinema))\b'),
    ('sport',r'\b(?:sports?|espn\d*|eurosport\d*|racing (?:tv|uk)|golf channel|motorsport|dazn|f1 tv)\b'),
    ('kids',r'\b(?:cartoon network|boomerang|cbeebies|cbbc|nick(?:elodeon|toons|jr)?|nick jr|baby tv|tiny pop|pop max|citv|pbs kids|disney (?:channel|xd|junior))\b'),
    ('music',r'\b(?:mtv\d*|vh1|vevo|4music|kiss|kerrang|magic (?:tv|music)|now (?:70s|80s|90s|music)|clubland|trace (?:hits|vault|urban)|box hits)\b'),
    ('news',r'\b(?:bbc news|sky news|cnn|msnbc|cnbc|bloomberg|gb news|talktv|euronews|al jazeera|france ?24|newsmax|fox news)\b'),
    ('lifestyle',r'\b(?:hgtv|food network|good food|home and health|dabl|travel channel|cooking channel)\b'),
    ('documentaries',r'\b(?:discovery|national geographic|nat geo|animal planet|bbc (?:earth|history)|history (?:channel|hd)|sky (?:documentaries|nature|history)|pbs america|smithsonian)\b'),
)


def _text(value):
    if not isinstance(value,str):return ''
    value=unicodedata.normalize('NFKC',value).casefold().replace("'",'')
    return re.sub(r'[^\w]+',' ',value).strip()


def category_genre(channel):
    """Prefer channel-level provider tags; never infer from a current show."""
    for field in ('Genres','Tags','GroupTitle','ChannelGroup'):
        values=channel.get(field)
        if isinstance(values,str):values=[values]
        if not isinstance(values,(list,tuple)):continue
        text=' '.join(_text(value) for value in values[:64])
        for key,pattern in METADATA:
            if re.search(pattern,text):return CATEGORIES[key]
    text=_text(channel.get('Name'))
    for key,pattern in NETWORKS:
        if re.search(pattern,text):return CATEGORIES[key]
    return OTHERS


def attach(entries,channels):
    """Add presentation metadata without reallocating or changing identities."""
    metadata={uuid.UUID(channel['Id']).hex:channel for channel in channels}
    return [{**entry,'category_genre':category_genre(metadata[uuid.UUID(entry['id']).hex])}
            for entry in entries]


def serialize(entries):
    if not isinstance(entries,(list,tuple)) or len(entries)>LIMIT:
        raise ValueError('Channel category inventory exceeds its bound')
    rows=[];numbers=set();identities=set()
    allowed={OTHERS,*CATEGORIES.values()}
    for entry in entries:
        number=entry.get('number');genre=entry.get('category_genre',OTHERS)
        if (not isinstance(number,(list,tuple)) or len(number)!=2 or
                any(type(part) is not int for part in number) or
                not 1<=number[0]<=65535 or not 0<=number[1]<=32767 or
                type(genre) is not int or genre not in allowed):
            raise ValueError('Invalid original channel category')
        identity=uuid.UUID(entry['id']).hex;number=tuple(number)
        if number in numbers or identity in identities:
            raise ValueError('Repeated original channel category identity')
        numbers.add(number);identities.add(identity)
        rows.append((*number,genre,identity))
    return HEADER+''.join(f'{major}\t{minor}\t{genre}\t{identity}\n'
                          for major,minor,genre,identity in sorted(rows))


def prepare(session,entries):
    """Publish a data-only sidecar in the session's shared native /run."""
    text=serialize(entries);target=Path(session)/RELATIVE
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.is_file() and not target.is_symlink() and target.read_text()==text:return target
    fd,name=tempfile.mkstemp(prefix=target.name+'.',suffix='.tmp',dir=target.parent)
    temporary=Path(name)
    try:
        with os.fdopen(fd,'w',encoding='ascii',newline='\n') as output:
            output.write(text);output.flush();os.fsync(output.fileno())
        temporary.chmod(0o644);temporary.replace(target)
    finally:temporary.unlink(missing_ok=True)
    return target


def publish_current(entries):
    """Refresh only the current validated native session's shared sidecar."""
    import json
    folder=os.environ.get('OPENTE3_TRANSLATION_DATA')
    if not folder:return None
    root=Path(folder).resolve()
    try:
        identity=json.loads((root/'viewer-session.json').read_text())['session_id']
        if not isinstance(identity,str) or Path(identity).name!=identity:return None
        sessions=(root/'linuxfs/sessions').resolve(strict=True)
        session=(sessions/identity).resolve(strict=True)
        if session.parent!=sessions:return None
    except (OSError,ValueError,KeyError,TypeError):return None
    return prepare(session,entries)

