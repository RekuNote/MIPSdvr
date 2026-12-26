"""Local MPEG-TS transport for the firmware's original IP media provider.

The host owns Jellyfin credentials and live-stream lifetime. The guest receives
only an inventory-checked channel UUID and a local URL. This supplies compressed
media; decoding, video planes and the original player are separate components.
"""
import concurrent.futures
import argparse
from http.client import HTTPException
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


def report_playback_stopped(client, identity, play_session_id, media_source_id=None,
                            position_ms=0, live_stream_id=None):
    """Report the end of a Jellyfin-compatible playback session.

    The original TiVo player owns the transport socket and does not provide a
    separate stopped callback. Without this report, compatible servers retain
    the session in their dashboard until its idle timeout. Teardown reporting
    is best-effort so a server that has gone away cannot break playback.
    """
    if not play_session_id or not callable(getattr(client, 'post', None)):
        return False
    payload = {'ItemId': str(identity), 'PlaySessionId': str(play_session_id),
               'PositionTicks': max(0, int(position_ms or 0)) * 10_000,
               'IsPaused': False, 'IsMuted': False}
    if media_source_id: payload['MediaSourceId'] = str(media_source_id)
    if live_stream_id: payload['LiveStreamId'] = str(live_stream_id)
    try:
        client.post('Sessions/Playing/Stopped', payload)
    except Exception as error:
        print('OPENTE3_MEDIA_SESSION_STOP_ERROR '+type(error).__name__, flush=True)
        return False
    return True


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


def start_add_server(data, restart_soon,rename_only=False,server_type='jellyfin',arm=False,on_finished=None):
    import threading
    from debian_config import config_path
    from first_run import FirstRun
    with _ADD_SERVER_LOCK:
        running = _add_server.get('controller')
        if running and not running.done.is_set():
            return True
        try:
            controller = FirstRun(config_path(), data, add_server=True,rename_only=rename_only,server_type=server_type)
            server = controller.serve(navigate=False)
        except (OSError,ValueError) as error:
            print(f'OPENTE3_ADD_SERVER_ERROR {type(error).__name__}', flush=True)
            return False
        _add_server['controller'] = controller
        _add_server['arm_requested']=bool(arm)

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
        if on_finished is not None:
            try:on_finished(controller.saved)
            except (OSError,ValueError,RuntimeError):pass
        if controller.saved:
            restart_soon()
    threading.Thread(target=wait, name='Add Jellyfin Server', daemon=True).start()
    return True


def input_arm_requested():
    with _ADD_SERVER_LOCK:
        controller=_add_server.get('controller')
        ready=bool(_add_server.get('arm_requested') and controller and not controller.done.is_set() and not controller.entered.is_set())
        _add_server['arm_requested']=False
        return ready


def opente3_control(path):
    """Actions behind Settings > MIPSdvr. Returns True when done."""
    import threading
    from pathlib import Path
    from setup_linux_translation import data_root
    data = data_root()
    firmware = data / 'linuxfs/firmware'
    if path=='/control/opente3/torrents-search-toggle':
        from torrent_vod import toggle
        toggle();return True
    if path=='/control/app/youtube/start':
        from youtube_app import request_start
        return request_start(data)
    if path=='/control/app/netflix/start':
        from netflix_app import request_start
        return request_start(data)
    android_launch=re.fullmatch(r'/control/app/android/([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)/start',path)
    if android_launch:
        from android_surface import request_start
        return request_start(android_launch[1],data)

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
    if path in ('/control/opente3/local-channels','/control/opente3/desktop-pairing','/control/opente3/check-connection','/control/opente3/appearance'):
        from appliance_settings import open_menu
        return open_menu(path.rsplit('/',1)[1],data,firmware,restart_soon)
    if path == '/control/opente3/input-arm':
        from settings_entry import arm_requested
        return input_arm_requested() or arm_requested()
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


# Lead an unpaced live HLS read builds before the firmware consumes it, so a
# segment fetch stall shorter than this is absorbed instead of starving the decoder.

