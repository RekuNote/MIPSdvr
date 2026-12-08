"""Session-only refinements of original native Settings resources."""
from pathlib import Path
from parse_brf import parse,Reader,MAGIC
from settings_autoboot import natural,record,string
ROOT=Path('tvres/cablecardatsc2_TiVo/enUS')


def rewrite(original,replacements=None,remove=None):
    parsed=parse(original);out=[]
    for index,row in enumerate(parsed['records']):
        chunk=original[row['offset']:row['offset']+row['size']]
        reader=Reader(chunk);tag=reader.integer();contract=reader.integer() if tag==2 else None
        kind=reader.integer()
        if kind not in (4,22,17,198):out.append(chunk);continue
        payload=bytes(reader.block().data)
        for old,new in (replacements or {}).items():
            if kind in (4,22) and payload==old.encode():payload=new.encode()
            elif kind==198:payload=payload.replace(string(old),string(new))
        if remove and index==remove[0]:
            expected,discard=remove[1:]
            needle=natural(len(expected))+b''.join(natural(i) for i in expected)
            if not payload.endswith(needle):raise ValueError('Unexpected native Settings item list')
            kept=[i for i in expected if i not in discard]
            payload=payload[:-len(needle)]+natural(len(kept))+b''.join(natural(i) for i in kept)
        out.append(record(kind,payload,contract))
    result=MAGIC+natural(len(out))+b''.join(out)
    check=parse(result)
    if [(r['type_id'],r['contract_index']) for r in check['records']]!=[(r['type_id'],r['contract_index']) for r in parsed['records']]:raise ValueError('Native Settings structure changed')
    return result


MENUS={
 'atlas_settings/ui/RemoteAndDevice/TvSettingsRemoteAndDevice.brf':
   ({'Remote & Device Settings':'Remote & Devices','Remote, Devices, & Conditional Access':'Remote & Devices'},(39,[13,16,19,22,25,28,31,34,37],{13,31})),
 'atlas_settings/ui/SystemInformation/TvSettingsAccountSystemInformation.brf':
   ({},(50,[14,17,20,23,26,29,32,35,38,41,44,48],{38,41,44})),
 'atlas_setup/ui/NetworkSettings/TvSetupNetworkConnection.brf':
   ({'Connect to the ${DVR_SERVICE} now':'Connect to the internet now','Test phone connection':'Test internet connection',
     'Phone Connection':'Network Connection','Change phone settings':'Change network settings',
     'Change phone or network settings':'Change network settings','Phone Troubleshooting':'Network Troubleshooting',
     '<tvml>${PHONE_AND_OR_NETWORK} Troubleshooting</tvml>':'Network Troubleshooting'},(40,[20,23,26,29,32,35,38],{26})),
}


# Settings > Audio: one more item, "Audio Output" (host_controls.audio).
AUDIO_MENU='atlas_settings/ui/Audio/TvSettingsAudioMenu.brf'
AUDIO_SHA256='35f3b887efc4222d367c9fc512516a73573844cb5d72cac9a19f30bfd8064a92'
AUDIO_EVENT='TvSettings:OpenTE3AudioOutput'
AUDIO_ITEMS=bytes([6,0x0d,0x10,0x13,0x16,0x19,0x1c])  # count, then label resources
AUDIO_LIST=31       # the visible list; new resources go before it
AUDIO_LANGUAGES=54  # lists resources 32-50, which move with it


def audio_menu(original):
    import hashlib
    if hashlib.sha256(original).hexdigest()!=AUDIO_SHA256:raise ValueError('Unrecognized original Audio menu resource')
    rows=parse(original)['records'];chunks=[original[r['offset']:r['offset']+r['size']] for r in rows]
    def payload(index):
        reader=Reader(chunks[index]);reader.integer();reader.integer();reader.integer();return bytes(reader.block().data)
    items=payload(AUDIO_LIST);languages=chunks[AUDIO_LANGUAGES];listed=bytes(range(32,51))  # an array has no length field
    if not items.endswith(AUDIO_ITEMS) or not languages.endswith(bytes([19])+listed):raise ValueError('Unexpected native Audio menu')
    items=items[:-len(AUDIO_ITEMS)]+bytes([7])+AUDIO_ITEMS[1:]+natural(AUDIO_LIST+2)
    added=[record(248,bytes([1,0,0x40])+string(AUDIO_EVENT)),record(75,bytes([1,0,4])+natural(AUDIO_LIST)),
           record(198,bytes([7,5,0x80,0x80,0x80,0x80,0,0,0x60])+string('Audio Output')+natural(AUDIO_LIST+1))]
    chunks[AUDIO_LIST]=record(17,items,rows[AUDIO_LIST]['contract_index'])
    chunks[AUDIO_LANGUAGES]=languages[:-19]+bytes(i+3 for i in listed)
    chunks[AUDIO_LIST:AUDIO_LIST]=added
    result=MAGIC+natural(len(chunks))+b''.join(chunks);shape=lambda rs:[(r['type_id'],r['contract_index']) for r in rs]
    check=shape(parse(result)['records'])
    if check[:AUDIO_LIST]+check[AUDIO_LIST+3:]!=shape(rows):raise ValueError('Augmented Audio menu failed validation')
    return result


def prepare(session,firmware):
    binds=[]
    for name,(changes,removed) in MENUS.items():
        relative=ROOT/name;source=Path(firmware)/relative
        target=Path(session)/('host-settings-'+source.name)
        target.write_bytes(rewrite(source.read_bytes(),changes,removed));target.chmod(0o644)
        binds.append((target,'/'+relative.as_posix()))
    relative=ROOT/AUDIO_MENU
    try:
        target=Path(session)/'host-settings-audio.brf';target.write_bytes(audio_menu((Path(firmware)/relative).read_bytes()));target.chmod(0o644)
        binds.append((target,'/'+relative.as_posix()))
    except (OSError,ValueError) as error:print('OPENTE3_AUDIO_MENU_SKIPPED '+type(error).__name__,flush=True)
    return binds
