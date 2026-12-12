"""UK numeric dates through the original HD and native date format contracts.

The firmware still selects dates, formats them and draws its own text. Only
its numeric display contracts change, in per-session copies. Country owns
this preference independently of the selected theme; EPG/storage timestamps,
long month names, clocks and year selection are untouched.
"""
import hashlib
import json
from pathlib import Path

from central_menu_resources import LOCALES,Value,load,dump
from mips_elf import MipsElf
from parse_brf import Reader,parse
from settings_autoboot import string
from subtitle_style import uk_region

HD_RELATIVE='tvlib/locale/{}/com.tivo.applib.util.ResUtil.val'
HD_FORMATS={
    'DATE_FORMAT_MMDD':('%MONTH%/%DAY%','%DAY%.%MONTH%'),
    'DATE_FORMAT_MMDDYY':('%MONTH%/%DAY%/%YEAR%','%DAY%.%MONTH%.%YEAR%'),
    'DATE_FORMAT_MMDDYYYY':('%MONTH%/%DAY%/%YEAR%','%DAY%.%MONTH%.%YEAR%'),
    # The original formatter supplies a one-digit year on this path. Keep
    # its explicit leading zero, just as the US resource does.
    'DATE_FORMAT_MMDD0Y':('%MONTH%/%DAY%/0%YEAR%','%DAY%.%MONTH%.0%YEAR%'),
}
PAD_KEY='TWO_DIGIT_MONTH_AND_DAY'
SD_ROOT=Path('tvres/cablecardatsc2_TiVo/enUS')
SD_FORMATS={
    'sw_myworld/lib/uiutil/PvrDate.brf':{
        17:('%1$d/%2$d','%2$02d.%1$02d'),
        18:('%1$02d/%2$02d','%2$02d.%1$02d'),
        19:('%1$d/%2$d/%3$d','%2$02d.%1$02d.%3$d'),
    },
    # Native presentation receives year, month, day in that order. Its
    # original air date includes a meaningful year, which stays displayed.
    'soma_uicommon/lib/somaalpha/TvPresentation.brf':{
        207:('%2$d/%3$d/%1$d','%3$02d.%2$02d.%1$d'),
    },
}

# The native Guide/miniguide does not use PvrDate.brf. LocaleInfo::init_US
# supplies these five strftime-style display strings to the original
# TvLocaleCylonPlugin::FormatDateTime. Keep that formatter and all code intact;
# only these checked data slots change in a UK session copy of tivoapp.
# %d/%m supply two digits in that formatter, whereas %-d/%-m do not. Preserve
# weekday, time and each contract's original two- or four-digit year.
NATIVE_RELATIVE=Path('tvbin/tivoapp')
NATIVE_FORMATS={
    0x29a9da0:('%a %-m/%-d','%a %d.%m'),
    0x29a9dac:('%-m/%-d','%d.%m'),
    0x29a9db4:('%-m/%-d/%y','%d.%m.%y'),
    0x29a9dc0:('%a %-m/%-d %-l:%M %p','%a %d.%m %-l:%M %p'),
    0x29a9dd8:('%-m/%-d/%Y','%d.%m.%Y'),
}
# Exact entry boundaries for FormatDateTime and init_US, plus the five
# country-field initializers and corresponding getter arguments. The common
# GOT page is checked too: the initializers refer to each complete data string,
# with no suffix-pointer alias. Unsupported firmware stays untouched.
NATIVE_GUARDS={
    0xda12ac:bytes.fromhex('3c1c0208279c7d440399e02127bdfeb8'),
    0xdaa580:bytes.fromhex('3c1c0208279cea700399e02127bdffa8'),
    0xdaaa48:bytes.fromhex('27c400c48f85805c8f9907100320f80924a59da0'),
    0xdaaa60:bytes.fromhex('27c400c88f85805c8f9907100320f80924a59dac'),
    0xdaaa78:bytes.fromhex('27c400cc8f85805c8f9907100320f80924a59db4'),
    0xdaab68:bytes.fromhex('27c400f48f85805c8f9907100320f80924a59dc0'),
    0xdaabc8:bytes.fromhex('27c401048f85805c8f9907100320f80924a59dd8'),
    0xdb1864:bytes.fromhex('26050104'),  # GetDateFmtMDLongY
    0xdb1a94:bytes.fromhex('260500f4'),  # GetDateTimeFmtDayMD
    0xdb200c:bytes.fromhex('260500cc'),  # GetDateFmtMDY
    0xdb2098:bytes.fromhex('260500c8'),  # GetDateFmtMD
    0xdb2124:bytes.fromhex('260500c4'),  # GetDateFmtDayMD
    0x2e2104c:bytes.fromhex('029b0000'),
}


