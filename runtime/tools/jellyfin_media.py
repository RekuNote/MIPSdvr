"""Local MPEG-TS transport for the firmware's original IP media provider.

The host owns Jellyfin credentials and live-stream lifetime. The guest receives
only an inventory-checked channel UUID and a local URL. This supplies compressed
media; decoding, video planes and the original player are separate components.
"""
import concurrent.futures
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import shutil
import subprocess
import threading
import select
import time
from urllib.parse import urlsplit, urlencode
from app_identity import user_agent
import uuid
import json,os,sys
import sqlite3
from pathlib import Path

from jellyfin_source import configured_source


class MediaError(Exception):
    pass

class HiddenChannel(MediaError):
    pass


def connection_check(gateway):
    """Settings > Network > "Connect to the TiVo Service now" (native/phone_home.c).

    The real checks MIPSdvr depends on: the internet is reachable through the
    laptop's connection, and the Jellyfin server answers."""
    import socket
    internet = False
    for host in (('1.1.1.1', 443), ('8.8.8.8', 53)):
        try:
            socket.create_connection(host, timeout=4).close()
            internet = True
            break
        except OSError:
            pass
    jellyfin = False
    try:
        gateway.source.client.get('System/Info/Public')
        jellyfin = True
    except Exception:
        pass
    print(f'OPENTE3_CONNECTION_CHECK internet={int(internet)} jellyfin={int(jellyfin)}', flush=True)
    return internet and jellyfin


_add_server = {}
_ADD_SERVER_LOCK = threading.Lock()


def start_add_server(data, restart_soon,rename_only=False):
    import threading
    from debian_config import config_path
    from first_run import FirstRun
    with _ADD_SERVER_LOCK:
        running = _add_server.get('controller')
        if running and not running.done.is_set():
            return True
        try:
            controller = FirstRun(config_path(), data, add_server=True,rename_only=rename_only)
            server = controller.serve(navigate=False)
        except OSError as error:
            print(f'OPENTE3_ADD_SERVER_ERROR {type(error).__name__}', flush=True)
            return False
        _add_server['controller'] = controller

    def wait():
        # The physical keyboard goes to the controller while it is active, so
        # give up if the entry screen never opened.
        if not controller.done.wait(30) and not (data / 'first-run-rendered').exists():
            controller.finish()
        controller.done.wait()
        # Let the native timer observe 'done' and leave the entry screen on
        # cancellation. Closing this socket immediately stranded the form.
        time.sleep(1.5)
        server.shutdown();server.server_close()
        controller.active.unlink(missing_ok=True)
        print(f'OPENTE3_ADD_SERVER saved={int(controller.saved)}', flush=True)
        if controller.saved:
            restart_soon()
    threading.Thread(target=wait, name='Add Jellyfin Server', daemon=True).start()
    return True


def opente3_control(path):
    """Actions behind Settings > MIPSdvr. Returns True when done."""
    import threading
    from pathlib import Path
    from setup_linux_translation import data_root
    data = data_root()
    firmware = data / 'linuxfs/firmware'
    if path=='/control/app/youtube/start':
        from youtube_app import request_start
        return request_start(data)
    if path=='/control/app/netflix/start':
        from netflix_app import request_start
        return request_start(data)

    def restart_soon():
        # Let the firmware read the reply first; debian_runtime relaunches.
        threading.Timer(1.5, lambda: (data / 'debian-service-stop.flag').touch()).start()

    if path in ('/control/autoboot/disable','/control/opente3/autoboot','/control/opente3/desktop'):
        from desktop_session import request_reboot
        return request_reboot(data)
    if path.startswith('/control/host/'):
        from host_controls import open_menu
        return open_menu(path.rsplit('/',1)[1],data,firmware,restart_soon)
    import opente3_menu
    if path.startswith('/control/host-scene/'):
        from scene_visibility import event
        return event(data,path.rsplit('/',1)[1])
    if path == '/control/usb-update/prepare':
        from usb_update_state import prepare_confirmation
        return prepare_confirmation(data)
    if re.fullmatch(r'/control/usb-update/(confirm|cancel)/[0-9a-f]{32}',path):
        from usb_update_state import request_start,cancel_confirmation
        return (request_start if '/confirm/' in path else cancel_confirmation)(data,path.rsplit('/',1)[1])
    if path == '/control/opente3/battery':
        from battery_info import enabled,set_enabled
        from debian_config import read_settings
        ok=set_enabled(not enabled(read_settings()))
        if ok:opente3_menu.show(data,firmware)
        return ok
    if path == '/control/opente3/autoplay-next':
        from vod_autoplay import enabled,set_enabled
        ok=set_enabled(not enabled())
        if ok and not enabled():
            from vod_autoplay import run_directory
            try:(run_directory(data)[1]/'opente3-autoplay-enabled').unlink(missing_ok=True)
            except (OSError,ValueError):pass
        if ok:opente3_menu.show(data,firmware)
        return ok
    if path == '/control/opente3/uhd':
        from uhd import enabled,set_enabled
        ok=set_enabled(not enabled())
        if ok:opente3_menu.show(data,firmware)
        return ok
    if path == '/control/opente3/open':
        from jellyfin_server_menu import entering
        if entering():return True
        opente3_menu.show(data, firmware);return True
    if path in ('/control/opente3/local-channels','/control/opente3/desktop-pairing','/control/opente3/check-connection'):
        from appliance_settings import open_menu
        return open_menu(path.rsplit('/',1)[1],data,firmware,restart_soon)
    if path == '/control/opente3/input-arm':
        from settings_entry import arm_requested
        return arm_requested()
    if path == '/control/opente3/restore':
        opente3_menu.restore(data, firmware);return True
    if path == '/control/opente3/hide-unavailable':
        from unavailable_hides import enabled, set_enabled
        ok = set_enabled(not enabled())
        if ok:
            # The privileged channel helper applies these through NPK while
            # it is running. No firmware restart or writable live-DB edits.
            (data / 'unavailable-hides-request').touch()
            opente3_menu.show(data, firmware)
        return ok
    if path == '/control/opente3/refresh':
        import shutil
        shutil.rmtree(data / 'jellyfin/logos/original', ignore_errors=True)
        restart_soon();return True
    if path == '/control/opente3/restart':
        restart_soon();return True
    if path == '/control/opente3/add-server':
        # The original SD entry screen (native/first_run.c, armed by the
        # Settings item) talks to this controller in add mode. The software
        # restarts only when a server was saved.
        return start_add_server(data, restart_soon)
    if path == '/control/opente3/name-providers':
        return start_add_server(data,restart_soon,rename_only=True)
    if path=='/control/opente3/manage-servers' or path.startswith('/control/opente3/menu/'):
        from jellyfin_server_menu import control
        return control(path,data,firmware,restart_soon)
    from debian_config import read_settings, save_settings, managed_jellyfin_servers
    config = read_settings()
    sections = [s['section'] for s in managed_jellyfin_servers(config)]
    if path == '/control/opente3/live-tv':
        from debian_config import live_tv_source_choices
        # Include device-owned Local Channels as a TV-only source choice.
        current = config.get('livetv', 'servers', fallback='all').strip() or 'all'
        order = ['all'] + [server['section'] for server in live_tv_source_choices(config)]
        following = order[(order.index(current) + 1) % len(order)] if current in order else 'all'
        if not config.has_section('livetv'):config.add_section('livetv')
        config.set('livetv', 'servers', following)
        save_settings(config)
        restart_soon();return True
    if path.startswith('/control/opente3/remove-'):
        extra = [s for s in sections if s != 'jellyfin']
        index = int(path.rsplit('-', 1)[1]) - 1
        if not 0 <= index < len(extra):return False
        section = extra[index]
        config.remove_section(section)
        if config.get('livetv', 'servers', fallback='all') == section:
            config.set('livetv', 'servers', 'all')
        save_settings(config)
        restart_soon();return True
    return False


