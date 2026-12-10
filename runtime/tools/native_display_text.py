"""Text for the original firmware's BMP-only display/font boundary."""
import re
import unicodedata


def display_text(value):
    # Tcl 8.4 and the original font path do not support supplementary emoji.
    # Keep accented names, punctuation and all ordinary BMP scripts intact.
    value=unicodedata.normalize('NFC',str(value or ''))
    value=''.join(c for c in value if ord(c)<=0xffff and c not in '\ufe0e\ufe0f\u200d'
                  and (not unicodedata.category(c).startswith('C') or c in '\n\t'))
    return re.sub(r'[ \t]{2,}',' ',value).strip()


def channel_name(value):
    original=display_text(value)
    result=original
    # Remove feed annotations, not parts of brand names (Freeform, UKTV),
    # HD/+1 variants or genuine regional labels such as Wales and Scotland.
    tag=r'(?:FREE|UK|US|USA|\d{3,4}p(?:\d{2})?|\d{2,3}\s*FPS)'
    result=re.sub(r'[\[(]\s*'+tag+r'\s*[\])]', ' ',result,flags=re.I)
    result=re.sub(r'(?<!\w)\d{3,4}p(?:\d{2})?(?!\w)',' ',result,flags=re.I)
    for _ in range(4):
        cleaned=re.sub(r'^\s*(?:(?:UK|US|USA)\s*[:|\-]\s*|FREE(?:\s*[:|\-]\s*|\s+))','',result)
        if cleaned==result:break
        result=cleaned
    result=re.sub(r'(?:\s*[-|:]?\s+)(?:UK|US|USA|FREE)\s*$','',result,flags=re.I)
    result=re.sub(r'\s+',' ',result).strip(' -|:')
    return result or original
