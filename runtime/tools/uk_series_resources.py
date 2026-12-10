"""UK series-recording terminology in copies of original English UI resources.

Keep resource keys, format references, routes and all recording behavior.
Apply after other session overlays so their chosen titles stay composed.
"""
import re
import hashlib
from pathlib import Path

from central_menu_resources import LOCALES,Value,load,dump
from subtitle_style import uk_region
from parse_brf import parse,Reader

SD_COUNTRY_DIRECTORY=Path('tvres/cablecardatsc2_TiVo/enUS/soma_cediffs/lib/runtimecediff')
SD_COUNTRY_FILES=('runtimeCountryUS.brf','runtimeCountryCA.brf')
# The original runtime-country BRF type119 stores a bitmap followed by
# the length-prefixed setting key and its display value. Only these eight
# exact contracts are label resources; FSM state names are not display text.
SD_LABELS={
    36:('ONE_PASS','OnePass','Series Link+'),
    37:('ONE_PASSES','OnePasses','Series Links+'),
    38:('ONE_PASS_MANAGER_MENU_NAME','OnePass Manager','Series Link+ Manager'),
    39:('ONE_PASS_MANAGER_TITLE','OnePass Manager','Series Link+ Manager'),
    84:('SEASON_PASS','Season Pass','Series Link'),
    83:('SEASON_PASSES','Season Passes','Series Links'),
    123:('SEASON_PASS_MANAGER_MENU_NAME','Season Pass Manager','Series Link Manager'),
    166:('SEASON_PASS_MANAGER_TITLE','Season Pass Manager','Series Link Manager'),
}

def _short_block(data):
    if len(data)>=64:raise ValueError('Unexpected long SD label block')
    return bytes([len(data)])+data


def rewrite_sd_country(original):
    records=parse(original)['records'];replacements=[];seen=set()
    for record in records:
        contract=record['contract_index']
        if contract not in SD_LABELS:continue
        if contract in seen or record['type_id']!=119:raise ValueError('Unrecognized SD label contract')
        seen.add(contract);key,old,new=SD_LABELS[contract]
        key=key.encode('ascii');old=old.encode('ascii');new=new.encode('ascii')
        prefix=b'\x60'+_short_block(key)
        before=prefix+_short_block(old);after=prefix+_short_block(new)
        payload=bytes.fromhex(record['value']['payload_hex'])
        if payload not in (before,after):raise ValueError('Unrecognized SD display value')
        if payload==after:continue
        start=record['offset'];end=start+record['size'];reader=Reader(original[start:end])
        if reader.natural('tag')!=2 or reader.natural('contract')!=contract or reader.natural('type')!=119:
            raise ValueError('Unrecognized SD resource header')
        header=reader.pos
        if reader.block().data!=before or reader.remaining:raise ValueError('Unrecognized SD payload')
        replacements.append((start,end,original[start:start+header]+_short_block(after)))
    if seen!=set(SD_LABELS):raise ValueError('Incomplete SD country resource')
    result=original
    for start,end,entry in reversed(replacements):result=result[:start]+entry+result[end:]
    # Ensure every original resource remains parseable, with precisely the
    # same contracts, types, order and all unrelated raw record bytes.
    updated=parse(result)['records']
    if len(updated)!=len(records):raise ValueError('SD resource count changed')
    for old,new in zip(records,updated):
        if any(old[k]!=new[k] for k in ('resource_id','contract_index','type_id')):
            raise ValueError('SD resource identity changed')
        if old['contract_index'] not in SD_LABELS:
            a,b=old['offset'],new['offset']
            if original[a:a+old['size']]!=result[b:b+new['size']]:raise ValueError('Unrelated SD resource changed')
    return result

SD_EMBEDDED_ROOT=Path('tvres/cablecardatsc2_TiVo/enUS')
# Exact original file, record, contract and type; shortcut array index 7
# is a display title, not its parallel action or destination identifier.
SD_EMBEDDED={
    'atlas_setup/ui/BeginningScreens/TvSetupClearAndDeleteEverything.brf':
        ('c9a1c8b428ddd1f2e40beca626158ef690e8b3a3f806285654ceb5d3095f7321',37,50,4,None,'Season Pass Manager','Series Link Manager'),
    'triotcd_db/lib/resources/TvTrioDbHomeShortcutData.brf':
        ('a4112d6c29254aa6a4ac868a45fad21d2b21c2a16737341567bc7f26ac4bb72b',6,6,0,7,'OnePass Manager','Series Link+ Manager'),
}


