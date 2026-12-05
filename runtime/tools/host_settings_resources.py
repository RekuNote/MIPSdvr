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


def prepare(session,firmware):
    binds=[]
    for name,(changes,removed) in MENUS.items():
        relative=ROOT/name;source=Path(firmware)/relative
        target=Path(session)/('host-settings-'+source.name)
        target.write_bytes(rewrite(source.read_bytes(),changes,removed));target.chmod(0o644)
        binds.append((target,'/'+relative.as_posix()))
    return binds
