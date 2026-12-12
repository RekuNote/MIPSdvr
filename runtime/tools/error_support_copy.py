"""Issue-reporting footers in session copies of original English errors.

Do not alter shared support templates: privacy, activation and purchase copy
uses them too. Preserve native error bodies, identifiers, substitutions and
markup; only individual error support instructions are replaced.
"""
import hashlib
import re
from pathlib import Path
from central_menu_resources import LOCALES,Value,load,dump
from parse_brf import Reader,parse
from settings_autoboot import string

ISSUES='github.com/RekuNote/MIPSdvr/issues'
SUPPORT=re.compile(r'(?:PHONE_CUSTOMER_SUPPORT_NUMBER|CUSTOMER_SUPPORT_NAME|URL_ERROR|URL_CUSTOMER_SUPPORT|'
                   r'NETWORK_ERRORS_WEBSITE|%PHONE%|\$\{[^}]*CUSTOMER_SUPPORT[^}]*\}|1[- ]877[- ]367[- ]8486)',re.I)
PRESERVE=re.compile(r'privacy|personally identifiable|anonymous viewing|'
    r'active.{0,35}(?:service|account)|service is not currently active|'
    r'become a subscriber|upgrad(?:e|ing) (?:this|your)|to purchase,? call|'
    r'collect information about your household',re.I)
CODE_KEY=re.compile(r'^(?:MSG|ERROR)_([A-Z]\d{1,4})(?:_|$)')
SPLIT=re.compile(r'(?:\\u000A|\r?\n)+|<p\s*/>|<br\s*/?>|(?<=[.!?])\s+(?=[A-Z%$<])',re.I)
LEAD=re.compile(r'If you (?:continue to|are having problems|see this message after restarting)|'
    r'To (?:resolve this issue|combine your|reset your PIN)|Please (?:contact|call)|\bCall\b|'
    r'For more (?:info|information)|You can also find out more',re.I)
SD_ROOT=Path('tvres/cablecardatsc2_TiVo/enUS')


def error_code(key,text):
    for token in ('%ERROR_CODE%','%MSG_ID%'):
        if token in text:return token
    match=re.search(r'\$\{(?:ERROR_CODE|MSG_ID)\}|\((%\d+\$[sd])\)',text)
    if match:return match[1] or match[0]
    match=re.search(r'\bMSG_([A-Z]\d{1,4})_ID\b',text)
    if match:return match[1]
    match=re.search(r'\b([A-Z]\d{1,4})\b',text)
    if match:return match[1]
    match=CODE_KEY.match(key)
    return match[1] if match else None


def footer(code):
    tail=f'Error Code ({code})' if code else 'any Error Code shown'
    return (f'If you continue to receive this message, please visit {ISSUES}, '
            f'open a New issue and include {tail}.')


def display_text(key,text):
    if ISSUES in text or not SUPPORT.search(text) or PRESERVE.search(text):return text
    if key.endswith(('_ID','_TITLE','_SHORT','_BAR')) or key in ('MSG_V83','MSG_M342_BODY','MSG_M343_BODY'):
        return text
    code=error_code(key,text)
    if code is None:
        meaning=re.sub(r'%\([^)]+\)|\$\{[^}]+\}|%[A-Z_]+%|<[^>]*>','',text)
        if 'ERROR' not in key and not re.search(r'\b(?:unable|cannot|could not|unavailable|problem)\b',meaning[:180],re.I):
            return text
    # Pure RuntimeResource aliases are references, not error bodies.
    if not re.search(r'[A-Za-z]{2}\s+[A-Za-z]{2}',text):return text
    opening=re.match(r'\s*<tvml>\s*',text,re.I)
    closing=re.search(r'\s*</tvml>\s*$',text,re.I)
    prefix=text[:opening.end()] if opening else ''
    suffix=text[closing.start():] if closing else ''
    body=text[opening.end() if opening else 0:closing.start() if closing else len(text)]
    # This support clause is INSIDE a native list item, not a footer. Remove
    # only the clause, preserving the list and all checks around it.
    body=re.sub(r'\s*\(If not, please call (?:%\(RuntimeResource\.PHONE_CUSTOMER_SUPPORT_NUMBER\)|'
                r'\$\{PHONE_CUSTOMER_SUPPORT_NUMBER\})\.\)',
                '',body,flags=re.I)
    removals=[];begin=0
    for separator in list(SPLIT.finditer(body))+[None]:
        end=separator.start() if separator else len(body)
        part=body[begin:end]
        if SUPPORT.search(part):
            lead=LEAD.search(part)
            start=begin+(lead.start() if lead else 0)
            # Native app-launch text splits "contact" and the support name
            # across a line break. Include that preceding conditional clause.
            previous=body[:start]
            hanging=re.search(r'If you continue to[^.!?]{0,180}\bcontact(?:\\u000A|\s)*$',previous,re.I)
            if hanging:start=hanging.start()
            removals.append((start,end))
        if separator:begin=separator.end()
    if not removals:return text
    merged=[]
    for start,end in removals:
        if merged and start<=merged[-1][1]:merged[-1]=(merged[-1][0],max(end,merged[-1][1]))
        else:merged.append((start,end))
    for start,end in reversed(merged):body=body[:start]+body[end:]
    body=re.sub(r'(?:\\u000A){3,}',r'\\u000A\\u000A',body)
    body=re.sub(r'(?:\\u000A|\s|<p\s*/>|<br\s*/?>)+$','',body,flags=re.I)
    separator=' <p/> ' if opening else '\n\n' if '\n' in text else r'\u000A\u000A'
    return prefix+body+separator+footer(code)+suffix