def rewrite_sd_embedded(original,spec):
    digest,index,contract,kind,element,old,new=spec
    from settings_autoboot import natural,string
    records=parse(original)['records']
    if index>=len(records):raise ValueError('Missing SD embedded display record')
    row=records[index]
    if (row['contract_index'],row['type_id'])!=(contract,kind):raise ValueError('Unexpected SD embedded contract')
    start=row['offset'];end=start+row['size'];reader=Reader(original[start:end])
    if reader.natural('tag')!=2 or reader.natural('contract')!=contract or reader.natural('type')!=kind:
        raise ValueError('Unexpected SD embedded header')
    if kind==0:
        if reader.natural('element type')!=4:raise ValueError('Unexpected SD shortcut array')
        count=reader.natural('count')
        if not 0<=element<count:raise ValueError('Missing SD shortcut label')
        for _ in range(element):reader.string()
    elif kind!=4:raise ValueError('Unexpected SD display type')
    begin=start+reader.pos;value=reader.string();finish=start+reader.pos
    if value not in (old,new):raise ValueError('Unexpected SD embedded label')
    # Reconstruct the original first even for an already-applied overlay.
    # This makes the exact-file guard idempotent without trusting a new hash.
    restored=original[:begin]+string(old)+original[finish:]
    if hashlib.sha256(restored).hexdigest()!=digest:raise ValueError('Unrecognized original SD embedded file')
    result=original[:begin]+string(new)+original[finish:]
    updated=parse(result)['records']
    if len(updated)!=len(records):raise ValueError('SD embedded resource count changed')
    for a,b in zip(records,updated):
        if any(a[k]!=b[k] for k in ('resource_id','contract_index','type_id')):raise ValueError('SD embedded resource identity changed')
        if a['resource_id']!=index and original[a['offset']:a['offset']+a['size']]!=result[b['offset']:b['offset']+b['size']]:
            raise ValueError('Unrelated SD embedded record changed')
    return result


TERMS=re.compile(r'\b(?:One\s?Pass(?:es)?|Season\s+Pass(?:es)?)\b',re.I)
REFERENCES=re.compile(r'(%\([^)]*\)|%[A-Za-z0-9_.]+%|\$\{[^}]*\}|\b(?:[A-Za-z][A-Za-z0-9+.-]*:|/)[^\s<>"\']+|<[^>]*>)')


def display_text(text):
    def replace(match):
        old=match.group().casefold().replace(' ','')
        if old.startswith('one'):return 'Series Links+' if old.endswith('passes') else 'Series Link+'
        return 'Series Links' if old.endswith('passes') else 'Series Link'
    # Haxe templates interpolate resource keys: translating those would break
    # the original menu even though the referenced display value is translated.
    return ''.join(part if n%2 else TERMS.sub(replace,part) for n,part in enumerate(REFERENCES.split(text)))


def rewrite(original):
    values=load(original)
    if dump(values)!=original:raise ValueError('Series terminology resource does not round-trip')
    changed=False
    for value in values.values():
        # Original .val type9 is translated display text; type4 names image
        # assets and other internal resources and must remain byte-for-byte.
        if not isinstance(value,Value) or value.kind!=9 or not isinstance(value.value,str):continue
        updated=display_text(value.value)
        if updated!=value.value:value.value=updated;changed=True
    return dump(values) if changed else original


def prepare(session,firmware,overlays=(),country_path=None):
    """Bind UK labels over each existing session copy, never over its source."""
    if not uk_region(country_path):return []
    session,firmware=Path(session),Path(firmware)
    staged={guest:Path(path) for path,guest in overlays}
    bindings=[]
    for locale in LOCALES:
        directory=firmware/'tvlib/locale'/locale
        if not directory.is_dir():continue
        for source in sorted(directory.glob('*.val')):
            guest='/'+source.relative_to(firmware).as_posix()
            original=staged.get(guest,source).read_bytes()
            # Most resources contain no relevant literal; preserve those bytes.
            if not any(token in original.lower() for token in (b'onepass',b'one%20pass',b'season%20pass')):continue
            try:updated=rewrite(original)
            except ValueError:
                # A resource the strict codec cannot preserve stays bound to
                # its original copy; it must not cancel the other UK labels.
                continue
            if updated==original:continue
            target=session/('uk-series-'+locale+'-'+source.name)
            target.write_bytes(updated);target.chmod(0o644)
            bindings.append((target,guest))
    for name in SD_COUNTRY_FILES:
        relative=SD_COUNTRY_DIRECTORY/name;source=firmware/relative;guest='/'+relative.as_posix()
        if not source.is_file():continue
        original=staged.get(guest,source).read_bytes()
        try:updated=rewrite_sd_country(original)
        except ValueError:continue  # unknown firmware stays unmodified
        if updated==original:continue
        target=session/('uk-series-sd-'+name)
        target.write_bytes(updated);target.chmod(0o644)
        bindings.append((target,guest))
    for name,spec in SD_EMBEDDED.items():
        relative=SD_EMBEDDED_ROOT/name;source=firmware/relative;guest='/'+relative.as_posix()
        if not source.is_file():continue
        original=staged.get(guest,source).read_bytes()
        try:updated=rewrite_sd_embedded(original,spec)
        except ValueError:continue
        if updated==original:continue
        target=session/('uk-series-sd-'+source.name)
        target.write_bytes(updated);target.chmod(0o644)
        bindings.append((target,guest))
    return bindings
