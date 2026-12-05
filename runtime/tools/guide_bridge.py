"""Jellyfin programme cells for the unchanged native TvBus Guide renderer.

The original service supplies channel rows, sort order and navigation. This
adapter fills only rows belonging to the configured Jellyfin inventory.
"""
import argparse
from datetime import datetime,timedelta,timezone
import socket,sqlite3,struct,threading,time,uuid
from idl_wire import Codec,WireError
from jellyfin_guide import allocate_numbers
from jellyfin_source import configured_source

HEADER=struct.Struct('>5I')


def native_epg(port=11406):
    """Acknowledge unchanged native responses after PgDb has been populated."""
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as server:
        server.bind(('127.0.0.1',port))
        print(f'OPENTE3_NATIVE_GUIDE_PASSTHROUGH_READY port={port}',flush=True)
        while True:
            packet,peer=server.recvfrom(65536)
            if len(packet)<HEADER.size+16:continue
            magic,operation,sequence,client,session=HEADER.unpack_from(packet)
            if magic!=0x4f544747 or operation!=2:continue
            wire=packet[HEADER.size:]
            header=struct.unpack_from('>4I',wire)
            if len(wire)<=60000 and header==(0x12340003,0x29f3c,0x1b54fee,len(wire)-16):
                server.sendto(struct.pack('>2I',0x4f544741,sequence)+wire,peer)