class LiveStream:
    def __init__(self, client, identity, ffmpeg, *, timestamp_offset=0, best=False, realtime=False, diagnostic_context=None, continuity=None):
        self.client, self.source, self.process = client, None, None
        self.playback_identity = identity
        self.play_session_id = None
        self.playback_source_id = None
        self.playback_position_ms = 0
        self.playback_session_active = False
        self.playback_session_stopped = False
        self.manifest_server=None;self.first_read=True
        self.source_profile=None
        self.continuity_proxy=None;self.continuity_reader=None
        self.continuity_stop=threading.Event()
        self.startup_opened=time.monotonic();self.startup={}
        try:
            info = client.get(f'Items/{identity}/PlaybackInfo', userId=client.user_id)
            self._startup_mark('playback_info_s')
            self.source = live_media_source(client,identity,info)
            self.play_session_id = info.get('PlaySessionId')
            self.playback_source_id = self.source.get('Id')
            self._startup_mark('source_s')
            path = self.source['Path']
            if urlsplit(path).scheme not in ('http', 'https'):
                raise MediaError('Unsupported live transport')
            from app_identity import version
            headers = {'User-Agent':'MIPSdvr/'+version(), **dict(self.source.get('RequiredHttpHeaders') or {})}
            continuity_account_origin=None
            if origin(path) == origin(client.url):
                headers['Authorization'] = client.authorization
                continuity_account_origin=origin(client.url)
            if any(not re.fullmatch(r'[A-Za-z0-9-]+', key) or '\r' in value or '\n' in value
                   for key, value in headers.items()):
                raise MediaError('Invalid media source headers')
            manifest=None
            if urlsplit(path).path.lower().endswith('.m3u8'):
                if realtime:
                    from hls_source_profile import REGISTRY
                    self.source_profile=REGISTRY.open(str(client.url)+'\0'+str(identity),timestamp_offset,diagnostic_context)
                from hls_manifest import selected_manifest,SelectionServer
                leaf=[]
                manifest=selected_manifest(path,headers,best=best,on_media=lambda data,base:leaf.append((data,base)))
                if leaf:
                    path=leaf[0][1]
                    if continuity_account_origin and origin(path)!=continuity_account_origin:headers.pop('Authorization',None)
                if realtime and continuity is not None:
                    from hls_continuity_source import Ledger,Proxy,eligible_target
                    target=eligible_target(path,manifest)
                    if target:
                        try:
                            if continuity.ledger is None:continuity.ledger=Ledger()
                            self.continuity_proxy=Proxy(target,headers,continuity.ledger,continuity_account_origin,initial=leaf[0] if leaf else None)
                            path=self.continuity_proxy.url
                            headers={}  # Source credentials stay inside the private fetcher.
                        except (OSError,ValueError,UnicodeError):
                            self.continuity_proxy=None
                if manifest and self.continuity_proxy is None:
                    self.manifest_server=SelectionServer(manifest)
                    path=self.manifest_server.url
            self._startup_mark('manifest_s')  # Includes private continuity proxy setup/fetch.
            command = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin',
                       '-rw_timeout', '15000000']
            if headers:
                command += ['-headers', ''.join(f'{key}: {value}\r\n' for key, value in headers.items())]
            if urlsplit(path).path.lower().endswith('.m3u8'):
                # Segment servers can close an idle HTTP connection between
                # playlist refreshes. Open each HLS request independently.
                command += ['-http_persistent','0']
                if realtime:
                    # HLS otherwise skips a complete segment on its first
                    # transient open failure. Retry that unopened segment
                    # once, without restarting the demuxer or replaying data
                    # already delivered from a partially read segment.
                    command += ['-seg_max_retry','1']
            # First tunes and unproven inputs retain FFmpeg broadcast cadence.
            # An eligible replacement reads repeated bytes without -re; its
            # Reader paces every retained PCR interval, including bypass, so
            # discarded overlap costs no replay-length wait or output burst.
            paced_reconnect = bool(self.continuity_proxy is not None and continuity.snapshot() is not None)
            # No -readrate_initial_burst: a read-ahead lead breaks exact picture
            # continuity across reconnects (test_tuner_overlap ActualFeederRegression).
            if realtime and not paced_reconnect:command += ['-re']
            from live_formats import formats,manifest_formats,options
            media=formats(manifest_formats(self.source,manifest),path,headers,client,identity,ffmpeg)
            self._startup_mark('formats_s')
            # Ordinary playback is paced by its virtual decoder. Native DVR
            # input uses FFmpeg or retained-PCR pacing as selected above.
            # Live TV must supply a video track. Optional video mapping lets
            # a transient audio-only HLS rendition fill a Playpump forever
            # without the firmware ever starting its video decoder.
            command += ['-i', path, '-map', '0:v:0', '-map', '0:a:0?', '-c', 'copy',*options(media),
                        '-mpegts_flags', '+resend_headers'+('+initial_discontinuity' if timestamp_offset else ''),
                        '-output_ts_offset',str(timestamp_offset),'-f', 'mpegts', 'pipe:1']
            # FFmpeg diagnostics may contain signed source URLs. Never send
            # them to the console, guest, logs or HTTP error response.
            self.progress={'startup':self.startup};self.warning_counts={}
            # HLS segment-open lines are info-level, absent at warning. Keep
            # that level only on native tuner HLS inputs; no verbose/debug
            # output or per-frame terminal stats. The parser retains hashes.
            command[command.index('-loglevel')+1]='level+info' if self.source_profile else 'warning'
            if self.source_profile:command+=['-nostats']
            command+=['-progress','pipe:2','-stats_period','1']
            from media_process import owned_command
            self.process = subprocess.Popen(owned_command(command), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.playback_session_active = True
            self._startup_mark('spawn_s')
            if self.source_profile:
                self.source_profile.process(getattr(self.process,'pid',None))
                self.progress['source_profile']=self.source_profile.snapshot()
            self.progress_thread=threading.Thread(target=self._progress,daemon=True);self.progress_thread.start()
            if self.continuity_proxy is not None:
                from tuner_overlap import Reader
                self.continuity_reader=Reader(self,continuity,pace=paced_reconnect,stop=self.continuity_stop)
            elif continuity is not None:
                continuity.enabled=False;continuity.clear_output()
        except Exception:
            self.close()
            raise

    def _startup_mark(self,name):
        # A fixed set of call sites adds at most seven elapsed scalar values.
        # LibraryStream inherits read() without opting into live diagnostics.
        startup=getattr(self,'startup',None)
        if startup is not None and name not in startup:
            startup[name]=round(max(0,time.monotonic()-self.startup_opened),6)

    def _progress(self):
        allowed={'frame','fps','out_time_us','out_time_ms','dup_frames','drop_frames','total_size','speed'}
        if sys.platform=='linux':
            from setup_linux_translation import data_root
            folder=Path(os.environ.get('OPENTE3_TRANSPORT_STATUS_DIR') or data_root())
        else:folder=Path('D:/OpenTE3-Translation')
        for raw in self.process.stderr:
            line=raw.decode('ascii',errors='replace').strip()
            profile=getattr(self,'source_profile',None)
            if profile:profile.observe(line)
            key,separator,value=line.partition('=')
            if separator and key in allowed and re.fullmatch(r'[0-9.\-+xNA/ ]{1,48}',value):
                self.progress[key]=value
                if key=='out_time_us':
                    try:self.playback_position_ms=max(0,getattr(self,'start_ms',0)+int(float(value)/1000))
                    except (TypeError,ValueError):pass
                if profile and key=='out_time_us':profile.output(value)
            elif line.startswith('progress='):
                if value in ('continue','end'):
                    self.progress['progress']=value
                if profile:self.progress['source_profile']=profile.snapshot()
                # Diagnostics only. The recorder writes the same file under another
                # account; failing here must not end the progress this film needs.
                try:(folder/'live-transport.status.json').write_text(json.dumps({
                    'observed_at':time.monotonic(),'progress':self.progress,'warnings':self.warning_counts},indent=2))
                except OSError:pass
            else:
                # Preserve the existing warning counters: info-level codec
                # names (for example DTS audio) are not transport errors.
                if profile and '[info]' in line:continue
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
        result=self.continuity_reader.read() if getattr(self,'continuity_reader',None) else self._read_transport()
        if result:self._startup_mark('first_retained_ts_s')
        return result

    def _read_transport(self):
        # Bound an upstream that never delivers packets, including protocols
        # whose nested input ignores rw_timeout. Kill only this stream process.
        if sys.platform=='linux':
            deadline=time.monotonic()+(getattr(self,'opening_timeout',8) if getattr(self,'first_read',True) else 25)
            while not select.select([self.process.stdout],[],[],.1)[0]:
                if getattr(self,'idle',None):self.idle()
                bad=sum(getattr(self,'warning_counts',{}).get(key,0) for key in ('http_401','http_403','http_404'))
                if time.monotonic()>=deadline or getattr(self,'first_read',True) and bad>=4:
                    self._read_timeout();return b''
            result=self.process.stdout.read1(65536)
            if result:self.first_read=False;self._startup_mark('first_input_ts_s')
            return result
        timer = threading.Timer(25, self._read_timeout)
        timer.start()
        try:
            result=self.process.stdout.read1(65536)
            if result:self._startup_mark('first_input_ts_s')
            if not result:
                try:self.process.wait(timeout=.5)
                except subprocess.TimeoutExpired:pass
            return result
        finally:
            timer.cancel()

    def _kill(self):
        if getattr(self,'continuity_stop',None):self.continuity_stop.set()
        if self.process and self.process.poll() is None:
            try:
                self.process.kill()
            except OSError:
                pass

    def _read_timeout(self):
        self.read_timed_out=True
        self._kill()

    @property
    def terminal_eof(self):
        # An explicitly finite source that completed normally must not be
        # reopened as an endless live channel. Missing/default duration alone
        # is not evidence that an IPTV source has finished.
        source=self.source or {}
        duration=source.get('RunTimeTicks')
        return (not getattr(self,'read_timed_out',False) and source.get('IsInfiniteStream') is False and
            isinstance(duration,(int,float)) and duration>0 and self.process is not None and self.process.poll()==0)

    def close(self):
        if self.playback_session_active and not self.playback_session_stopped:
            self.playback_session_stopped = True
            report_playback_stopped(self.client, self.playback_identity,
                                    self.play_session_id, self.playback_source_id,
                                    self.playback_position_ms,
                                    (self.source or {}).get('LiveStreamId') if self.source else None)
        self._kill()
        if self.process:
            self.process.wait()
            if getattr(self,'progress_thread',None):self.progress_thread.join(timeout=2)
            profile=getattr(self,'source_profile',None)
            if profile:
                profile.close(getattr(self.process,'returncode',None))
                self.progress['source_profile']=profile.snapshot()
            if self.process.stderr:self.process.stderr.close()
            self.process.stdout.close()
            self.process = None
        # Construction can fail after opening a profile but before Popen.
        # Such a generation must also close without retaining a live record.
        profile=getattr(self,'source_profile',None)
        if profile:profile.close()
        if getattr(self,'manifest_server',None):
            self.manifest_server.close();self.manifest_server=None
        if getattr(self,'continuity_proxy',None):
            self.continuity_proxy.close();self.continuity_proxy=None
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


# (server, media source) -> (expiry, title or None).
_dvd_titles={}


def dvd_source(client,identity,source):
    """Play a DVD image's film directly when its server cannot convert it.

    Some servers examined only the disc's menu: they list a two-hour film as a
    few seconds with the menu's sound, and converting it never sends anything.
    None leaves the film to the server.
    """
    import playable_formats
    if str(source.get('IsoType') or '').lower()!='dvd' or str(source.get('VideoType') or '').lower()!='iso':return None
    listed=int(source.get('RunTimeTicks') or 0)//10_000
    if playable_formats.dvd_duration_ms(source)==listed and _conversion_failures.get((client.url,identity),0)<time.monotonic():return None
    from dvd_image import DvdImageError,main_title,playable_source
    from urllib.request import Request,urlopen
    key=client.url,source['Id'];known=_dvd_titles.get(key)
    if not known or known[0]<time.monotonic():
        from media_server_http import request_url
        address=request_url(client,f"Videos/{identity}/stream",static='true',mediaSourceId=source['Id'])
        def read(offset,size):
            request=Request(address,headers={'Authorization':client.authorization,'User-Agent':user_agent(),'Range':f'bytes={offset}-{offset+size-1}'})
            with urlopen(request,timeout=20) as response:
                if response.status!=206:raise DvdImageError('The server sends only whole files')
                data=response.read(size)
            if len(data)!=size:raise DvdImageError('The disc image ended early')
            return data
        try:title=main_title(read);reason='found'
        except DvdImageError as error:title=None;reason=str(error).replace(' ','_')
        except (OSError,ValueError,HTTPException) as error:title=None;reason=type(error).__name__
        print(f'OPENTE3_MEDIA_DVD_TITLE {reason}',flush=True)
        known=_dvd_titles[key]=(time.monotonic()+(6*3600 if title else 600),title)
    return playable_source(source,known[1]) if known[1] else None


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
    from media_server_http import request_url
    request=Request(request_url(client,f'Videos/{identity}/stream?{query}'),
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


class Filler:
    """Keep the player reading while a distant server prepares the picture.

    The original player ends a film after ten seconds without data. MPEG-TS
    null packets are data that every player ignores. They may only go between
    whole packets, so film data passes through here too.
    """
    PACKET=bytes((0x47,0x1f,0xff,0x10))+bytes((0xff,))*184
    EVERY=1.

    def __init__(self,write):
        self.output=write;self.lock=threading.Lock();self.part=b'';self.last=time.monotonic();self.sent=0
        self.waiting=threading.Event();self.stopped=threading.Event();self.error=None;self.thread=None

    def write(self,data):
        with self.lock:
            if self.error:raise self.error
            data=self.part+data;whole=len(data)//188*188;self.part=data[whole:]
            if whole:self.output(data[:whole]);self.last=time.monotonic();self.sent+=whole

    def idle(self):
        """Send one filler packet if nothing else was sent for a second."""
        with self.lock:
            if self.error or self.part or time.monotonic()-self.last<self.EVERY:return
            self.output(self.PACKET);self.last=time.monotonic();self.sent+=188

    def restart(self):
        """A new stream follows; half a packet of the old one is useless."""
        with self.lock:self.part=b''

    def start(self):
        self.restart();self.waiting.set()
        if self.thread is None:
            self.thread=threading.Thread(target=self._run,name='Film filler',daemon=True);self.thread.start()

    def stop(self):
        self.waiting.clear()
        with self.lock:
            if self.error:raise self.error

    def close(self):self.stopped.set();self.waiting.set()

    def _run(self):
        while self.waiting.wait() and not self.stopped.is_set():
            try:self.idle()
            except OSError as error:
                with self.lock:self.error=error
                return
            self.stopped.wait(.25)


class Resume:
    """Carry a film on after its server broke off, for a few minutes at most.

    A converted film cannot continue at a byte, so ask for it again from the
    last moment that was sent. The player only sees filler meanwhile.
    """
    SECONDS,PAUSE,SHORT,LIMIT=240,2,10,6

    def __init__(self,clock=time.monotonic):self.clock=clock;self.until=0;self.short=0

    def position(self,start_ms,stream):
        """Where to continue in milliseconds, or None when the film is over."""
        try:seconds=float((getattr(stream,'progress',None) or {}).get('out_time_us') or 0)/1e6
        except ValueError:seconds=0
        duration=int(getattr(stream,'duration_ms',0) or 0);at=start_ms+int(max(0,seconds)*1000)
        self.short=0 if seconds>=self.SHORT else self.short+1
        if self.short>=self.LIMIT or duration and at>=duration-15000:return None
        self.until=self.clock()+self.SECONDS;return at

    def early_eof(self,start_ms,stream):
        """Recognize a completed remux that stopped well before the item end."""
        progress=getattr(stream,'progress',{})
        thread=getattr(stream,'progress_thread',None)
        if thread:thread.join(timeout=.3)
        try:sent_ms=int(progress.get('out_time_us') or 0)//1000
        except (ValueError,TypeError):return False
        duration_ms=getattr(stream,'duration_ms',0)
        return (progress.get('progress')=='end' and sent_ms>=1000
                and start_ms+sent_ms+60_000<duration_ms)

    def again(self):
        """True while another attempt is worthwhile."""
        if not self.until or self.clock()>=self.until:return False
        time.sleep(self.PAUSE);return True


class TrackChange:
    """Decide when a new subtitle choice should restart the film.

    Every restart empties the player. Wait until the viewer stops moving
    through the list, and fetch the subtitles while the old stream plays.
    """
    SETTLE,PREPARE=1.2,20

    def __init__(self,current,prepare,clock=time.monotonic):
        self.current,self.prepare,self.clock=current,prepare,clock;self.wanted=current;self.since=0;self.ready=None

    def update(self,wanted):
        now=self.clock()
        if wanted!=self.wanted:self.wanted,self.since,self.ready=wanted,now,None
        if wanted==self.current or now-self.since<self.SETTLE:return False
        if self.ready is None:
            self.ready=ready=threading.Event()
            def work():
                try:self.prepare(wanted)
                except Exception as error:print('OPENTE3_MEDIA_SUBTITLES_NOT_READY '+type(error).__name__,flush=True)
                finally:ready.set()
            threading.Thread(target=work,name='Prepare subtitles',daemon=True).start()
        return self.ready.is_set() or now-self.since>self.SETTLE+self.PREPARE


class LibraryStream(LiveStream):
    """User-authorized library media, remuxed without a second video decode."""
    def __init__(self,client,identity,ffmpeg,start_ms=0,*,native_controls=True,like=None,shared=None,second=False):
        self.client,self.source,self.process=client,None,None
        self.playback_identity = identity
        self.play_session_id = None
        self.playback_source_id = None
        self.playback_position_ms = max(0, int(start_ms or 0))
        self.playback_session_active = False
        self.playback_session_stopped = False
        self.start_ms = max(0, int(start_ms or 0))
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
            elif like:sources=like[0]
            else:
                info=getattr(client,'steady_get',client.get)(f'Items/{identity}/PlaybackInfo',userId=client.user_id)
                self.play_session_id = info.get('PlaySessionId')
                sources=info.get('MediaSources') or []
            if not sources:raise MediaError('No library media source')
            from library_transport import disc_image,disc_tracks
            import playable_formats
            if not (local or like or getattr(client,'pc_library',False)):
                sources=[dvd_source(client,identity,sources[0]) or sources[0],*sources[1:]]
            sources=[playable_formats.prefer_english(sources[0]),*sources[1:]]
            disc=disc_image(sources[0]);self.converting_disc=bool(disc)
            remembered=None if local else _disc_fallbacks.get((client.url,identity))
            slow_transcode=False
            if like and not local:
                # A track change keeps the way this film already plays.
                if like[1]:slow_transcode=True;disc=None
            elif disc and remembered and remembered[0]>time.monotonic():
                # The firmware retries an open that took too long; go straight
                # to what this disc already fell back to.
                if remembered[1]=='transcode':slow_transcode=True
                else:identity,sources=remembered[1]
                disc=None
            elif not local and getattr(client,'supports_transcoding',True) and not getattr(client,'pc_library',False) and (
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
            self.playback_source_id = sources[0].get('Id') if sources else None
            self.duration_ms=playable_formats.dvd_duration_ms(sources[0])
            stream_query={'static':'true','mediaSourceId':sources[0]['Id']}
            if self.play_session_id:stream_query['PlaySessionId']=self.play_session_id
            query=urlencode(stream_query)
            from media_server_http import request_url
            path=str(local) if local else request_url(client,f'Videos/{identity}/stream?{query}')
            server_overlay=self.tracks.server_overlay()
            server_transport=disc or server_overlay or slow_transcode
            if disc:
                # Libbluray chooses the branching title and seeks its timeline.
                # Only its M2TS output reaches FFmpeg, never the raw ISO bytes.
                path='pipe:0'
            elif slow_transcode:
                # The server reads its own disc image; send a stream sized for
                # a slow link instead of the original Blu-ray bit rate.
                stream_query={'static':'false','mediaSourceId':sources[0]['Id'],
                    'videoCodec':'h264','audioCodec':'aac','startTimeTicks':start_ms*10_000,
                    'allowVideoStreamCopy':'false','videoBitRate':SLOW_SERVER_VIDEO_BITRATE,
                    'audioBitRate':192_000,'maxAudioChannels':2,
                    # Jellyfin doubled a 23.976p disc to 47.95 fps, which the
                    # player could not keep up with; keep the film rate.
                    'maxFramerate':playable_formats.conversion_rate(sources[0]),**self.converted_tracks(sources[0])}
                if self.play_session_id:stream_query['PlaySessionId']=self.play_session_id
                query=urlencode(stream_query)
                self.opening_timeout=TRANSCODE_OPEN_SECONDS
                from read_ahead import ReadAhead
                title=sources[0].get('_dvd')
                if shared is not None and isinstance(shared,ReadAhead) and shared.again():self.disc_reader=shared
                elif title:
                    from dvd_image import byte_range
                    stream_query={'static':'true','mediaSourceId':sources[0]['Id']}
                    if self.play_session_id:stream_query['PlaySessionId']=self.play_session_id
                    query=urlencode(stream_query)
                    self.disc_reader=ReadAhead(request_url(client,f'Videos/{identity}/stream?{query}'),client.authorization,TRANSCODE_OPEN_SECONDS,user_agent(),part=byte_range(title,start_ms))
                    self.disc_reader.open()
                else:
                    self.disc_reader=ReadAhead(request_url(client,f'Videos/{identity}/stream.ts?{query}'),client.authorization,TRANSCODE_OPEN_SECONDS,user_agent())
                    self.disc_reader.open()
                self.conversion=(client.url,identity);path='pipe:0'
            elif server_overlay:
                stream_query={'static':'false','mediaSourceId':sources[0]['Id'],
                    'videoCodec':'h264','audioCodec':'aac','subtitleMethod':'Encode',
                    'subtitleStreamIndex':self.tracks.choice[1],'startTimeTicks':start_ms*10_000,
                    'allowVideoStreamCopy':'false','videoBitRate':12_000_000}
                if self.play_session_id:stream_query['PlaySessionId']=self.play_session_id
                query=urlencode(stream_query)
                path=request_url(client,f'Videos/{identity}/stream.ts?{query}')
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
            elif getattr(client,'pc_library',False) and not self.tracks.choice[0] and (
                    sources[0].get('Container')!='ts' or playable_formats.needs_video(sources[0])):
                video_options=['-c:v','libx264','-preset','veryfast','-crf','20','-pix_fmt','yuv420p','-threads','2']
            else:
                try:video_options=self.tracks.video_options(start_ms)
                except (OSError,ValueError) as error:
                    # A missing subtitle file must not stop the film.
                    print('OPENTE3_MEDIA_SUBTITLES_SKIPPED '+type(error).__name__,flush=True)
                    video_options=['-c:v','copy']
                if video_options==['-c:v','copy'] and not server_transport and playable_formats.needs_video(sources[0]):
                    video_options=playable_formats.local_video_options()
            # Keep malformed H.264 access units out of the TS muxer. Its
            # implicit Annex B conversion aborts the whole stream on one bad
            # packet. The explicit filter can skip it and resume at the next
            # decodable picture without transcoding or losing the seek clock.
            if (video_options == ['-c:v', 'copy'] and
                    str(playable_formats.video_stream(track_source).get('Codec', '')).lower() == 'h264'):
                video_options += ['-bsf:v', 'h264_mp4toannexb']
            if not (local or server_transport or getattr(client,'pc_library',False)):
                from read_ahead import BufferedFile
                if shared is not None and isinstance(shared,BufferedFile) and shared.again():
                    if not second:shared.hold()
                    self.file_buffer=shared
                else:self.file_buffer=BufferedFile(path,client.authorization,user_agent())
                path=self.file_buffer.address
                if sources[0].get('SupportsTranscoding') is not False:self.direct=(client.url,identity)
                self.opening_timeout=35
            dvd_sound=[]
            if sources[0].get('_dvd'):
                from library_transport import audio_stream
                dvd_sound=['-map',f"0:i:{audio_stream(sources[0])['_stream']}"]
            from media_process import owned_command
            self.process=subprocess.Popen(owned_command([ffmpeg,'-hide_banner','-loglevel','error','-nostdin',
                *(['-rw_timeout','35000000'] if getattr(self,'file_buffer',None) else [] if local or disc or slow_transcode else ['-rw_timeout','15000000','-headers','Authorization: '+client.authorization+'\r\n']),
                # AVI files can leave out the times that a transport stream needs.
                *(['-fflags','+genpts'] if not server_transport and str(sources[0].get('Container') or '').lower()=='avi' else []),
                '-re',*(seek[0] if seek else []),*(disc_input_options() if disc else playable_formats.converted_input(sources[0]) if slow_transcode else []),'-i',path,*video_mapping,
                *(disc_mapping.audio_mapping() if disc else dvd_sound if dvd_sound else ['-map','0:a?'] if server_transport else playable_formats.audio_mapping(sources[0])),*video_options,
                *(['-c:a','aac'] if disc or dvd_sound or getattr(client,'pc_library',False) else
                  ['-c:a','copy'] if server_transport else playable_formats.audio_options(sources[0])),
                *(['-b:a','192k','-ac','2'] if disc or dvd_sound else []),
                *(seek[1] if seek else []),
                '-mpegts_flags','+resend_headers+initial_discontinuity','-f','mpegts','pipe:1',
                '-progress','pipe:2','-stats_period','1']),stdin=self.disc_reader.stdout if self.disc_reader else subprocess.DEVNULL,
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.playback_session_active = True
            self.like=None if local or disc else (sources,slow_transcode)
            if self.disc_reader:self.disc_reader.release_stdout()
            self.progress={};self.warning_counts={}
            self.progress_thread=threading.Thread(target=self._progress,daemon=True);self.progress_thread.start()
        except Exception:
            self.close();raise

    def hand_over(self):
        """(how it plays, downloaded data) for the player's second opening.

        This stream keeps its own FFmpeg, now without new data, until the
        player closes the first connection.
        """
        like=getattr(self,'like',None);data=getattr(self,'file_buffer',None) or (getattr(self,'disc_reader',None) if like and like[1] else None)
        if not like or data is None or self.tracks.choice!=self.tracks.current_choice():return None
        self.file_buffer=self.disc_reader=None;self.handed_over=True
        return like,data

    def converted_tracks(self,source):
        """Ask for the audio the menu shows and any picture subtitles drawn in."""
        from library_transport import audio_stream
        query={};audio=audio_stream(source);subtitle=self.tracks.selected_stream()
        if audio is not None and type(audio.get('Index')) is int:query['audioStreamIndex']=audio['Index']
        self.server_subtitle=bool(subtitle and not self.tracks.text_stream(subtitle))
        if self.server_subtitle:query.update(subtitleMethod='Encode',subtitleStreamIndex=int(subtitle['Index']))
        return query

    def _kill(self):
        if getattr(self,'continuity_stop',None):self.continuity_stop.set()
        try:super()._kill()
        finally:
            for reader in (getattr(self,'disc_reader',None),getattr(self,'file_buffer',None)):
                if reader:reader.close()

    def read(self):
        result=super().read()
        if not result and getattr(self,'handed_over',False):raise ConnectionError('Continued by the second opening')
        reader=getattr(self,'disc_reader',None)
        if not result and (getattr(getattr(self,'file_buffer',None),'lost',False) or
                getattr(self,'file_buffer',None) and getattr(self,'read_timed_out',False)):raise MediaError('The film server went away')
        if not result and reader and not reader.clean_eof:
            # A server/range/playlist failure can leave FFmpeg with a valid
            # final packet. It must not become a clean natural-end witness.
            raise MediaError('Disc transport did not finish cleanly')
        if not result:
            # A broken remux can close stdout before its exit status is ready.
            # Route it through the existing bounded continuation, not autoplay.
            process = getattr(self, 'process', None)
            if getattr(self, 'read_timed_out', False):
                raise MediaError('Film transport timed out')
            if process is not None:
                code = process.poll()
                if code is None:
                    try:
                        code = process.wait(timeout=.3)
                    except subprocess.TimeoutExpired:
                        raise MediaError('Film transport stopped producing data')
                if code:
                    raise MediaError('Film transport failed')
        return result


class MediaGateway:
    opening=None
    vod_history = None

    def start_vod_preroll(self, data):
        from native_video_preroll import History, Server, VOD_NAME
        self.vod_history = History()
        return Server(data / VOD_NAME, [self.vod_history], os.getuid())

    def capture_vod_start(self, owner):
            # Keep first GOP if the player skips the IDR.
        history = self.vod_history
        if history is None:
            return None
        with history.lock:
            history.reset(owner)
        def capture(data):
            with history.lock:
                if history.epoch is owner and history.end < history.limit:
                    remaining = history.limit - history.end - len(history.tail)
                    if remaining:
                        history.feed(data[:remaining])
        return capture

    def __init__(self, source, ffmpeg, stream_factory=LiveStream):
        self.source, self.ffmpeg, self.stream_factory = source, ffmpeg, stream_factory
        # A channel change opens the new stream before the old one has gone,
        # and a health probe can hold a slot for seconds. With two slots and
        # a non-blocking live acquire, that combination answered the tune with
        # 503 and the player stayed black (laptop, 2026-11-26).
        self.lock, self.slots = threading.Lock(), threading.BoundedSemaphore(3)
        self.permission_lock = threading.Lock()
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
        # A slow provider's policy/inventory request must not hold the lock
        # used by playback controls and film handoff state. Serialize only
        # refreshes; keep the existing freshness and permission requirements.
        with self.permission_lock:
            with self.lock:
                fresh=time.monotonic() - self.refreshed <= 20
                if fresh:return identity in self.channels
            if not fresh:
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
                with self.lock:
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

    OPENING_SECONDS=20
    FILM_SECONDS=900
    film=None

    def film_opened(self,identity,stream):
        """Remember the film being watched, so a jump needs no new questions."""
        like=getattr(stream,'like',None);data=getattr(stream,'file_buffer',None)
        with self.lock:
            old=self.film
            if old and old['id']==identity and old['data'] is data:old.update(like=like,duration=stream.duration_ms,used=time.monotonic());return
            if data is not None:data.hold()
            self.film=dict(id=identity,like=like,duration=stream.duration_ms,data=data,used=time.monotonic()) if like else None
        if old and old['data'] is not None:old['data'].close()

    def same_film(self,identity):
        """The film opened here minutes ago, with permission, or None."""
        with self.lock:
            film=self.film
            if not film or film['id']!=identity or not film['duration']:return None
            if time.monotonic()-film['used']>self.FILM_SECONDS:return None
            film['used']=time.monotonic();return dict(film)

    def forget_film(self):
        with self.lock:film,self.film=self.film,None
        if film and film['data'] is not None:film['data'].close()

    def opened(self,identity,first_byte,request,stream=None):
        with self.lock:self.opening=(identity,first_byte//VOD_BYTES_PER_MS,time.monotonic(),request,stream)

    def second_opening(self,identity,header):
        if not self.already_opening(identity,header):return None
        with self.lock:opening,self.opening=self.opening,None
        # Permission for this exact film was checked seconds ago.
        try:return opening[4].hand_over() if opening and opening[4] else None
        except (OSError,ValueError,AttributeError):return None

    def forget_opening(self,request):
        with self.lock:
            if self.opening and self.opening[3] is request:self.opening=None

    def already_opening(self,identity,header):
        """The player has just opened this film here and is reopening it.

        After examining the first data it seeks back and reconnects, and a
        distant server then had to find or convert the film twice.
        """
        wanted=re.fullmatch(r'bytes=(\d{1,15})-\d*',(header or 'bytes=0-').strip())
        with self.lock:opening=self.opening
        return bool(wanted and opening and opening[0]==identity and opening[1]==int(wanted.group(1))//VOD_BYTES_PER_MS
                    and time.monotonic()-opening[2]<self.OPENING_SECONDS)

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
                          '/control/opente3/local-channels','/control/opente3/desktop-pairing','/control/opente3/appearance',
                          '/control/opente3/input-arm','/control/opente3/check-connection',
                          '/control/opente3/torrents-search-toggle',
                          *[f'/control/opente3/menu/{n}' for n in range(10)],
                          *[f'/control/opente3/remove-{n}' for n in range(1, 6)],
                          '/control/connection-check','/control/usb-update/prepare','/control/app/youtube/start','/control/app/netflix/start',
                          *['/control/host-scene/'+kind for kind in ('atlas-enter','guide-request','guide-enter','guide-exit')],
                          *['/control/host/'+kind for kind in ('discovery','lights','storage','remote','audio','torrents','channel-numbers')])
                if self.path not in routes and not re.fullmatch(r'/control/usb-update/(confirm|cancel)/[0-9a-f]{32}',self.path) and not re.fullmatch(r'/control/app/android/[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+/start',self.path):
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
                android_icon=re.fullmatch(r'/app/android/([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)/icon.png',self.path)
                if android_icon:
                    from android_apps import Registry,validated_icon
                    registry=Registry();app=registry.read()['apps'].get(android_icon[1],{})
                    if not app.get('icon'):self.send_error(404);return
                    path=registry.folder/app['icon']
                    if path.is_symlink() or path.stat().st_size>2*1024**2:self.send_error(404);return
                    body=validated_icon(path.read_bytes(),size=32)
                    if body is None:self.send_error(404);return
                    self.send_response(200);self.send_header('Content-Type','image/png')
                    self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
                if self.path=='/control/opente3/torrents-search-state':
                    from torrent_vod import preference
                    body=json.dumps(dict(enabled=preference())).encode()
                    self.send_response(200);self.send_header('Content-Type','application/json')
                    self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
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
                    # libavformat 55 forgets the film's length when this second
                    # request is refused, and then cannot rewind or forward.
                    handed=gateway.second_opening(identity,self.headers.get('Range')) if kind=='vod' else None
                    if handed:print('OPENTE3_MEDIA_SECOND_OPENING reused=1',flush=True)
                    film=gateway.same_film(identity) if kind=='vod' and not handed else None
                    allowed = bool(handed or film) or (gateway.permitted(identity) if kind=='live' else gateway.permitted_library(identity))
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
                capture = gateway.capture_vod_start(request_owner) if kind == 'vod' else None
                first_byte=0;range_requested=False
                if kind=='vod':
                    wanted=re.fullmatch(r'bytes=(\d{1,15})-(\d{0,15})',(self.headers.get('Range') or '').strip())
                    if wanted:first_byte=int(wanted.group(1));range_requested=True
                stream, sent = None, False;filler=None
                autoplay_proof=None
                retried_early_eof=False
                byte_count=0;started=time.monotonic();ending='eof'
                # A paused/buffering firmware player can apply TCP pressure
                # for longer than 15 seconds. A write timeout here turned
                # that normal pressure into a false EOF in its demuxer.
                self.connection.settimeout(None)
                try:
                    factory=gateway.stream_factory if kind=='live' else LibraryStream
                    offset=0.;short_sessions=0;reconnections=0;remaining=None;like=None;announced=False;filler=None;resume=Resume()
                    if film and range_requested and first_byte<VOD_BYTES_PER_MS*film['duration']:
                        # The player gives up a jump after about 20 seconds and
                        # then cannot jump at all. Answer now; pictures follow.
                        total=VOD_BYTES_PER_MS*film['duration'];remaining=total-first_byte
                        self.send_response(206)
                        for name,value in (('Content-Range',f'bytes {first_byte}-{total-1}/{total}'),('Accept-Ranges','bytes'),
                                           ('Content-Length',str(remaining)),('Content-Type','video/mp2t'),('Cache-Control','no-store'),('Connection','close')):
                            self.send_header(name,value)
                        self.end_headers();self.wfile.flush();sent=True
                        filler=Filler(self.wfile.write);filler.start()
                    while True:
                        options={'timestamp_offset':offset} if reconnections else {}
                        if kind=='vod':
                            options={'start_ms':first_byte//VOD_BYTES_PER_MS}
                            if handed:options['like'],options['shared']=handed;options['second']=True
                            elif like:options['like']=like;like=None
                            elif film:options.update(like=film['like'],shared=film['data'])
                        for opening_attempt in range(6 if kind=='live' else 240 if resume.until else 2):
                            try:
                                from jellyfin_downloads import Downloads
                                local=kind=='vod' and Downloads().file(identity)
                                client=None if local else gateway.library_client(identity) if kind=='vod' else gateway.source.client_for(identity)
                                stream = factory(client, identity, gateway.ffmpeg,**options)
                                handed=None
                                first = stream.read()
                                if kind=='live' and not gateway.visible_live(identity):
                                    raise HiddenChannel('Channel became hidden before playback')
                                if not first or any(first[index] != 0x47 for index in range(0, min(len(first), 188 * 8), 188)):
                                    raise MediaError('Live source did not deliver MPEG-TS')
                                if kind=='vod':
                                    # The accepted account, not the synthetic local
                                    # decoder client, owns the viewing position. Resolve
                                    # offline-copy provenance without contacting a server.
                                    from vod_resume import begin as begin_resume
                                    resume_client=Downloads(gateway.source).resume_client(identity) if local else client
                                    begin_resume(data_root(),identity,request_owner,resume_client,
                                        stream.duration_ms,first_byte//VOD_BYTES_PER_MS)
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
                                if handed:
                                    handed[1].close();handed=None
                                    options.pop('like',None);options.pop('shared',None);options.pop('second',None)
                                if stream:stream.close();stream=None
                                if kind=='vod' and resume.until:
                                    # Leaving the film closes its connection.
                                    if filler.error:raise filler.error
                                    options.pop('shared',None)
                                    if resume.again():continue
                                    raise
                                if kind=='vod' and not opening_attempt and not byte_count and (film and options.pop('like',None) or try_another_way(failed)):
                                    options.pop('shared',None);film=None;continue
                                if kind!='live' or opening_attempt==5 or not gateway.permitted(identity):raise
                                if isinstance(error,HiddenChannel) or opening_attempt%2:
                                    if not isinstance(error,HiddenChannel):
                                        from live_health import mark
                                        mark(identity,False,'upstream')
                                    target=gateway.next_live(identity)
                                    if not target or target[2]==identity:raise
                                    identity=target[2];remember_live_channel(identity,live_owner,gateway.source.client_for(identity))
                                time.sleep(.25)
                        if kind=='vod' and not announced:
                            gateway.opened(identity,first_byte,self,stream);gateway.film_opened(identity,stream);announced=True
                            if sent:print('OPENTE3_MEDIA_VOD_JUMPED first_bytes_seconds='+format(time.monotonic()-started,'.3f')+f' start_ms={first_byte//VOD_BYTES_PER_MS}',flush=True)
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
                        if kind=='vod':
                            filler=filler or Filler(self.wfile.write);filler.stop();stream.idle=filler.idle
                            if resume.until:print('OPENTE3_MEDIA_VOD_CONTINUED',flush=True);resume.until=0
                        change=TrackChange(stream.tracks.choice,stream.tracks.prepare) if kind=='vod' else None
                        while first:
                            if kind=='vod' and time.monotonic()-visibility_checked>=.2:
                                visibility_checked=time.monotonic()
                                from jellyfin_tracks import selection
                                if change.update(selection(identity)):ending='tracks';break
                            if kind=='live' and time.monotonic()-visibility_checked>=.1:
                                visibility_checked=time.monotonic()
                                if not gateway.visible_live(identity):ending='hidden';break
                            if remaining is not None:
                                first=first[:remaining]
                                if not first:break
                            if capture:
                                capture(first)
                            if filler:filler.write(first)
                            else:self.wfile.write(first)
                            byte_count+=len(first)
                            if remaining is not None:
                                remaining-=len(first)
                                if remaining<=0:break
                            try:
                                first = stream.read()
                                if (not first and kind=='vod' and not retried_early_eof
                                        and resume.early_eof(first_byte//VOD_BYTES_PER_MS,stream)):
                                    retried_early_eof=True
                                    raise MediaError('Film transport ended early')
                            except MediaError:
                                at=resume.position(first_byte//VOD_BYTES_PER_MS,stream) if kind=='vod' else None
                                if at is None:raise
                                ending='dropped';break
                        if ending=='dropped':
                            first_byte=at*VOD_BYTES_PER_MS;like=getattr(stream,'like',None);filler.start()
                            stream.close();stream=None;reconnections+=1;ending='eof';autoplay_proof=None
                            print(f'OPENTE3_MEDIA_VOD_DROPPED at_ms={at}',flush=True)
                            continue
                        if ending=='tracks':
                            from setup_linux_translation import data_root
                            status=json.loads((data_root()/'native-video.status.json').read_text())
                            first_byte=max(0,int(status.get('published_video_pts90k',0)/90)-1400)*VOD_BYTES_PER_MS
                            like=getattr(stream,'like',None)
                            if filler:filler.start()
                            stream.close();stream=None;reconnections+=1;ending='eof'
                            # Changing tracks reopens this accepted HTTP
                            # response, not its native decoder lease. Keep
                            # its owner so visible resume samples remain
                            # attached to this exact account/content proof.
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
                    if kind=='vod' and not announced:
                        # The native player can leave the accepted VOD intent
                        # behind when Jellyfin fails before its first MPEG-TS
                        # bytes. Clear only this request so a newer playback
                        # handoff or an active recording is never disturbed.
                        try:
                            from live_handoff import clear_kind
                            clear_kind(data_root(),kind,identity,request_owner)
                        except (OSError,ValueError,TypeError):pass
                    if filler:filler.close()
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
                    gateway.forget_opening(self)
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
        preroll = None
        if sys.platform == 'linux':
            from setup_linux_translation import data_root
            try:
                preroll = gateway.start_vod_preroll(data_root())
            except (OSError, ValueError) as error:
                print('OPENTE3_VOD_PREROLL_UNAVAILABLE ' + type(error).__name__, flush=True)
        try:
            server.serve_forever()
        finally:
            if preroll:
                preroll.close()


if __name__ == '__main__':
    main()