def rewrite_native(original):
    """Change fixed native date data slots; retain every other ELF byte."""
    elf=MipsElf(original);replacements=[]
    for address,expected in NATIVE_GUARDS.items():
        if elf.at(address,len(expected))!=expected:
            raise ValueError('Unrecognized native date formatter boundary')
    for address,(old,new) in NATIVE_FORMATS.items():
        expected=old.encode('ascii')+b'\0'
        updated=new.encode('ascii')+bytes(len(expected)-len(new))
        if elf.at(address,len(expected)) not in (expected,updated):
            raise ValueError('Unrecognized native numeric date contract')
        # Resolve the address only through a file-backed, read-only load
        # segment. No search/replace can accidentally reach a suffix string,
        # stored timestamp, instruction, or an unrelated application.
        for kind,offset,base,_,size,_,flags,_ in elf.headers:
            if kind==1 and not flags&2 and base<=address<address+len(expected)<=base+size:
                replacements.append((offset+address-base,updated));break
        else:raise ValueError('Native date contract is not read-only data')
    result=bytearray(original)
    for offset,updated in replacements:result[offset:offset+len(updated)]=updated
    return bytes(result)


def rewrite_hd(original):
    values=load(original)
    if dump(values)!=original:raise ValueError('HD date resource does not round-trip')
    for key,(old,new) in HD_FORMATS.items():
        item=values.get(key)
        if not isinstance(item,Value) or item.kind!=9 or item.value not in (old,new):
            raise ValueError('Unrecognized HD numeric date contract')
        item.value=new
    item=values.get(PAD_KEY)
    if not isinstance(item,Value) or item.kind!=0 or item.value not in ('false','true'):
        raise ValueError('Unrecognized HD date padding contract')
    item.value='true'
    return dump(values)


def rewrite_sd(original,formats):
    records=parse(original)['records'];replacements=[];seen=set()
    for row in records:
        contract=row['contract_index']
        if contract not in formats:continue
        old,new=formats[contract]
        if contract in seen or row['type_id']!=4 or row['value'] not in (old,new):
            raise ValueError('Unrecognized SD numeric date contract')
        seen.add(contract)
        if row['value']==new:continue
        start=row['offset'];end=start+row['size'];reader=Reader(original[start:end])
        if reader.natural('tag')!=2 or reader.natural('contract')!=contract or reader.natural('type')!=4:
            raise ValueError('Unrecognized SD date resource header')
        header=reader.pos
        if reader.string()!=old or reader.remaining:raise ValueError('Unrecognized SD date payload')
        replacements.append((start,end,original[start:start+header]+string(new)))
    if seen!=set(formats):raise ValueError('Incomplete SD numeric date resource')
    result=original
    for start,end,entry in reversed(replacements):result=result[:start]+entry+result[end:]
    updated=parse(result)['records']
    if len(updated)!=len(records):raise ValueError('SD date resource count changed')
    for before,after in zip(records,updated):
        if any(before[key]!=after[key] for key in ('resource_id','contract_index','type_id')):
            raise ValueError('SD date resource identity changed')
        if before['contract_index'] not in formats:
            a,b=before['offset'],after['offset']
            if original[a:a+before['size']]!=result[b:b+after['size']]:
                raise ValueError('Unrelated SD date resource changed')
    return result


def prepare(session,firmware,overlays=(),country_path=None):
    """Compose UK dates over prior copies, leaving every original file intact."""
    if not uk_region(country_path):return []
    session,firmware=Path(session),Path(firmware)
    staged={guest:Path(path) for path,guest in overlays};bindings=[]
    resources=[(Path(HD_RELATIVE.format(locale)),rewrite_hd) for locale in LOCALES]
    resources.extend((SD_ROOT/name,lambda data,formats=formats:rewrite_sd(data,formats))
                     for name,formats in SD_FORMATS.items())
    resources.append((NATIVE_RELATIVE,rewrite_native))
    for relative,rewrite in resources:
        source=firmware/relative;guest='/'+relative.as_posix()
        if not source.is_file():continue
        if relative==NATIVE_RELATIVE:
            source_stat=source.stat();source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
        original=staged.get(guest,source).read_bytes()
        try:updated=rewrite(original)
        except (ValueError,IndexError,KeyError,UnicodeError):continue
        if updated==original:continue
        target=session/'uk-dates'/relative;target.parent.mkdir(parents=True,exist_ok=True)
        if relative==NATIVE_RELATIVE and target.resolve()==source.resolve():
            raise ValueError('Native date copy must be separate from firmware')
        target.write_bytes(updated);target.chmod(0o755 if relative==NATIVE_RELATIVE else 0o644)
        if relative==NATIVE_RELATIVE:
            after=source.stat()
            same_stat=all(getattr(source_stat,key)==getattr(after,key)
                          for key in ('st_dev','st_ino','st_size','st_mtime_ns','st_mode'))
            same_hash=hashlib.sha256(source.read_bytes()).hexdigest()==source_hash
            if not same_stat or not same_hash:raise ValueError('Original native date source changed')
            receipt={'guest':guest,'scope':'UK session numeric display data only',
                     'read_only_binding':True,'firmware_source_sha256':source_hash,
                     'input_sha256':hashlib.sha256(original).hexdigest(),
                     'derived_sha256':hashlib.sha256(updated).hexdigest(),
                     'firmware_source_inode':source_stat.st_ino,
                     'firmware_source_stat_unchanged':same_stat,'firmware_source_sha256_unchanged':same_hash,
                     'slots':[{'address':hex(address),'before':old,'after':new}
                              for address,(old,new) in NATIVE_FORMATS.items()]}
            (session/'uk-dates/native-date-contracts.json').write_text(json.dumps(receipt,indent=2)+'\n')
        bindings.append((target,guest))
    return bindings
