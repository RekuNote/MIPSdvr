"""Session-only labels on the original Premiere SD connection entry screen."""
from pathlib import Path
import os
from parse_brf import Reader,parse,MAGIC
from settings_autoboot import natural,record,string

RESOURCE=Path('tvres/cablecardatsc2_TiVo/enUS/atlas_setup/ui/DeviceName/TvSetupEnterName.brf')

def prepare(session,firmware):
    from debian_config import read_settings,other_servers_enabled
    try:generic=other_servers_enabled(read_settings())
    except (OSError,KeyError,ValueError):generic=False
    data=(Path(firmware)/RESOURCE).read_bytes();parsed=parse(data);chunks=[];changes=0
    old='<tvml> Name your ${REFERENCE_TO_TIVO_BOX}. </tvml>'
    for item in parsed['records']:
        raw=data[item['offset']:item['offset']+item['size']]
        if item['type_id'] in (1,2,3,4,22,0):
            if item['type_id']==4 and item['value']=='Enter Name':
                # This is only the screen's title string, not a plugin name.
                tag=natural(2 if item['contract_index'] is not None else 1)
                if item['contract_index'] is not None:tag+=natural(item['contract_index'])
                raw=tag+natural(4)+string('OpenTiVo Setup');changes+=1
            chunks.append(raw);continue
        r=Reader(raw);tag=r.integer();contract=r.integer() if tag==2 else None;typ=r.integer();payload=r.block().data
        # Type 91 stores its inherited text component in a nested block.
        # Update that block's length as well as the outer resource length.
        if typ==91 and string(old) in payload:
            base_reader=Reader(payload);base=base_reader.block().data
            if string(old) not in base:raise ValueError('Unrecognized setup text component')
            prompt='<tvml>Enter setup details.</tvml>' if os.environ.get('OPENTE3_FIRST_RUN_NATIVE')=='1' or generic else '<tvml>Enter Jellyfin details.</tvml>'
            base=base.replace(string(old),string(prompt))
            if os.environ.get('OPENTIVO_LIVE_INSTALLER')=='1':
                base=base.replace(string(prompt),string('<tvml>Enter installation details.</tvml>'))
            payload=natural(len(base))+base+payload[base_reader.pos:];changes+=1
        for a,b in [('Done entering name','Continue')]:
            needle=string(a)
            if needle in payload:payload=payload.replace(needle,string(b));changes+=1
        chunks.append(record(typ,payload,contract))
    if changes!=3:raise ValueError('Unrecognized original setup resource')
    changed=MAGIC+natural(len(chunks))+b''.join(chunks);parse(changed)
    target=Path(session)/'first-run-entry.brf';target.write_bytes(changed);target.chmod(0o644)
    return target