class GuideData:
    def __init__(self,source):
        self.source=source;self.cache={};self.cache_lock=threading.Lock()
        self.channels={}
        self.last_overlay_stats={}
        self.refresh_channels()

    def guide_refresh_running(self):
        # Jellyfin rebuilds channels and programmes during "Refresh Guide";
        # its inventory and listings can be partial until the task finishes.
        try:
            return any(t.get('Key')=='RefreshGuide' and t.get('State')=='Running'
                       for t in self.source.client.get('ScheduledTasks'))
        except (OSError,ValueError,AttributeError):return False

    def publish_unlisted(self,identities):
        """Channels with no Jellyfin listings for the next day. The health
        helper adds them to the list the original Guide paints dimmed."""
        import json,os
        from pathlib import Path
        folder=os.environ.get('OPENTE3_TRANSLATION_DATA')
        if not folder:return
        path=Path(folder)/'live-guide-empty.json';pending=path.with_suffix('.tmp')
        pending.write_text(json.dumps({'checked_at':time.time(),'identities':sorted(identities)}))
        pending.replace(path)

    def refresh_channels(self):
        # Source checks can remove/reinstate channels while this service stays
        # running. Build a complete replacement off the input path; otherwise
        # a newly restored channel keeps "To be announced" until restart.
        if self.channels and self.guide_refresh_running():
            # Keep the current channel list; raising here aborted the whole
            # prewarm, so programme details stayed missing ("Title not
            # available") for as long as Jellyfin's Refresh Guide ran.
            return
        channels=[]
        total=None
        for offset in range(0,10000,200):
            page=self.source.channels(offset,200)
            if total is None:total=page['TotalRecordCount']
            if page['TotalRecordCount']!=total:
                raise ValueError('Channel inventory changed during refresh')
            channels.extend(page['Items'])
            if offset+len(page['Items'])>=page['TotalRecordCount']:break
        else:raise ValueError('Live channel inventory exceeds adapter bound')
        if len(channels)!=total or len({uuid.UUID(v['Id']).hex for v in channels})!=total:
            raise ValueError('Incomplete channel inventory refresh')
        entries=allocate_numbers(channels)
        self.channels={tuple(entry['number']):entry['id'] for entry in entries}
        self.entries=entries

    # The guest waits 50 ms for an adapted Guide page before it shows the
    # firmware's own rows ("To be announced"). Pages must come from memory:
    # background batches cover every channel for the next day, and a batch
    # stays usable until its replacement arrives, even if Jellyfin is slow
    # or briefly unreachable.
    STALE_SECONDS=6*3600
    PREWARM_WINDOWS=((0,8),(6,14),(12,20),(18,26))  # hours; overlap > one page

    def programs(self,ids,start,end,force=False):
        # Native requests can move by seconds. Cache bounded five-minute
        # windows so animation and repeated queries don't re-fetch EPG.
        begin=start//300*300;finish=(end+299)//300*300
        if not ids or len(ids)>20 or finish<=begin or finish-begin>28800:return []
        key=tuple(sorted(ids)),begin,finish
        # A visible page can reuse parts of the bounded background batches.
        # Keep old metadata while its next refresh is fetched off the UI path.
        if not force:
            remaining=set(ids);covered={};now=time.monotonic()
            with self.cache_lock:
                # Hourly shifted windows overlap. Insertion order can keep
                # an older empty (or obsolete positive) answer authoritative
                # for six hours after a newer complete response arrives.
                # Choose the newest covering response independently per channel.
                for (channels,left,right),(stamp,items) in sorted(self.cache.items(),key=lambda pair:pair[1][0],reverse=True):
                    if now-stamp>=self.STALE_SECONDS or left>begin or right<finish:continue
                    found=remaining.intersection(channels)
                    if not found:continue
                    for item in items:
                        if uuid.UUID(item['ChannelId']).hex not in found:continue
                        identity=item.get('Id') or (item['ChannelId'],item['StartDate'],item['EndDate'],item['Name'])
                        covered[identity]=item
                    remaining.difference_update(found)
                if not remaining:return list(covered.values())
        items=[]
        for offset in range(0,1000,200):
            page=self.source.programs(ids,datetime.fromtimestamp(begin,timezone.utc),
                datetime.fromtimestamp(finish,timezone.utc),offset,200)
            if page.get('Incomplete'):
                # Missing provider data is not evidence that its channels
                # lack listings. Keep this batch's last complete cache.
                raise ValueError('Provider guide window is incomplete')
            items.extend(page['Items'])
            if offset+len(page['Items'])>=page['TotalRecordCount']:break
        else:raise ValueError('Visible EPG window exceeds adapter bound')
        with self.cache_lock:
            if key not in self.cache and len(self.cache)>=512:
                del self.cache[min(self.cache,key=lambda key:self.cache[key][0])]
            self.cache[key]=time.monotonic(),items
        return items

    def prewarm(self,windows=None):
        self.refresh_channels()
        # Every permitted channel (bounded by the inventory limit), in API
        # batches of 20. EPG metadata only; no library scan or video request.
        start=int(time.time())//3600*3600
        ids=list(dict.fromkeys(self.channels.values()))[:1000]
        listed=set();complete=True
        for first,last in windows or self.PREWARM_WINDOWS:
            for at in range(0,len(ids),20):
                try:
                    items=self.programs(ids[at:at+20],start+first*3600,start+last*3600,force=True)
                    listed.update(uuid.UUID(item['ChannelId']).hex for item in items)
                except (OSError,ValueError,KeyError,TypeError):
                    # One offline account must not prevent later accounts'
                    # programme caches refreshing. Partial passes cannot
                    # replace the full-day empty-channel evidence either.
                    complete=False
        # No listings for any channel means the source (or its whole EPG) is
        # unavailable, not that each channel is unlisted; keep the last record.
        if windows is None and complete and listed:self.publish_unlisted([i for i in ids if i not in listed])
        # Drop batches for hours that have passed; they can never match again.
        with self.cache_lock:
            for key in [key for key in self.cache if key[2]<=start]:del self.cache[key]

    def overlay(self,request,response):
        if request.get('vGenreFilter'):return False
        now=int(time.time());start=request.get('startSecond',now);end=request.get('endSecond',start+10800)
        if end<=start or end-start>28000:return False
        owned=[];orphans=[]
        inventory=self.channels
        original_rows=response.get('vRow',[])
        for row in original_rows:
            channel=row.get('channel',{});number=channel.get('channelNumber',{})
            minor=number.get('minor',0)
            key=number.get('major'),0 if minor==65535 else minor
            identity=inventory.get(key)
            if identity:owned.append((row,identity))
            else:orphans.append(row)
        # Never remove rows. The original Guide pages through NPK's lineup and
        # asks for a fixed row count; dropping rows here left half-empty pages
        # and, for a page of channels Jellyfin no longer lists, the firmware's
        # "no channels" screen (laptop, 2026-11-26). Stale NPK channels are
        # pruned before boot; any that appear mid-session are shown dimmed.
        for row in orphans:
            channel=row.get('channel',{})
            channel['channelBits']=channel.get('channelBits',0)&~(1|2|2097152)
        filtered=bool(orphans)
        ids=list(dict.fromkeys(identity for row,identity in owned))
        programs=[]
        for offset in range(0,len(ids),20):
            programs.extend(self.programs(ids[offset:offset+20],start,end))
        cells_by_channel={identity:[] for identity in ids}
        for item in programs:
            identity=uuid.UUID(item['ChannelId']).hex
            if identity not in cells_by_channel:continue
            begin=int(datetime.fromisoformat(item['StartDate'].replace('Z','+00:00')).timestamp())
            finish=int(datetime.fromisoformat(item['EndDate'].replace('Z','+00:00')).timestamp())
            if finish<=start or begin>=end or finish<=begin:continue
            cell={'.type':'TvDbGridGuideCell','zTitle':item['Name'],
                'startSecond':begin,'endSecond':finish,'bDisplayFlag':0}
            if item.get('IsMovie') and item.get('ProductionYear',0)>1900:
                cell['movieYear']=item['ProductionYear']
            cells_by_channel[identity].append(cell)
        from live_health import read as channel_health
        availability=channel_health()
        from video_quality import read as quality_read,HD,UHD
        quality=quality_read()
        visible=[];cell_count=0;unavailable_count=0
        for row,identity in owned:
            cells=cells_by_channel.get(identity,[])
            unavailable=availability.get(identity,{}).get('available') is False
            # Every current Jellyfin channel keeps its row. Without Jellyfin
            # EPG for this window the original row/cell ("To be announced")
            # stays, and the row uses the original Guide's dimmed style, the
            # same as an unavailable stream. Display only: it still tunes.
            channel=row.get('channel',{})
            if identity in quality:
                channel['channelBits']=(channel.get('channelBits',0)&~(HD|UHD))|quality[identity]['bits']
            if unavailable or not cells:
                unavailable_count+=1
                # NPK's SUBSCRIBED bit is derived, not writable through SetBits.
                # Preserve the source record and RECEIVED flag, supplying the
                # original Guide's dimmed state at its transport boundary.
                channel['channelBits']=channel.get('channelBits',0)&~(1|2|2097152)
            if cells:
                # Keep the firmware's own per-cell state (its scheduled/recording
                # indicator flags and recording references) from the original
                # cell for the same showing; only titles/times come from Jellyfin.
                original={cell.get('startSecond'):cell for cell in row.get('vCell',[])} if native_dvr() else {}
                for cell in cells:
                    native=original.get(cell['startSecond'])
                    if native:
                        for key,value in native.items():
                            if key not in ('zTitle','startSecond','endSecond','movieYear'):cell[key]=value
                row['vCell']=sorted(cells,key=lambda cell:cell['startSecond'])
            cell_count+=len(cells);visible.append(row)
        # Rows were adapted in place; keep the firmware's order and count.
        response['vRow']=original_rows
        changed=filtered or cell_count>0 or unavailable_count>0
        self.last_overlay_stats={'input_rows':len(original_rows),'mapped_rows':len(owned),
            'output_rows':len(original_rows),'programmes':len(programs),'cells':cell_count,
            'dropped_rows':0,'unlisted_rows':len(orphans)}
        return changed