def rewrite(original):
    values=load(original)
    if dump(values)!=original:raise ValueError('Error locale resource does not round-trip')
    changed=False
    for key,value in values.items():
        if not isinstance(value,Value) or value.kind!=9 or not isinstance(value.value,str):continue
        updated=display_text(key,value.value)
        if updated!=value.value:value.value=updated;changed=True
    return dump(values) if changed else original


def rewrite_sd(original):
    """Only BRF text definitions/arrays; all other record bytes are retained."""
    records=parse(original)['records'];edits=[]
    for row in records:
        if row['type_id'] not in (0,4,22):continue
        reader=Reader(original[row['offset']:row['offset']+row['size']])
        tag=reader.natural('tag')
        if tag==2:reader.natural('contract')
        kind=reader.natural('type')
        count=1
        if kind==0:
            if reader.natural('element') not in (4,22):continue
            count=reader.natural('count')
        for _ in range(count):
            start=row['offset']+reader.pos;text=reader.string();end=row['offset']+reader.pos
            updated=display_text('',text)
            if updated!=text:edits.append((start,end,string(updated)))
    result=original
    for start,end,value in reversed(edits):result=result[:start]+value+result[end:]
    if edits:
        updated=parse(result)['records']
        if len(records)!=len(updated):raise ValueError('Error BRF resource count changed')
        changed={r['resource_id'] for r in records if any(r['offset']<=a<r['offset']+r['size'] for a,_,_ in edits)}
        for before,after in zip(records,updated):
            if any(before[key]!=after[key] for key in ('resource_id','contract_index','type_id')):
                raise ValueError('Error BRF identity changed')
            if before['resource_id'] not in changed and original[before['offset']:before['offset']+before['size']]!=result[after['offset']:after['offset']+after['size']]:
                raise ValueError('Unrelated BRF record changed')
    return result


def prepare(session,firmware,overlays=()):
    """Compose over the latest session overlays; never edit firmware files."""
    session,firmware=Path(session),Path(firmware)
    staged={guest:Path(path) for path,guest in overlays};bindings=[]
    sources=[]
    for locale in LOCALES:
        sources.extend((path,rewrite) for path in sorted((firmware/'tvlib/locale'/locale).glob('*.val')))
    sources.extend((path,rewrite_sd) for path in sorted((firmware/SD_ROOT).rglob('*.brf')))
    for source,transform in sources:
        guest='/'+source.relative_to(firmware).as_posix()
        original=staged.get(guest,source).read_bytes()
        if not any(token in original.lower() for token in
                   (b'support',b'url_error',b'errors_website',b'1-877-367')):continue
        try:updated=transform(original)
        except (ValueError,IndexError,UnicodeError):continue
        if updated==original:continue
        identity=hashlib.sha256(guest.encode()).hexdigest()[:12]
        target=session/('error-support-'+identity+'-'+source.name)
        target.write_bytes(updated);target.chmod(0o644);bindings.append((target,guest))
    return bindings