_live_marker_lock=threading.Lock()

def live_stream_closed(identity,owner=None):
    """Clear jellyfin/live-playing when this channel's stream ends (a channel
    change opens the next stream first, which then owns the file)."""
    from setup_linux_translation import data_root
    target = data_root() / 'jellyfin/live-playing'
    with _live_marker_lock:
        try:
            marker=target.with_name('live-playing-owner.json')
            if owner and json.loads(marker.read_text()).get('owner')!=owner:return
            if target.read_text().strip() == identity:
                target.unlink();marker.unlink(missing_ok=True)
        except (OSError,ValueError):pass


def remember_live_channel(identity,owner=None,client=None):
    """Publish the actual live source and save it once startup is confirmed."""
    import json
    from setup_linux_translation import data_root
    data = data_root()
    try:
        session = json.loads((data / 'viewer-session.json').read_text())['session_id']
        # The startup helper confirms that an eligible native tune opened.
        (data / 'jellyfin/live-tune-session').write_text(session + '\n')
        # The channel being streamed right now (boot_channel confirms its tune).
        (data / 'jellyfin/live-tune-current').write_text(identity + '\n')
        # The live channel streaming right now (cleared by its own connection).
        with _live_marker_lock:
            from live_handoff import source_fingerprint,mark_kind
            (data/'jellyfin/live-playing-owner.json').write_text(json.dumps({'owner':owner,'id':identity,'source':source_fingerprint(client),'session':session}))
            (data / 'jellyfin/live-playing').write_text(identity + '\n')
            mark_kind(data,'live',identity,owner)
        from live_selection import snapshot
        selected=next((c for c in snapshot(data)[0] if c[2]==identity),None)
        if selected:
            path=data/'linuxfs/sessions'/session/'run/opente3-live-channel'
            temporary=path.with_suffix(f'.{os.getpid()}.{threading.get_ident()}.tmp')
            temporary.write_text(f'{selected[0]} {selected[1]} {identity}\n');temporary.replace(path)
        done = data / 'jellyfin/boot-channel-session'
        if done.read_text().strip() != session:
            return
        # The firmware's own start-up tune can land just after the helper
        # finishes; ignore tunes in the first 20 s after it.
        import time
        if time.time() - done.stat().st_mtime < 20:
            return
        target = data / 'jellyfin/last-live-channel.json'
        temporary = target.with_suffix('.tmp')
        temporary.write_text(json.dumps({'id': identity}))
        temporary.replace(target)
    except (OSError, ValueError, KeyError):
        pass


def origin(url):
    value = urlsplit(url)
    return value.scheme, value.hostname, value.port or (443 if value.scheme == 'https' else 80)


def live_media_source(client,identity,info):
    """Renew a registered external IPTV source before a server can open it.

    Jellyfin can otherwise open/proxy its expired saved URL before the later
    transport resolver sees it. Only an actually renewed, same-channel signed
    URL from the owning account's registered feed can use this direct route.
    All other sources retain Jellyfin's normal resource-opening contract.
    """
    sources=info.get('MediaSources') or []
    if not sources:raise MediaError('No live media source')
    from signed_live_source import channel_id,expires,refresh_source
    original=sources[0];path=original.get('Path') or ''
    signed_id=channel_id(path);expiry=expires(path) if signed_id else None
    if signed_id and expiry is not None and expiry<=time.time()+120:
        candidate=refresh_source(path,client.url)
        renewed_expiry=expires(candidate)
        if (candidate!=path and channel_id(candidate)==signed_id and
                renewed_expiry is not None and renewed_expiry>time.time()+120):
            source=dict(original,Path=candidate,RequiresOpening=False,RequiresClosing=False)
            # PlaybackInfo can describe another consumer's existing lease.
            # This instance did not open it and must never close it.
            source.pop('LiveStreamId',None);source.pop('OpenToken',None)
            return source
    reply=client.post('LiveStreams/Open', {
        'OpenToken':original['OpenToken'],'UserId':client.user_id,
        'PlaySessionId':info['PlaySessionId'],'ItemId':identity,
        'EnableDirectPlay':True,'EnableDirectStream':True})
    source=dict(reply['MediaSource'])
    try:source['Path']=refresh_source(source['Path'],client.url)
    except Exception:
        if source.get('LiveStreamId'):
            client.post('LiveStreams/Close',liveStreamId=source['LiveStreamId'])
        raise
    return source