def native_dvr():
    # Native tuner DVR (experimental) only: its scheduled-recording marks.
    try:
        from setup_linux_translation import data_root
        return (data_root()/'native-tuners').is_file()
    except (ImportError,OSError):return False


def run(source,port=11406,native_sync=True):
    policy=source.client.get('Users/'+source.client.user_id).get('Policy',{})
    if policy.get('IsDisabled') or not policy.get('EnableLiveTvAccess'):
        raise ValueError('The selected Jellyfin user cannot access Live TV')
    data=GuideData(source);codec=Codec();requests={};traced=0
    from native_channel_sync import NativeChannels
    native=NativeChannels(source.client)
    def warm():
        cycle=0
        while True:
            try:
                # The next 8 hours every minute; the rest of the day every 10.
                data.prewarm(None if cycle%10==0 else data.PREWARM_WINDOWS[:1])
                if native_sync:native.sync(data.entries)
            except (ValueError,KeyError,TypeError,OSError,sqlite3.Error) as error:
                import re
                detail=re.sub(r'(?i)(api_key|token|authorization)[=:\s"]+[^\s&"]+',r'\1=REDACTED',str(error))[:160]
                print(f'OPENTE3_GUIDE_PREFETCH_FALLBACK {type(error).__name__} {detail}',flush=True)
            cycle+=1
            time.sleep(60)
    # Start before the long firmware boot; subsequent refreshes never hold
    # the native bus or its response-processing thread.
    threading.Thread(target=warm,daemon=True).start()
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as server:
        server.bind(('127.0.0.1',port))
        print(f'OPENTE3_GUIDE_BRIDGE_READY port={port} channels={len(data.channels)}',flush=True)
        while True:
            packet,peer=server.recvfrom(65536)
            if len(packet)<HEADER.size+16:continue
            magic,operation,sequence,client,session=HEADER.unpack_from(packet)
            if magic!=0x4f544747 or operation not in (1,2):continue
            wire=packet[HEADER.size:]
            started=time.perf_counter()
            try:
                value=codec.decode(wire);key=client,session
                if operation==1:
                    if value['.type']!='TvDbGridGuideQueryRequest':continue
                    if traced<20:
                        print(f'OPENTE3_GUIDE_QUERY channel={value.get("startChannel")} start={value.get("startSecond")} end={value.get("endSecond")} cells={value.get("numCellsToGet")} count={value.get("numChannelsToGet")}',flush=True)
                    if len(requests)>=512:requests={k:v for k,v in requests.items() if time.monotonic()-v[0]<30}
                    if len(requests)>=512:requests.pop(next(iter(requests)))
                    requests[key]=time.monotonic(),value
                    continue
                if value['.type']!='TvDbGridGuideQueryResponse':continue
                if traced<20:
                    print(f'OPENTE3_GUIDE_ROWS channels={[r.get("channel",{}).get("channelNumber") for r in value.get("vRow",[])]}',flush=True)
                    traced+=1
                cached=requests.pop(key,None)
                if cached and time.monotonic()-cached[0]<30 and data.overlay(cached[1],value):
                    wire=codec.encode(value)
                    stats=data.last_overlay_stats
                    print(f'OPENTE3_GUIDE_CELLS rows={len(value["vRow"])} input={stats.get("input_rows",0)} '
                        f'programmes={stats.get("programmes",0)} cells={stats.get("cells",0)} '
                        f'unlisted={stats.get("unlisted_rows",0)} bytes={len(wire)} '
                        f'elapsed_ms={(time.perf_counter()-started)*1000:.1f}',flush=True)
            except (ValueError,KeyError,TypeError,struct.error,UnicodeError,OSError,sqlite3.Error) as error:
                # A failed/offline provider leaves the native reply usable.
                print(f'OPENTE3_GUIDE_ADAPTER_FALLBACK {type(error).__name__}',flush=True)
            if operation==2 and len(wire)<=60000:
                server.sendto(struct.pack('>2I',0x4f544741,sequence)+wire,peer)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--jellyfin-mode',choices=('api','local-db'))
    cli.add_argument('--port',type=int,default=11406)
    cli.add_argument('--native-epg',action='store_true',help='preserve original replies when the native guide database is populated')
    cli.add_argument('--no-native-sync',action='store_true',help='defer native channel changes while diagnosing playback')
    args=cli.parse_args()
    if args.native_epg:native_epg(args.port)
    else:run(configured_source(args.jellyfin_mode),args.port,native_sync=not args.no_native_sync)
