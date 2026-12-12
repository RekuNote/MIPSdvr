"""Import Jellyfin channel names through the original NPK CreateReal service.

The Premiere assigns virtual cable tuning identifiers. This imports metadata;
the channel-ID to Jellyfin transport mapping is retained on the host. It does
not manufacture EPG entries or imply that a decoder/tuner is operational.
"""
import argparse
import hashlib,json
from pathlib import Path
import re
import uuid
from native_display_text import channel_name
from jellyfin_source import configured_source


def allocate_numbers(channels):
    # Saved numbers are native identities, not provider preferences. Reserve
    # every historical slot before examining current provider numbers so a
    # new/renumbered provider row cannot move an existing channel's IDs, RF
    # route, visibility bits, recordings or scheduled subscriptions.
    remembered=_remembered_numbers()
    used, result, parsed, seen_ids = set(remembered.values()), [], [], set()
    for channel in channels:
        key = uuid.UUID(channel['Id']).hex
        if key in seen_ids:continue
        seen_ids.add(key)
        match = re.fullmatch(r'([1-9][0-9]{0,3})(?:[.-]([0-9]{1,3}))?',
                             str(channel.get('ChannelNumber', '')))
        number = tuple(int(v or 0) for v in match.groups()) if match else None
        duplicate=(number,channel['Name'].strip().casefold()) if number else None
        parsed.append((key,channel['Name'],number,duplicate))
    active_slots={}
    for key,name,number,duplicate in parsed:
        if key not in remembered:continue
        slot=remembered[key]
        if slot in active_slots:raise ValueError('Conflicting active native channel assignments')
        active_slots[slot]=key
    # Preserve the original raw-number/name de-duplication for genuinely new
    # duplicates, but never discard a remembered UUID because provider labels
    # or numbers now collide. Seed known signatures first for order safety.
    identical={duplicate for key,name,number,duplicate in parsed if key in remembered and duplicate}
    for key,name,number,duplicate in parsed:
        if key in remembered:number=remembered[key]
        else:
            if duplicate:
                if duplicate in identical:continue
                identical.add(duplicate)
            if number in used:number=None
            if number:used.add(number)
        result.append(dict(id=key,name=channel_name(name),number=number))
    next_number=1
    for entry in result:
        if entry['number'] is None:
            while (next_number,0) in used: next_number += 1
            if next_number > 65535: raise ValueError('Too many virtual channels')
            entry['number']=(next_number,0)
            used.add(entry['number'])
    _remember_numbers(remembered,result)
    return result


def _numbers_path():
    import os
    from pathlib import Path
    folder=os.environ.get('OPENTE3_TRANSLATION_DATA')
    return Path(folder)/'jellyfin/channel-number-assignments.json' if folder else None


def _remembered_numbers():
    import json
    path=_numbers_path()
    if path is None:return {}
    try:value=json.loads(path.read_text())
    except FileNotFoundError:return {}
    if not isinstance(value,dict):raise ValueError('Invalid saved native channel assignments')
    result={}
    for key,number in value.items():
        identity=uuid.UUID(key).hex
        if (identity in result or not isinstance(number,(list,tuple)) or len(number)!=2 or
            any(type(part) is not int for part in number) or
            not 1<=number[0]<=65535 or not 0<=number[1]<=32767):
            raise ValueError('Invalid saved native channel assignment')
        number=tuple(number)
        # Historical inactive identities may share a legacy slot. Retain all
        # of them; allocation reserves their union and checks uniqueness only
        # among remembered UUIDs actually present in the current lineup.
        result[identity]=number
    return result


def _remember_numbers(remembered,result):
    import json,os
    path=_numbers_path()
    if not path:return
    updated=dict(remembered)
    updated.update({entry['id']:tuple(entry['number']) for entry in result})
    if updated==remembered:return
    try:
        pending=path.with_suffix(f'.{os.getpid()}.tmp')
        pending.write_text(json.dumps({k:list(v) for k,v in updated.items()},sort_keys=True))
        pending.replace(path)
    except OSError:pass


