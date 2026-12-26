"""Derived channel genres for the original UK Guide channel surfer.

These are the original Premiere serviceTheme IDs, confirmed from the native
GetStringForChannelGenre/PresentationDocument resource bindings. This module
never writes a firmware database, channel number, tune route or user flag.
HD and Favourites retain their original native selection paths.
"""
from collections import defaultdict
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
    ('lifestyle',r'\b(?:lifestyle|cooking|food|gardening|home improvement|travel|shopping)\b'),
    ('documentaries',r'\b(?:documentar(?:y|ies)|history|science|nature|wildlife|factual)\b'),
)
NETWORKS = (
    ('movies',r'\b(?:sky cinema|film ?4|talking pictures|great movies|movies? (?:greats|classic|hits)|pluto (?:tv )?(?:movies|cinema|comedy movies|cult films|family movie club)|mytime movie network|moviesphere|british screen classics|curzon)\b'),
    ('sport',r'\b(?:sports?|espn\d*|eurosport\d*|racing (?:tv|uk)|golf channel|motorsport|dazn|f1 tv|fifa|pga tour|rugby pass|talksport|snooker)\b'),
    ('kids',r'\b(?:cartoon network|cartoonito|boomerang|cbeebies|cbbc|nick(?:elodeon|toons|jr)?|nick jr|baby tv|tiny pop|pop max|citv|pbs kids|disney (?:channel|xd|junior)|moonbug|pluto tv (?:kids|retro toons)|teletubbies)\b|^pop(?:$| (?:uk|pluto|hd)\b)'),
    ('music',r"\b(?:mtv\d*|vh1|vevo|4music|kiss|kerrang|magic (?:tv|music)|now (?:70s|80s|90s|music|rock)|thats (?:60s|70s|80s|90s|rock)|clubland|trace (?:hits|vault|urban)|box hits)\b"),
    ('news',r'\b(?:bbc news|sky news|cnn|msnbc|cnbc|bloomberg|gb news|talktv|euronews|al jazeera|france ?24|newsmax|fox news)\b'),
    ('lifestyle',r'\b(?:hgtv|food network|good food|home and health|dabl|travel channel|cooking channel|qvc|foodxp|pluto tv food|homes under hammer|antiques road trip)\b'),
    ('documentaries',r'\b(?:discovery|national geographic|nat geo|animal planet|bbc (?:earth|history)|history (?:channel|hd|hit)|sky (?:documentaries|nature|history)|pluto tv (?:history|science|investigation|conspiracy|american true crime|britain at war)|pbs america|smithsonian)\b'),
)


def _text(value):
    if not isinstance(value,str):return ''
    value=unicodedata.normalize('NFKC',value).casefold().replace("'",'')
    return re.sub(r'[^\w]+',' ',value).strip()


def _network(name):
    text=_text(name)
    return next((CATEGORIES[key] for key,pattern in NETWORKS if re.search(pattern,text)), OTHERS)


def category_genre(channel, ignored_tags=()):
    """Use channel-level metadata and ignore tags known to group mixed channels."""
    network=_network(channel.get('Name'))
    for field in ('Genres','Tags','GroupTitle','ChannelGroup'):
        if field=='Tags' and network:return network
        values=channel.get(field)
        if isinstance(values,str):values=[values]
        if not isinstance(values,(list,tuple)):continue
        text=' '.join(_text(value) for value in values[:64]
                      if field!='Tags' or _text(value) not in ignored_tags)
        for key,pattern in METADATA:
            if re.search(pattern,text):return CATEGORIES[key]
    return network


def attach(entries,channels):
    """Add presentation metadata without reallocating or changing identities."""
    metadata={uuid.UUID(channel['Id']).hex:channel for channel in channels}
    # A provider can use Tags for user access groups. If the same tag
    # contradicts recognized stations from multiple genres, treat it as a
    # grouping label for this provider, not as a genre for any of its rows.
    conflicts=defaultdict(set)
    for channel in channels:
        genre=_network(channel.get('Name'))
        tags=channel.get('Tags') or []
        if isinstance(tags,str):tags=[tags]
        if not genre or not isinstance(tags,(list,tuple)):continue
        for tag in tags[:64]:
            label=_text(tag)
            tagged=category_genre({'Tags':[label]})
            if tagged and tagged!=genre:conflicts[channel.get('_server'),label].add(genre)
    ignored=defaultdict(set)
    for (provider,label),genres in conflicts.items():
        if len(genres)>1:ignored[provider].add(label)
    result=[]
    for entry in entries:
        channel=metadata[uuid.UUID(entry['id']).hex]
        result.append({**entry,'category_genre':category_genre(channel,ignored[channel.get('_server')])})
    return result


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

