"""Fill missing local guide metadata in bounded original-tivosh batches."""
import argparse,json,sqlite3,time
from pathlib import Path
from linux_jellyfin import environment
from jellyfin_source import configured_source
from prepare_native_epg import prepare
from jellyfin_guide import allocate_numbers,channel_map
import os

# The installed client stores its literal Jellyfin settings outside the source tree.
if Path("/etc/opente3/host.json").is_file():
    from debian_config import read_settings, connection_environment
    os.environ.update(connection_environment(read_settings()))
    os.environ.setdefault("OPENTE3_TRANSLATION_DATA", "/var/lib/opente3")
from linux_guest import execute

from setup_linux_translation import data_root
DATA=data_root()

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--limit',type=int,default=8)
    cli.add_argument('--all',action='store_true',help='refresh current channel identities and metadata together')
    args=cli.parse_args()
    if not 1<=args.limit<=250:cli.error('Choose 1–250 permitted channels')
    os.environ.update(environment())
    source=configured_source('api')
    items=[]
    for at in range(0,10000,200):
        page=source.channels(at,200);items.extend(page['Items'])
        if at+len(page['Items'])>=page['TotalRecordCount']:break
    else:raise ValueError('Channel inventory exceeds refresh bound')
    entries=allocate_numbers(items)
    class FrozenInventory:
        def __getattr__(self,name):return getattr(source,name)
        def channels(self,offset=0,limit=100):
            return {'Items':items[offset:offset+limit],'TotalRecordCount':len(items)}
    inventory=FrozenInventory()
    root=DATA/'linuxfs/runtime/db'
    with sqlite3.connect((root/'NpkDb.sqlite').as_uri()+'?mode=ro',uri=True) as npk:
        stations={major:station for major,station in npk.execute('SELECT majorNumber,stationId FROM MergedChannel WHERE minorNumber=-1')}
    with sqlite3.connect((root/'PgDb_1.sqlite').as_uri()+'?mode=ro',uri=True) as pg:
        covered={station for station, in pg.execute('SELECT DISTINCT stationId FROM showing WHERE startTime<=? AND endTime>?',(int(time.time()),int(time.time())))}
    pending=[entry['number'][0] for entry in entries if args.all or stations.get(entry['number'][0]) not in covered]
    print(f'OPENTE3_EPG_PENDING count={len(pending)} batch_limit={args.limit}',flush=True)
    for at in range(0,min(len(pending),args.limit),4):
        selected=pending[at:min(at+4,args.limit)]
        script=DATA/'jellyfin/native-epg-refresh.tcl'
        report=prepare(inventory,script,hours=3,channel_numbers=selected)
        if not report["channels"]:
            continue
        result=execute(script,timeout=90)
        if 'OPENTE3_NATIVE_EPG_COMPLETE' not in result:raise RuntimeError('Original EPG import did not complete')
        print(f'OPENTE3_EPG_BATCH channels={report["channels"]} programmes={report["programmes"]} completed={at+len(selected)}',flush=True)
        time.sleep(.25)
    if args.all and len(pending)<=args.limit:
        encoded=channel_map(entries)
        (DATA/'jellyfin/jellyfin-channel-map.tsv').write_bytes(encoded)
        session=DATA/'linuxfs/sessions'/json.loads((DATA/'viewer-session.json').read_text())['session_id']
        (session/'etc/opente3-jellyfin-channel-map.tsv').write_bytes(encoded)
        (DATA/'jellyfin/import-channels.json').write_text(json.dumps(entries,indent=2))
        print('OPENTE3_EPG_CHANNEL_IDENTITIES_UPDATED',flush=True)

if __name__=='__main__':main()
