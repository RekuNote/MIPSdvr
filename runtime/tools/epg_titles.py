"""Display-only provider annotations and the original native repeat flag."""
import re
from native_display_text import display_text

_NEW=re.compile(r'\[\s*NEW\s*\]',re.I)
_LIVE=re.compile(r'^\s*(?:LIVE|\[\s*LIVE\s*\])\s*:\s*',re.I)
REPEAT=0x200

def new_annotation(value):
    return bool(_NEW.search(str(value or '')))

def programme_title(value):
    title=_NEW.sub(' ',display_text(value))
    for _ in range(2):
        updated=_LIVE.sub('',title)
        if updated==title:break
        title=updated
    return re.sub(r'\s+',' ',title).strip()

def showing_bits(item,high_definition=False):
    # Original TvPresentationUtil::IsProgramNew tests (showing|program)&0x200:
    # clear means new for eligible programmes. Explicit provider [NEW] wins
    # over a conflicting repeat flag; unknown metadata keeps native behavior.
    repeat=item.get('IsRepeat') is True and not new_annotation(item.get('Name'))
    return (4096 if high_definition else 0)|(REPEAT if repeat else 0)