class LiveStream:
    def __init__(self, client, identity, ffmpeg, *, timestamp_offset=0, best=False, realtime=False):
        self.client, self.source, self.process = client, None, None
        self.manifest_server=None;self.first_read=True
        try:
            info = client.get(f'Items/{identity}/PlaybackInfo', userId=client.user_id)
            self.source = live_media_source(client,identity,info)
            path = self.source['Path']
            if urlsplit(path).scheme not in ('http', 'https'):
                raise MediaError('Unsupported live transport')
            from app_identity import version
            headers = {'User-Agent':'MIPSdvr/'+version(), **dict(self.source.get('RequiredHttpHeaders') or {})}
            if origin(path) == origin(client.url):
                headers['Authorization'] = client.authorization
            if any(not re.fullmatch(r'[A-Za-z0-9-]+', key) or '\r' in value or '\n' in value
                   for key, value in headers.items()):
                raise MediaError('Invalid media source headers')
            if urlsplit(path).path.lower().endswith('.m3u8'):
                from hls_manifest import selected_manifest,SelectionServer
                manifest=selected_manifest(path,headers,best=best)
                if manifest:
                    self.manifest_server=SelectionServer(manifest)
                    path=self.manifest_server.url
            command = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin',
                       '-rw_timeout', '15000000']
            if headers:
                command += ['-headers', ''.join(f'{key}: {value}\r\n' for key, value in headers.items())]
            if urlsplit(path).path.lower().endswith('.m3u8'):
                # Segment servers can close an idle HTTP connection between
                # playlist refreshes. Open each HLS request independently.
                command += ['-http_persistent','0']
            # Native DVR tuners need broadcast cadence: HLS demux can otherwise
            # deliver many PCR seconds in one burst and break the firmware's
            # stream clock. Ordinary IP playback is paced by the decoder.
            if realtime:command += ['-re']
            # A live input already has its source clock. The virtual decoder
            # supplies output pacing and bounded TCP backpressure; -re adds
            # a second clock which can stall at live timestamp transitions.
            # Live TV must supply a video track. Optional video mapping lets
            # a transient audio-only HLS rendition fill a Playpump forever
            # without the firmware ever starting its video decoder.
            command += ['-i', path, '-map', '0:v:0', '-map', '0:a:0?', '-c', 'copy',
                        '-mpegts_flags', '+resend_headers'+('+initial_discontinuity' if timestamp_offset else ''),
                        '-output_ts_offset',str(timestamp_offset),'-f', 'mpegts', 'pipe:1']
            # FFmpeg diagnostics may contain signed source URLs. Never send
            # them to the console, guest, logs or HTTP error response.
            self.progress={};self.warning_counts={}
            command[command.index('-loglevel')+1]='warning'
            command+=['-progress','pipe:2','-stats_period','1']
            from media_process import owned_command
            self.process = subprocess.Popen(owned_command(command), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.progress_thread=threading.Thread(target=self._progress,daemon=True);self.progress_thread.start()
        except Exception:
            self.close()
            raise

    def _progress(self):
        allowed={'frame','fps','out_time_us','out_time_ms','dup_frames','drop_frames','total_size','speed'}
        if sys.platform=='linux':
            from setup_linux_translation import data_root
            folder=Path(os.environ.get('OPENTE3_TRANSPORT_STATUS_DIR') or data_root())
        else:folder=Path('D:/OpenTE3-Translation')
        for raw in self.process.stderr:
            line=raw.decode('ascii',errors='replace').strip()
            key,separator,value=line.partition('=')
            if separator and key in allowed and re.fullmatch(r'[0-9.\-+xNA/ ]{1,48}',value):
                self.progress[key]=value
            elif line.startswith('progress='):
                (folder/'live-transport.status.json').write_text(json.dumps({
                    'observed_at':time.monotonic(),'progress':self.progress,'warnings':self.warning_counts},indent=2))
            else:
                # Count only known failure categories. Raw FFmpeg stderr can
                # contain signed URLs or HTTP credentials and is never saved.
                lower=line.lower()
                for category,needle in (('timestamp','non-monoton'),('dts','dts'),
                    ('http','http error'),('corrupt','corrupt'),('segment','failed to open segment'),
                    ('connection','connection'),('invalid','invalid data'),
                    ('keepalive','keepalive'),('timeout','timed out'),
                    ('http_401','401 unauthorized'),('http_403','403 forbidden'),('http_404','404 not found'),
                    ('io','input/output error'),('invalid_argument','invalid argument'),
                    ('playlist','failed to reload playlist'),('startup','error opening input')):
                    if needle in lower:self.warning_counts[category]=self.warning_counts.get(category,0)+1

    def read(self):
        # Bound an upstream that never delivers packets, including protocols
        # whose nested input ignores rw_timeout. Kill only this stream process.
        if sys.platform=='linux':
            deadline=time.monotonic()+(getattr(self,'opening_timeout',8) if getattr(self,'first_read',True) else 25)
            while not select.select([self.process.stdout],[],[],.1)[0]:
                bad=sum(getattr(self,'warning_counts',{}).get(key,0) for key in ('http_401','http_403','http_404'))
                if time.monotonic()>=deadline or getattr(self,'first_read',True) and bad>=4:
                    self._read_timeout();return b''
            result=self.process.stdout.read1(65536)
            if result:self.first_read=False
            return result
        timer = threading.Timer(25, self._read_timeout)
        timer.start()
        try:
            result=self.process.stdout.read1(65536)
            if not result:
                try:self.process.wait(timeout=.5)
                except subprocess.TimeoutExpired:pass
            return result
        finally:
            timer.cancel()

    def _kill(self):
        if self.process and self.process.poll() is None:
            try:
                self.process.kill()
            except OSError:
                pass

    def _read_timeout(self):
        self.read_timed_out=True
        self._kill()

    def close(self):
        self._kill()
        if self.process:
            self.process.wait()
            if getattr(self,'progress_thread',None):self.progress_thread.join(timeout=2)
            if self.process.stderr:self.process.stderr.close()
            self.process.stdout.close()
            self.process = None
        if getattr(self,'manifest_server',None):
            self.manifest_server.close();self.manifest_server=None
        source, self.source = self.source, None
        if source and source.get('LiveStreamId'):
            self.client.post('LiveStreams/Close', liveStreamId=source['LiveStreamId'])


# Byte-addressed virtual transport for the original ffmpeg media provider's
# "seekmode=byte-range" (IDA: TvFfMpegPluginDemuxer::SeekInternal 0x1679c
# seeks to bitrate*position_ms with AVSEEK_FLAG_BYTE). The firmware URI and
# this gateway share one constant rate, so a requested byte offset maps back to
# a media time. It is an upper bound on real MPEG-TS rates so the advertised
# length never truncates the remux. Live TV does not use this.
VOD_BYTES_PER_MS = 4000


# (server, disc item) -> (expiry, (plain item, sources)) after a disc-index miss.
_disc_fallbacks={}


SLOW_SERVER_VIDEO_BITRATE=4_000_000
# A busy server can need over 15 seconds to start converting a disc image.
TRANSCODE_OPEN_SECONDS=45
LINK_PROBE_BYTES,LINK_PROBE_SECONDS,LINK_RATE_TTL=6<<20,4,600
_link_rates={}


# (server, item) -> expiry, after a server accepted a conversion but sent nothing.
_conversion_failures={}


# (server, item) -> expiry, after the original file would not open directly.
_direct_failures={}


def try_another_way(stream):
    """Remember how a film failed to open; True when the other way can help."""
    key=getattr(stream,'conversion',None)
    if key:
        _conversion_failures[key]=time.monotonic()+600
        return not stream.converting_disc and key not in _direct_failures
    key=getattr(stream,'direct',None)
    if not key or key in _conversion_failures:return False
    _direct_failures[key]=time.monotonic()+600
    return True


def source_bitrate(source):
    ticks,size=int(source.get('RunTimeTicks') or 0),int(source.get('Size') or 0)
    return int(size*8/(ticks/1e7)) if ticks and size else int(source.get('Bitrate') or 0)


def link_rate(client,identity,source,needed=0):
    """Bits per second this server really delivers for this file, or None.

    Only an actual slow read counts: a refusal or other error returns None and
    leaves the normal playback path to report it.
    """
    from urllib.request import Request,urlopen
    key=client.url,identity
    # Another film's result settles this one only when it isn't close.
    for place,decisive in ((key,lambda rate:True),(client.url,lambda rate:not needed*.6<rate<needed*2)):
        known=_link_rates.get(place)
        if known and known[0]>time.monotonic() and decisive(known[1]):return known[1]
    start=int(source.get('Size') or 0)//2;query=urlencode({'static':'true','mediaSourceId':source['Id']})
    request=Request(f'{client.url}/Videos/{identity}/stream?{query}',
        headers={'Authorization':client.authorization,'User-Agent':user_agent(),'Range':f'bytes={start}-{start+LINK_PROBE_BYTES-1}'})
    count=0;first=None;last=None
    try:
        with urlopen(request,timeout=LINK_PROBE_SECONDS+2) as response:
            if response.status!=206:return None
            while count<LINK_PROBE_BYTES:
                data=response.read1(65536)
                if not data:break
                last=time.monotonic()
                if first is None:first=last;continue
                count+=len(data)
                elapsed=last-first
                if elapsed>LINK_PROBE_SECONDS or elapsed>1.5 and count*8/elapsed<needed*.5:break
    except TimeoutError:pass
    except OSError as error:
        if not isinstance(getattr(error,'reason',None),TimeoutError):return None
    rate=int(count*8/max(last-first,.001)) if count else 0
    _link_rates[key]=_link_rates[client.url]=(time.monotonic()+LINK_RATE_TTL,rate)
    return rate


def too_fast_for_link(client,identity,source):
    """True when the original file needs more than its server can send."""
    needed=source_bitrate(source)
    if needed<=1.5*SLOW_SERVER_VIDEO_BITRATE or source.get('SupportsTranscoding') is False:return False
    if not int(source.get('Size') or 0) or not str(client.url).startswith(('http://','https://')):return False
    rate=link_rate(client,identity,source,needed)
    if rate is None or rate>=1.3*needed:return False
    print(f'OPENTE3_MEDIA_SLOW_LINK needed_mbit={needed/1e6:.1f} link_mbit={rate/1e6:.1f} using=server_transcode',flush=True)
    return True


def plain_sibling(client,identity,expected=0):
    """(id, sources) of another version of this movie/episode on the same
    server whose media is not a disc image, preferring the largest file."""
    from library_transport import disc_image
    item=client.get(f'Items/{identity}',userId=client.user_id)
    kind=item.get('Type');name=item.get('Name')
    if kind not in ('Movie','Episode') or not name:return None
    query=dict(userId=client.user_id,searchTerm=name,includeItemTypes=kind,recursive='true',limit=40,fields='MediaSources,ProductionYear')
    best=None
    for row in client.get('Items',**query).get('Items') or []:
        if row.get('Id')==item.get('Id') or row.get('Name')!=name:continue
        if item.get('ProductionYear') and row.get('ProductionYear')!=item.get('ProductionYear'):continue
        if kind=='Episode' and (row.get('SeriesName'),row.get('ParentIndexNumber'),row.get('IndexNumber'))!=(item.get('SeriesName'),item.get('ParentIndexNumber'),item.get('IndexNumber')):continue
        # The search already returns media sources; a slow server's
        # PlaybackInfo (which probes files) can take over 15 seconds.
        sources=row.get('MediaSources') or []
        if not sources or disc_image(sources[0]):continue
        size=int(sources[0].get('Size') or 0)
        if size<64<<20:continue  # clips, samples and empty stream files
        # Prefer a version whose known runtime matches the title's; folders of
        # loose disc clips have many unrelated files under the same name.
        runtime=int(sources[0].get('RunTimeTicks') or row.get('RunTimeTicks') or 0)
        expected=expected or int(item.get('RunTimeTicks') or 0)
        match=(2 if abs(runtime-expected)<=expected*.2 else 0) if expected and runtime else 1
        if runtime and size*8/(runtime/1e7)>1.5*SLOW_SERVER_VIDEO_BITRATE:continue  # too fast for a slow server
        rank=(match,size)
        if best is None or rank>best[0]:best=(rank,row['Id'],sources)
    # With a known title runtime, only a matching full-length version counts.
    return (best[1],best[2]) if best and best[0][0]>=(2 if expected else 1) else None


class LibraryStream(LiveStream):
    """User-authorized library media, remuxed without a second video decode."""
    def __init__(self,client,identity,ffmpeg,start_ms=0,*,native_controls=True):
        self.client,self.source,self.process=client,None,None
        self.disc_reader=None
        self.duration_ms=0
        # A remote library file can need a Range/header probe before FFmpeg
        # emits its first packet. Keep live tuning's short deadline, but allow
        # the existing bounded file-read budget for a library opening too.
        self.opening_timeout=25
        try:
            from jellyfin_downloads import Downloads
            from types import SimpleNamespace
            downloads=Downloads();local=downloads.file(identity)
            if local:
                row=downloads.read(identity)
                sources=[{**row['media_source'],'_local_path':str(local)}]
                client=SimpleNamespace(url='opentivo-local://download',authorization='',user_id='local')
                self.client=client
            else:
                info=getattr(client,'steady_get',client.get)(f'Items/{identity}/PlaybackInfo',userId=client.user_id)
                sources=info.get('MediaSources') or []
            if not sources:raise MediaError('No library media source')
            from library_transport import disc_image,disc_tracks
            import playable_formats
            disc=disc_image(sources[0]);self.converting_disc=bool(disc)
            remembered=None if local else _disc_fallbacks.get((client.url,identity))
            slow_transcode=False
            if disc and remembered and remembered[0]>time.monotonic():
                # The firmware retries an open that took too long; go straight
                # to what this disc already fell back to.
                if remembered[1]=='transcode':slow_transcode=True
                else:identity,sources=remembered[1]
                disc=None
            elif not local and not getattr(client,'pc_library',False) and (
                    disc or _conversion_failures.get((client.url,identity),0)<time.monotonic()) and (
                    _direct_failures.get((client.url,identity),0)>time.monotonic() or
                    playable_formats.server_should_convert(sources[0]) or disc and playable_formats.needs_video(sources[0]) or
                    str(sources[0].get('IsoType') or '').lower()=='dvd' or too_fast_for_link(client,identity,sources[0])):
                self.converting_disc=bool(disc);slow_transcode=True;disc=None
            track_source=sources[0]
            if disc:
                # Validate the selected playlist before publishing native menu
                # labels, including languages missing from server metadata.
                from bluray_stream import BluRayInput,BluRayError
                from disc_track_mapping import map_tracks,enrich_languages,input_options as disc_input_options,video_options as disc_video_options
                reader_options={'start_ms':start_ms}
                if local:reader_options['local_path']=local
                try:
                    self.disc_reader=BluRayInput(client,identity,sources[0],**reader_options)
                    self.disc_reader.open()
                    disc_mapping=map_tracks(sources[0],self.disc_reader.metadata)
                    track_source=enrich_languages(sources[0],self.disc_reader.metadata)
                except BluRayError as error:
                    # A slow server can miss the disc-index budget. Play the
                    # same title's non-disc version from that server instead
                    # of leaving the player on the previous (live) picture.
                    if local:raise
                    try:sibling=plain_sibling(client,identity,int(sources[0].get('RunTimeTicks') or 0))
                    except (OSError,ValueError):sibling=None
                    choice=sibling or 'transcode'
                    print(f'OPENTE3_MEDIA_DISC_FALLBACK reason={error} using={"plain" if sibling else "server_transcode"}',flush=True)
                    _disc_fallbacks[(client.url,identity)]=(time.monotonic()+6*3600,choice)
                    if self.disc_reader:self.disc_reader.close()
                    self.disc_reader=None;disc=None
                    if sibling:identity,sources=sibling
                    else:slow_transcode=True
                    track_source=sources[0]
            from jellyfin_tracks import Tracks
            self.tracks=Tracks(client,identity,disc_tracks(track_source) if disc or slow_transcode else playable_formats.delivered(track_source),native_controls=native_controls)
            self.duration_ms=playable_formats.dvd_duration_ms(sources[0])
            query=urlencode({'static':'true','mediaSourceId':sources[0]['Id']})
            path=str(local) if local else f'{client.url}/Videos/{identity}/stream?{query}'
            server_overlay=self.tracks.server_overlay()
            server_transport=disc or server_overlay or slow_transcode
            if disc:
                # Libbluray chooses the branching title and seeks its timeline.
                # Only its M2TS output reaches FFmpeg, never the raw ISO bytes.
                path='pipe:0'
            elif slow_transcode:
                # The server reads its own disc image; send a stream sized for
                # a slow link instead of the original Blu-ray bit rate.
                query=urlencode({'static':'false','mediaSourceId':sources[0]['Id'],
                    'videoCodec':'h264','audioCodec':'aac','startTimeTicks':start_ms*10_000,
                    'allowVideoStreamCopy':'false','videoBitRate':SLOW_SERVER_VIDEO_BITRATE,
                    'audioBitRate':192_000,'maxAudioChannels':2,
                    # Jellyfin doubled a 23.976p disc to 47.95 fps, which the
                    # player could not keep up with; keep the film rate.
                    'maxFramerate':30,**self.converted_tracks(sources[0])})
                self.opening_timeout=TRANSCODE_OPEN_SECONDS
                from read_ahead import ReadAhead
                self.disc_reader=ReadAhead(f'{client.url}/Videos/{identity}/stream.ts?{query}',client.authorization,TRANSCODE_OPEN_SECONDS,user_agent())
                self.conversion=(client.url,identity)
                self.disc_reader.open();path='pipe:0'
            elif server_overlay:
                query=urlencode({'static':'false','mediaSourceId':sources[0]['Id'],
                    'videoCodec':'h264','audioCodec':'aac','subtitleMethod':'Encode',
                    'subtitleStreamIndex':self.tracks.choice[1],'startTimeTicks':start_ms*10_000,
                    'allowVideoStreamCopy':'false','videoBitRate':12_000_000})
                path=f'{client.url}/Videos/{identity}/stream.ts?{query}'
            seek=[]
            if start_ms>0:
                # Input seek through Jellyfin's static Range transport; keep
                # the original timeline so the player's PTS position is right.
                seconds=format(start_ms/1000,'.3f')
                seek=([] if server_transport else ['-ss',seconds],['-output_ts_offset',seconds])
            video_mapping=disc_mapping.video_mapping() if disc else self.tracks.video_mapping()
            if disc:
                video_options=disc_video_options(self.tracks,disc_mapping,start_ms)
                if '-filter_complex' in video_options:
                    # Keep video first so native AAC remains output PID257.
                    # Mapping the audio before a filtered video changes PIDs.
                    mapped=video_options.index('-map')
                    video_mapping=video_options[mapped:mapped+2]
                    video_options=video_options[:mapped]+video_options[mapped+2:]
            elif slow_transcode and self.server_subtitle:video_mapping,video_options=['-map','0:v:0?'],['-c:v','copy']
            elif getattr(client,'pc_library',False) and not self.tracks.choice[0]:
                video_options=['-c:v','libx264','-preset','veryfast','-crf','20','-pix_fmt','yuv420p','-threads','2']
            else:
                try:video_options=self.tracks.video_options(start_ms)
                except (OSError,ValueError) as error:
                    # A missing subtitle file must not stop the film.
                    print('OPENTE3_MEDIA_SUBTITLES_SKIPPED '+type(error).__name__,flush=True)
                    video_options=['-c:v','copy']
                if video_options==['-c:v','copy'] and not server_transport and playable_formats.needs_video(sources[0]):
                    video_options=playable_formats.local_video_options()
            if not (local or server_transport or getattr(client,'pc_library',False)):
                from read_ahead import BufferedFile
                self.file_buffer=BufferedFile(path,client.authorization,user_agent());path=self.file_buffer.address
                if sources[0].get('SupportsTranscoding') is not False:self.direct=(client.url,identity)
                self.opening_timeout=35
            from media_process import owned_command
            self.process=subprocess.Popen(owned_command([ffmpeg,'-hide_banner','-loglevel','error','-nostdin',
                *(['-rw_timeout','35000000'] if getattr(self,'file_buffer',None) else [] if local or disc or slow_transcode else ['-rw_timeout','15000000','-headers','Authorization: '+client.authorization+'\r\n']),
                # AVI files can leave out the times that a transport stream needs.
                *(['-fflags','+genpts'] if not server_transport and str(sources[0].get('Container') or '').lower()=='avi' else []),
                '-re',*(seek[0] if seek else []),*(disc_input_options() if disc else ['-f','mpegts','-probesize','33554432','-analyzeduration','30000000'] if slow_transcode else []),'-i',path,*video_mapping,
                *(disc_mapping.audio_mapping() if disc else ['-map','0:a?']),*video_options,
                *(['-c:a','aac'] if disc or getattr(client,'pc_library',False) else
                  ['-c:a','copy'] if server_transport else playable_formats.audio_options(sources[0])),
                *(['-b:a','192k','-ac','2'] if disc else []),
                *(seek[1] if seek else []),
                '-mpegts_flags','+resend_headers+initial_discontinuity','-f','mpegts','pipe:1',
                '-progress','pipe:2','-stats_period','1']),stdin=self.disc_reader.stdout if self.disc_reader else subprocess.DEVNULL,
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if self.disc_reader:self.disc_reader.release_stdout()
            self.progress={};self.warning_counts={}
            self.progress_thread=threading.Thread(target=self._progress,daemon=True);self.progress_thread.start()
        except Exception:
            self.close();raise

    def converted_tracks(self,source):
        """Ask for the audio the menu shows and any picture subtitles drawn in."""
        from library_transport import audio_stream
        query={};audio=audio_stream(source);subtitle=self.tracks.selected_stream()
        if audio is not None and type(audio.get('Index')) is int:query['audioStreamIndex']=audio['Index']
        self.server_subtitle=bool(subtitle and not self.tracks.text_stream(subtitle))
        if self.server_subtitle:query.update(subtitleMethod='Encode',subtitleStreamIndex=int(subtitle['Index']))
        return query

    def _kill(self):
        try:super()._kill()
        finally:
            for reader in (getattr(self,'disc_reader',None),getattr(self,'file_buffer',None)):
                if reader:reader.close()

    def read(self):
        result=super().read()
        reader=getattr(self,'disc_reader',None)
        if not result and reader and not reader.clean_eof:
            # A server/range/playlist failure can leave FFmpeg with a valid
            # final packet. It must not become a clean natural-end witness.
            raise MediaError('Disc transport did not finish cleanly')
        return result


class MediaGateway:
    def __init__(self, source, ffmpeg, stream_factory=LiveStream):
        self.source, self.ffmpeg, self.stream_factory = source, ffmpeg, stream_factory
        # A channel change opens the new stream before the old one has gone,
        # and a health probe can hold a slot for seconds. With two slots and
        # a non-blocking live acquire, that combination answered the tune with
        # 503 and the player stayed black (laptop, 2026-11-26).
        self.lock, self.slots = threading.Lock(), threading.BoundedSemaphore(3)
        self.channels, self.refreshed = set(), 0
        threading.Thread(target=self.recheck_unavailable,daemon=True).start()

    def probe_channel(self,identity):
        """Require a decoded video frame before declaring an upstream healthy."""
        import io
        from media_av import av
        stream=None
        try:
            stream=self.stream_factory(self.source.client_for(identity),identity,self.ffmpeg)
            deadline=time.monotonic()+12
            class Input(io.RawIOBase):
                def __init__(self):self.pending=bytearray()
                def readable(self):return True
                def read(self,size=-1):
                    if time.monotonic()>deadline:raise TimeoutError()
                    if not self.pending:
                        stream.first_read=True
                        self.pending.extend(stream.read())
                    count=len(self.pending) if size<0 else min(size,len(self.pending))
                    result=bytes(self.pending[:count]);del self.pending[:count]
                    return result
            with av.open(Input(),format='mpegts',options={'probesize':'32768','analyzeduration':'500000'}) as container:
                for frame in container.decode(video=0):
                    from video_quality import observe
                    observe(identity,frame.width,frame.height)
                    return True
            return False
        finally:
            if stream:
                try:stream.close()
                except Exception:pass

    def recheck_unavailable(self):
        from live_health import read,mark,next_probe
        time.sleep(10)
        turn=0
        while True:
            try:
                # Refresh the user-authorized inventory; never probe arbitrary IDs.
                with self.lock:inventory=list(self.channels)
                if not inventory:
                    page=self.source.channels(0,1)
                    if page.get('Items'):self.permitted(uuid.UUID(page['Items'][0]['Id']).hex)
                    with self.lock:inventory=list(self.channels)
                identity,next_turn=next_probe(inventory,read(),time.time(),turn)
                if identity is not None and self.slots.acquire(blocking=False):
                    try:
                        turn=next_turn
                        if self.permitted(identity):
                            healthy=False
                            for attempt in range(2):
                                try:healthy=self.probe_channel(identity)
                                except Exception:healthy=False
                                if healthy:break
                            if not healthy:
                                # A stopped/unreachable Jellyfin is an outage, not a bad
                                # channel: marking it greyed (and auto-hid) every channel.
                                try:self.source.channels(0,1)
                                except Exception:
                                    print('OPENTE3_CHANNEL_HEALTH_SOURCE_DOWN',flush=True);time.sleep(10);continue
                            mark(identity,healthy,'probe')
                    finally:self.slots.release()
            except Exception as error:
                print('OPENTE3_CHANNEL_HEALTH_WAIT category='+type(error).__name__,flush=True)
            time.sleep(2)

    def permitted(self, identity):
        with self.lock:
            if time.monotonic() - self.refreshed > 20:
                # Per server: its user's policy must allow Live TV (MultiSource
                # channels() already covers only the chosen Live TV servers).
                allowed_clients = set()
                for _, src in getattr(self.source, 'sources', [(None, self.source)]):
                    try:policy = src.client.get('Users/' + src.client.user_id).get('Policy', {})
                    except (OSError,ValueError):continue
                    if not policy.get('IsDisabled') and policy.get('EnableLiveTvAccess'):
                        allowed_clients.add(id(src.client))
                channels = set()
                if allowed_clients:
                    for offset in range(0, 10000, 200):
                        page = self.source.channels(offset, 200)
                        for item in page['Items']:
                            owner=self.source.client_for(item['Id'])
                            if id(owner) in allowed_clients:channels.add(uuid.UUID(item['Id']).hex)
                        if offset + len(page['Items']) >= page['TotalRecordCount']:
                            break
                    else:
                        raise MediaError('Channel inventory exceeds transport bound')
                self.channels, self.refreshed = channels, time.monotonic()
            return identity in self.channels

    def permitted_library(self,identity):
        from jellyfin_downloads import Downloads
        if Downloads().file(identity):return True
        client=self.library_client(identity)
        get=getattr(client,'steady_get',client.get)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            account=pool.submit(get,'Users/'+client.user_id)
            wanted=pool.submit(get,f'Users/{client.user_id}/Items/{identity}')
        policy=account.result().get('Policy',{})
        if policy.get('IsDisabled') or not policy.get('EnableMediaPlayback',True):return False
        # Resolve through the selected user's authenticated item endpoint,
        # including when metadata is configured to use local-db mode.
        item=wanted.result()
        return item.get('Type') in ('Movie','Episode','Video','Recording') and uuid.UUID(item['Id']).hex==identity

    def library_client(self,identity):
        from desktop_libraries import Bridge
        if Bridge.known(identity):
            from desktop_library_playback import Client
            return Client(identity)
        return self.source.client_for(identity)

    def visible_live(self,identity):
        from live_selection import allowed
        from setup_linux_translation import data_root
        try:
            data=data_root()
            if allowed(data,identity):return True
        except (OSError,ValueError,sqlite3.Error):pass
        return False  # never stream while the visibility check is unavailable

    def next_live(self,identity):
        from live_selection import following
        from setup_linux_translation import data_root
        try:return following(data_root(),identity)
        except (OSError,ValueError,sqlite3.Error):return None

    def handler(self):
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                if self.path=='/control/host/bind-input':
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<=length<=2048:self.send_error(400);return
                    from host_controls import bind_input
                    try:done=bind_input(json.loads(self.rfile.read(length)))
                    except (ValueError,KeyError):done=False
                    body=b'ok\n' if done else b'ignored\n'
                    self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
                if self.path=='/control/opente3/list-action':
                    from jellyfin_server_menu import native_request
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<=length<=128:self.send_error(400);return
                    try:body=native_request(self.path,self.rfile.read(length))
                    except (ValueError,KeyError,IndexError):self.send_error(400);return
                    self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
                # Native Settings > MIPSdvr (native/settings_autoboot.c,
                # tools/opente3_menu.py). Only reachable from the translated
                # firmware's own network namespace via slirp.
                routes = ('/control/autoboot/disable', '/control/opente3/open', '/control/opente3/restore',
                          '/control/opente3/hide-unavailable', '/control/opente3/refresh',
                          '/control/opente3/restart', '/control/opente3/autoboot', '/control/opente3/desktop', '/control/opente3/battery','/control/opente3/uhd',
                          '/control/opente3/add-server', '/control/opente3/name-providers','/control/opente3/live-tv',
                          '/control/opente3/manage-servers','/control/opente3/autoplay-next',
                          '/control/opente3/local-channels','/control/opente3/desktop-pairing',
                          '/control/opente3/input-arm','/control/opente3/check-connection',
                          *[f'/control/opente3/menu/{n}' for n in range(10)],
                          *[f'/control/opente3/remove-{n}' for n in range(1, 6)],
                          '/control/connection-check','/control/usb-update/prepare','/control/app/youtube/start','/control/app/netflix/start',
                          *['/control/host-scene/'+kind for kind in ('atlas-enter','guide-request','guide-enter','guide-exit')],
                          *['/control/host/'+kind for kind in ('discovery','lights','storage','remote')])
                if self.path not in routes and not re.fullmatch(r'/control/usb-update/(confirm|cancel)/[0-9a-f]{32}',self.path):
                    self.send_error(404);return
                done = False
                try:
                    done = (connection_check(gateway) if self.path == '/control/connection-check'
                            else opente3_control(self.path))
                except Exception as error:
                    print(f'OPENTE3_CONTROL_ERROR path={self.path} {type(error).__name__}', flush=True)
                print(f'OPENTE3_CONTROL path={self.path} ok={int(done)}', flush=True)
                body = b'ok\n' if done else b'failed\n'
                self.send_response(200 if done else 500)
                self.send_header('Content-Type', 'text/plain')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Connection', 'close')
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path in ('/app/youtube/icon-32.png','/app/youtube/icon.png',
                                 '/app/youtube/wordmark-normal-112.png','/app/youtube/wordmark-focused-112.png'):
                    from youtube_package import INSTALL,available
                    if not available() or not (INSTALL/'youtube.png').is_file():self.send_error(404);return
                    from youtube_app import icon_png,wordmark_png
                    body=(wordmark_png(self.path.endswith('wordmark-focused-112.png'))
                          if '/wordmark-' in self.path else icon_png())
                    self.send_response(200);self.send_header('Content-Type','image/png')
                    self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
                if self.path in ('/control/opente3/list-mode','/control/opente3/list-wire'):
                    from jellyfin_server_menu import native_request
                    body=native_request(self.path)
                    self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
                match = re.fullmatch(r'/(live|vod)/([0-9a-f]{32})\.ts', self.path)
                if not match:
                    self.send_error(404)
                    return
                try:
                    kind,identity=match.groups();arrived=time.monotonic()
                    allowed = gateway.permitted(identity) if kind=='live' else gateway.permitted_library(identity)
                except Exception as error:
                    print(f'OPENTE3_MEDIA_INVENTORY_ERROR {type(error).__name__}', flush=True)
                    self.send_error(503)
                    return
                if not allowed:
                    self.send_error(404)
                    return
                if kind=='live':
                    if not gateway.visible_live(identity):
                        self.send_error(403,'Channel hidden or unavailable');return
                    from live_health import unavailable
                    if unavailable(identity):
                        print('OPENTE3_MEDIA_UNAVAILABLE kind=live',flush=True)
                        self.send_error(503,'Channel temporarily unavailable');return
                    live_owner=uuid.uuid4().hex
                # A byte-range seek closes the old connection and opens a new
                # one immediately; give the departing reader time to release.
                # Wait for the previous stream or a health probe to finish
                # rather than refusing the viewer's tune outright.
                if not gateway.slots.acquire(timeout=5 if kind=='vod' else 10):
                    print(f'OPENTE3_MEDIA_BUSY kind={kind}',flush=True)
                    self.send_error(503)
                    return
                try:
                    from live_handoff import mark_kind
                    from setup_linux_translation import data_root
                    request_owner=live_owner if kind=='live' else uuid.uuid4().hex
                    if not mark_kind(data_root(),kind,identity,request_owner,new_request=True):
                        raise MediaError('Playback state unavailable')
                    if kind=='live':remember_live_channel(identity,live_owner,gateway.source.client_for(identity))
                except Exception as error:
                    gateway.slots.release()
                    print('OPENTE3_MEDIA_STATE_ERROR '+type(error).__name__,flush=True)
                    self.send_error(503,'Playback state unavailable');return
                first_byte=0;range_requested=False
                if kind=='vod':
                    wanted=re.fullmatch(r'bytes=(\d{1,15})-(\d{0,15})',(self.headers.get('Range') or '').strip())
                    if wanted:first_byte=int(wanted.group(1));range_requested=True
                stream, sent = None, False
                autoplay_proof=None
                byte_count=0;started=time.monotonic();ending='eof'
                # A paused/buffering firmware player can apply TCP pressure
                # for longer than 15 seconds. A write timeout here turned
                # that normal pressure into a false EOF in its demuxer.
                self.connection.settimeout(None)
                try:
                    factory=gateway.stream_factory if kind=='live' else LibraryStream
                    offset=0.;short_sessions=0;reconnections=0;remaining=None
                    while True:
                        options={'timestamp_offset':offset} if reconnections else {}
                        if kind=='vod':options={'start_ms':first_byte//VOD_BYTES_PER_MS}
                        for opening_attempt in range(6 if kind=='live' else 2):
                            try:
                                from jellyfin_downloads import Downloads
                                local=kind=='vod' and Downloads().file(identity)
                                client=None if local else gateway.library_client(identity) if kind=='vod' else gateway.source.client_for(identity)
                                stream = factory(client, identity, gateway.ffmpeg,**options)
                                first = stream.read()
                                if kind=='live' and not gateway.visible_live(identity):
                                    raise HiddenChannel('Channel became hidden before playback')
                                if not first or any(first[index] != 0x47 for index in range(0, min(len(first), 188 * 8), 188)):
                                    raise MediaError('Live source did not deliver MPEG-TS')
                                if kind=='vod':
                                    try:
                                        from vod_autoplay import begin
                                        autoplay_proof=begin(data_root(),identity,request_owner,client,
                                            stream.duration_ms,first_byte//VOD_BYTES_PER_MS)
                                    except (OSError,ValueError,KeyError):autoplay_proof=None
                                break
                            except Exception as error:
                                warnings=dict(getattr(stream,'warning_counts',{}))
                                print(f'OPENTE3_MEDIA_OPEN_RETRY attempt={opening_attempt+1} error={type(error).__name__}{getattr(error,"code","")} warnings={json.dumps(warnings)}',flush=True)
                                failed=stream
                                if stream:stream.close();stream=None
                                if kind=='vod' and not opening_attempt and not sent and try_another_way(failed):continue
                                if kind!='live' or opening_attempt==5 or not gateway.permitted(identity):raise
                                if isinstance(error,HiddenChannel) or opening_attempt%2:
                                    if not isinstance(error,HiddenChannel):
                                        from live_health import mark
                                        mark(identity,False,'upstream')
                                    target=gateway.next_live(identity)
                                    if not target or target[2]==identity:raise
                                    identity=target[2];remember_live_channel(identity,live_owner,gateway.source.client_for(identity))
                                time.sleep(.25)
                        if not sent:
                            total=VOD_BYTES_PER_MS*getattr(stream,'duration_ms',0) if kind=='vod' else 0
                            if total and range_requested:
                                self.send_response(206)
                                self.send_header('Content-Range',f'bytes {first_byte}-{total-1}/{total}')
                            else:
                                self.send_response(200)
                            if total:
                                # Advertise a byte-addressable resource so the
                                # firmware's libavformat http reader can seek.
                                remaining=total-first_byte
                                self.send_header('Accept-Ranges','bytes')
                                self.send_header('Content-Length',str(remaining))
                            self.send_header('Content-Type', 'video/mp2t')
                            self.send_header('Cache-Control', 'no-store')
                            self.send_header('Connection', 'close')
                            self.end_headers()
                            sent = True
                            print('OPENTE3_MEDIA_'+kind.upper()+'_OPENED first_bytes_seconds='+format(time.monotonic()-started,'.3f')+f' checks_seconds={started-arrived:.1f}'+
                                  (f' start_ms={first_byte//VOD_BYTES_PER_MS} range={int(range_requested)}' if kind=='vod' else ''), flush=True)
                        if kind=='live':
                            from live_health import mark
                            mark(identity,True,'transport')
                            from video_quality import observe_source
                            observe_source(identity,stream.source)
                        visibility_checked=0.
                        while first:
                            if kind=='vod' and time.monotonic()-visibility_checked>=.2:
                                visibility_checked=time.monotonic()
                                from jellyfin_tracks import selection
                                if selection(identity)!=stream.tracks.choice:ending='tracks';break
                            if kind=='live' and time.monotonic()-visibility_checked>=.1:
                                visibility_checked=time.monotonic()
                                if not gateway.visible_live(identity):ending='hidden';break
                            if remaining is not None:
                                first=first[:remaining]
                                if not first:break
                            self.wfile.write(first)
                            byte_count+=len(first)
                            if remaining is not None:
                                remaining-=len(first)
                                if remaining<=0:break
                            first = stream.read()
                        if ending=='tracks':
                            from setup_linux_translation import data_root
                            status=json.loads((data_root()/'native-video.status.json').read_text())
                            first_byte=max(0,int(status.get('published_video_pts90k',0)/90)-1400)*VOD_BYTES_PER_MS
                            stream.close();stream=None;reconnections+=1;ending='eof'
                            request_owner=uuid.uuid4().hex
                            mark_kind(data_root(),'vod',identity,request_owner,new_request=True)
                            autoplay_proof=None
                            print('OPENTE3_VOD_TRACK_CHANGED',flush=True)
                            continue
                        if ending=='hidden':
                            target=gateway.next_live(identity)
                            if not target or target[2]==identity:break
                            progress=getattr(stream,'progress',{})
                            offset+=max(.1,float(progress.get('out_time_us','0'))/1e6)+.1
                            stream.close();stream=None;reconnections+=1
                            identity=target[2];ending='eof';short_sessions=0
                            remember_live_channel(identity,live_owner,gateway.source.client_for(identity))
                            print(f'OPENTE3_LIVE_POLICY_SWITCH channel={target[0]}.{target[1]}',flush=True)
                            continue
                        if kind!='live' or not (getattr(stream,'source',None) or {}).get('IsInfiniteStream'):
                            break
                        progress=getattr(stream,'progress',{})
                        duration=max(0.,float(progress.get('out_time_us','0'))/1e6)
                        short_sessions=0 if duration>=15 else short_sessions+1
                        if duration<=0 or short_sessions>=3 or not gateway.permitted(identity):
                            raise MediaError('Live source repeatedly ended or became unavailable')
                        # FFmpeg progress reports this remux's duration,
                        # excluding output_ts_offset (verified against TS PTS).
                        # Keep the next remux on the same clock and mark its
                        # initial TS discontinuity. The firmware connection,
                        # Playpump, decoder and native player remain open.
                        offset+=duration+.1
                        stream.close();stream=None;reconnections+=1
                        print(f'OPENTE3_MEDIA_LIVE_RECONNECT attempt={reconnections} timestamp_offset={offset:.3f}',flush=True)
                except (BrokenPipeError, ConnectionError, TimeoutError):
                    ending='connection'
                except Exception as error:
                    ending=type(error).__name__
                    print(f'OPENTE3_MEDIA_SOURCE_ERROR {type(error).__name__}', flush=True)
                    if kind=='live' and not isinstance(error,HiddenChannel):
                        from live_health import mark
                        mark(identity,False,'upstream')
                    if not sent:
                        self.send_error(502, 'Live source unavailable')
                finally:
                    process=getattr(stream,'process',None)
                    code=process.poll() if process else None
                    timeout=bool(getattr(stream,'read_timed_out',False))
                    if kind=='vod' and autoplay_proof:
                        try:
                            if code is None and ending=='eof' and not first and process:
                                try:code=process.wait(timeout=.3)
                                except subprocess.TimeoutExpired:pass
                            if code==0 and getattr(stream,'progress_thread',None):stream.progress_thread.join(timeout=.3)
                            from vod_autoplay import transport_finished
                            transport_finished(data_root(),autoplay_proof,reason=ending,exit_code=code,
                                read_timeout=timeout,progress=getattr(stream,'progress',{}))
                        except (OSError,ValueError,KeyError,TypeError):pass
                    print(f'OPENTE3_MEDIA_CLOSED kind={kind} reason={ending} bytes={byte_count} elapsed={time.monotonic()-started:.3f} exit={code} read_timeout={int(timeout)}',flush=True)
                    if kind=='live':
                        live_stream_closed(identity,live_owner)
                    try:
                        if stream:
                            stream.close()
                    except Exception as error:
                        print(f'OPENTE3_MEDIA_CLOSE_ERROR {type(error).__name__}', flush=True)
                    gateway.slots.release()
                    self.close_connection = True
        return Handler


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--port', type=int, default=11408)
    cli.add_argument('--ffmpeg', default=shutil.which('ffmpeg'))
    cli.add_argument('--jellyfin-mode', choices=('api', 'local-db'))
    args = cli.parse_args()
    if not args.ffmpeg:
        cli.error('FFmpeg is required for the local live transport')
    gateway = MediaGateway(configured_source(args.jellyfin_mode), args.ffmpeg)
    with ThreadingHTTPServer(('127.0.0.1', args.port), gateway.handler()) as server:
        print(f'OPENTE3_MEDIA_READY port={args.port}', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