def channel_script(entries, *, existing=(), native_rf=False, logo_majors=()):
    existing=set(map(tuple,existing))
    lines=['set accepted 0', 'set failed 0']
    if native_rf:
        from native_rf import migration_script
        lines.append(migration_script(entries,existing))
    for entry in entries:
        key=uuid.UUID(entry['id']).hex
        major,minor=entry['number']
        if (major,minor) in existing:continue
        rf_fields=''
        if native_rf:
            from native_rf import network_fields
            rf_fields=network_fields(major,minor)
        lines += [f'set name [encoding convertfrom utf-8 [binary format H* {{{entry["name"].encode().hex()}}}]]',
            f'set number [list .type TvBusChannelNumberV2 major {major}'+(f' minor {minor}' if minor else '')+']',
            'set channel [list .type TvNpkChannelDefinition channelNumber $number strCallSign $name strLongName $name'+rf_fields+']',
            'set request [list .type TvNpkChannelCreateRealRequest channel $channel fSaveChannel true]',
            'if {[catch {tvbus simplecall TvNpkChannelCreateRealQuery [tvidl listtoserial $request]} reply]} {',
            f' puts "OPENTE3_CHANNEL_ERROR {key} $reply"; incr failed',
            '} else {',
            ' set result [tvidl serialtolist $reply]',
            ' array unset fields; array set fields $result',
            ' if {$fields(eStatus) == "OK"} {',
            f'  puts "OPENTE3_CHANNEL_CREATED {key} [tvidl serialtoxml $reply]"; incr accepted',
            ' } else {puts "OPENTE3_CHANNEL_REJECTED [tvidl serialtoxml $reply]"; incr failed}',
            '}']
    majors=sorted({int(m) for m in logo_majors if 1<=int(m)<=65535})
    if majors:
        # channel_logos.prepare runs before this import creates new channels,
        # so set their logo index once they exist (Release53).
        lines += ['if {[catch {',
            ' sqlite3 npk /db/NpkDb.sqlite -create 0',
            ' npk eval {UPDATE CsChannel SET logoIndex=majorNumber WHERE channelSourceId=1 AND (channelBits&256)!=0 '
            'AND logoIndex IS NULL AND majorNumber IN ('+','.join(map(str,majors))+')}',
            ' puts "OPENTE3_CHANNEL_LOGO_INDEX updated=[npk changes]"',
            ' npk close',
            '} error]} {puts "OPENTE3_CHANNEL_LOGO_INDEX_SKIPPED $error"}']
    lines += ['puts "OPENTE3_CHANNEL_IMPORT accepted=$accepted failed=$failed"','exit']
    return '\n'.join(lines)+'\n'


def channel_map(entries):
    """Opaque allowed transport identities; credentials never enter the guest."""
    lines=[]
    for entry in entries:
        major,minor=entry['number']
        if not 1<=major<=65535 or not 0<=minor<=32767:
            raise ValueError('Native channel number outside its packed range')
        lines.append(f'{major}\t{minor}\t{uuid.UUID(entry["id"]).hex}')
    return ('\n'.join(lines)+'\n').encode('ascii')


def prepare_channels(source, output):
    output=Path(output)
    try:previous=json.loads(output.with_suffix('.json').read_text())
    except (OSError,ValueError):previous=[]
    channels=[]
    for offset in range(0,10000,200):
        page=source.channels(offset,200)
        channels.extend(page['Items'])
        if offset+len(page['Items'])>=page['TotalRecordCount']: break
    else: raise ValueError('Channel import exceeds its bounded inventory limit')
    from channel_categories import attach
    entries=attach(allocate_numbers(channels),channels)
    owners={};allowed=set()
    for section,provider in getattr(source,'sources',[(getattr(source,'provider_section','jellyfin'),source)]):
        if section not in getattr(source,'live_tv',{section}):continue
        client=getattr(provider,'client',None)
        if client is None:continue
        auth=str(getattr(client,'authorization',''))
        token=re.search(r'(?:^|,)\s*Token="([^"]+)"',auth)
        account=hashlib.sha256('\n'.join((section,str(getattr(client,'url','')),str(getattr(client,'user_id','')),
            token.group(1) if token else auth)).encode()).hexdigest()
        owners[section]=account;allowed.add((section,account))
    by_id={uuid.UUID(item['Id']).hex:item for item in channels}
    for entry in entries:
        provider=by_id[entry['id']].get('_server',getattr(source,'provider_section','jellyfin'))
        if provider in owners:entry.update(provider=provider,provider_account=owners[provider])
    if getattr(source,'channels_incomplete',False):
        # Preserve only the unavailable account's last known identities.
        # A different provider's complete reply remains authoritative: its
        # removed/restricted channels must not be restored by this outage.
        unavailable=set(getattr(source,'_live_unavailable',{}))
        previous=[entry for entry in previous if entry.get('provider') in unavailable and
                  (entry.get('provider'),entry.get('provider_account')) in allowed]
        old={entry['id']:entry for entry in previous}
        used={tuple(entry['number']) for entry in previous}
        merged=[]
        for entry in entries:
            if entry['id'] in old:entry={**entry,'number':old[entry['id']]['number']}
            elif tuple(entry['number']) in used:
                number=next(n for n in range(1,65536) if (n,0) not in used)
                entry={**entry,'number':(number,0)}
            used.add(tuple(entry['number']));merged.append(entry)
        seen={entry['id'] for entry in merged}
        entries=merged+[entry for entry in previous if entry['id'] not in seen]
    Path(output).write_text(channel_script(entries),encoding='ascii')
    Path(output).with_suffix('.json').write_text(json.dumps(entries,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return entries


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True)
    cli.add_argument('--skip',type=int,default=0,help='resume after this many verified channel definitions')
    args=cli.parse_args()
    source=configured_source()
    entries=prepare_channels(source,args.output)
    if not 0<=args.skip<=len(entries): raise ValueError('Invalid verified channel offset')
    args.output.write_text(channel_script(entries[args.skip:]),encoding='ascii')
    args.output.with_suffix('.json').write_text(json.dumps(entries,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(f'Prepared {len(entries)} real Jellyfin channel definitions')
