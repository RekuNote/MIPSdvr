"""Host services for original Linux-translated firmware, owned by one run."""
import os,shutil,subprocess,sys,threading,time
from pathlib import Path
from jellyfin_source import configured_source
from jellyfin_guide import prepare_channels,channel_map
from jellyfin_guide_policy import prepare_policy
from linux_host import user_command,runtime_account

ROOT=Path(__file__).resolve().parents[1]
# Helpers the firmware reconnects to on its own; restart them if they exit.
RESTARTABLE=('guide','media','decoder','audio','mind','system-info','tuner-feeder','guide-policy','native-ratings')

# The startup guide import runs before the UI starts. Creating a station is
# slow (about 18 per minute), so on a fresh database a full lineup kept the
# first boot on "Almost there" for over an hour. Reuse valid listings and
# bound new stations; native_epg_refresher imports the
# rest (channels without listings are always due) once the UI is running.
STARTUP_NEW_CHANNELS=60
# The menus wait for this import. A slow machine needed 15 minutes for 279
# known channels, so stop here too and leave the rest to the refresher.
STARTUP_EPG_SECONDS=30
FRESH_OVERLAY_BYTES=256<<20   # a new TiVo database: every station is new


def own_prepared_tree(folder,account):
    """Own prepared files while tolerating vanished atomic cache temporaries."""
    for owned in (folder,*folder.rglob('*')):
        try:os.chown(owned,account.pw_uid,account.pw_gid,follow_symlinks=False)
        except FileNotFoundError:
            if owned==folder:raise


def background(child):
    """Let live TV and the menus run before channel checks and guide imports."""
    try:os.setpriority(os.PRIO_PROCESS,child.pid,10)
    except (AttributeError,OSError):pass


def startup_epg_channels(entries,existing,fresh_database=False,*,coverage=None,visible=None,now=None):
    if fresh_database:
        existing=set()
        coverage=None
        visible=None
    now=time.time() if now is None else now
    numbers=[];new=0
    for entry in sorted(entries,key=lambda e:e['number']):
        key=(entry['number'][0],max(0,entry['number'][1] if len(entry['number'])>1 else 0))
        if visible and key[0] not in visible:
            continue
        if coverage is not None and key in existing and coverage.get(key[0],0)>=now+3600:
            continue
        if key not in existing:
            if new>=STARTUP_NEW_CHANNELS:continue
            new+=1
        numbers.append(entry['number'][0])
    return numbers


def visible_channels(data):
    """Channels the viewer has not hidden; they get their listings first."""
    try:
        from live_selection import snapshot
        channels,hidden,_=snapshot(data)
        return {major for major,minor,_ in channels if (major,minor) not in hidden}
    except Exception:return set()  # ordering only; never block startup


class Backend:
    def __init__(self,data):
        self.data=data;self.children=[];self.specs={};self.stopping=threading.Event();self.supervisor=None;self.graceful_waits={}
    def start(self,name,script,*arguments,restart=False,graceful_timeout=3):
        if name=='native-ratings':graceful_timeout=max(graceful_timeout,35)
        if name=='decoder' and not restart:
            # Started-Playpump state only carries over a decoder restart.
            (self.data/'decoder-pumps.json').unlink(missing_ok=True)
        log_name='tuner-feeder.log' if name=='tuner-feeder' else name+'-process.log'
        log=(self.data/log_name).open('ab' if restart or name=='tuner-feeder' else 'wb')
        # The tuner feeder keeps its existing launcher identity for appliance
        # settings access; it now participates in the same bounded supervisor.
        command=[sys.executable,str(ROOT/'tools'/script),*arguments] if name in ('tuner-feeder','dvr-lineup','guide-policy','native-ratings') else user_command(sys.executable,ROOT/'tools'/script,*arguments)
        child=subprocess.Popen(command,
            stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        if name in ('dvr-lineup','native-ratings'):background(child)
        self.children.append((child,log));self.graceful_waits[child]=graceful_timeout;self.specs[name]=(script,arguments,child);time.sleep(.15)
        if child.poll() is not None:raise RuntimeError('Host '+name+' failed; see its private process log')
        if name=='mind':self.ensure_supervisor()
    def ensure_supervisor(self):
        if self.supervisor is None:
            self.supervisor=threading.Thread(target=self.supervise,name='Host helper supervisor',daemon=True)
            self.supervisor.start()
    def supervise(self):
        recent={}
        while not self.stopping.wait(2):
            for name,(script,arguments,child) in list(self.specs.items()):
                if name not in RESTARTABLE or child.poll() is None or self.stopping.is_set():continue
                now=time.monotonic();times=[t for t in recent.get(name,[]) if now-t<600]
                if len(times)>=5:continue
                times.append(now);recent[name]=times
                print(f'OPENTE3_HOST_RESTART name={name} exit={child.returncode}',flush=True)
                try:self.start(name,script,*arguments,restart=True)
                except Exception as error:print(f'OPENTE3_HOST_RESTART_FAILED name={name} {type(error).__name__}',flush=True)
    def recover_online(self):
        """Rebuild native authorization once the primary provider returns.

        Cached startup deliberately grants no live-TV authorization. A fresh
        normal session must rebuild the policy and lineup after a real user
        permission check; an offline session cannot remain stuck indefinitely.
        """
        from linux_jellyfin import environment
        while not self.stopping.wait(15):
            try:connection=environment()
            except (OSError,ValueError):continue
            if self.stopping.is_set():return
            if connection.get('OPENTE3_JELLYFIN_STARTUP_OFFLINE')!='0':continue
            print('OPENTE3_STARTUP_RECOVERED restarting_with_verified_provider=1',flush=True)
            (self.data/'debian-service-stop.flag').touch()
            return
    def prepare(self):
        folder=self.data/'jellyfin';folder.mkdir(exist_ok=True)
        if os.environ.get('OPENTE3_JELLYFIN_STARTUP_OFFLINE')=='1':
            # Preserve the previously installed lineup, native database,
            # user hides and policy. An unavailable provider is not an empty
            # channel list and must never cause pruning or an import rewrite.
            required=('import-channels.tcl','jellyfin-channel-map.tsv','local-guide-policy.bin',
                      'virtual-channel-setup.tcl','reconcile-channels.tcl')
            if not all((folder/name).is_file() for name in required):
                raise ValueError('Jellyfin is offline and no complete installed lineup is cached')
            self.start_helpers()
            threading.Thread(target=self.recover_online,name='Offline provider recovery',daemon=True).start()
            print('OPENTE3_STARTUP_OFFLINE using_cached_lineup=1',flush=True)
            return
        source=configured_source('api')
        entries=prepare_channels(source,folder/'import-channels.tcl')
        from live_selection import remember_present
        try:remember_present(self.data,source,entries)
        except (OSError,ValueError):pass  # A private-cache failure must not block a verified lineup.
        # Before NPK starts: drop owned channels the current lineup lacks or
        # has renamed, so the import below re-creates them as they are now.
        from repair_linux_channel_duplicates import prune_stale,reset_automatic_hides
        complete=not getattr(source,'channels_incomplete',False)
        if complete:reset_automatic_hides(self.data)
        try:
            refreshing=any(t.get('Key')=='RefreshGuide' and t.get('State')=='Running'
                           for t in source.client.get('ScheduledTasks'))
        except (OSError,ValueError):refreshing=False  # non-admin users can't list tasks
        if not refreshing and complete:prune_stale(self.data,entries)
        # Settings > MIPSdvr > Hide Unavailable Channels (tools/unavailable_hides.py).
        try:
            from unavailable_hides import apply as apply_hides
            apply_hides(self.data)
        except Exception as error:  # never block startup
            print(f'OPENTE3_HIDE_UNAVAILABLE_SKIPPED {type(error).__name__}: {error}',flush=True)
        # Jellyfin channel logos for the guide (tools/channel_logos.py).
        try:
            from channel_logos import prepare as prepare_logos
            from tvlist_channel_assets import promote_pending
            promote_pending(self.data,entries)
            prepare_logos(self.data,source,entries)
        except Exception as error:  # never block startup on logos
            print(f'OPENTE3_CHANNEL_LOGOS_SKIPPED {type(error).__name__}: {error}',flush=True)
        # CreateReal allocates a new source record even if the final merge
        # rejects a duplicate. Query existing source metadata read-only;
        # never call it again for an already-owned channel number.
        import sqlite3
        from jellyfin_guide import channel_script
        database=self.data/'linuxfs/runtime/db/NpkDb.sqlite'
        existing=set()
        if database.exists():
            with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True) as db:
                db.execute('PRAGMA query_only=ON')
                existing={(major,max(0,minor)) for major,minor in db.execute('SELECT majorNumber,minorNumber FROM CsChannel WHERE channelSourceId=1 AND (channelBits&256)!=0')}
        native_rf=(self.data/'native-tuners').is_file()
        logo_majors=[e['number'][0] for e in entries if (folder/'logos'/f"{e['number'][0]}.png").is_file()]
        (folder/'import-channels.tcl').write_text(channel_script(entries,existing=existing,native_rf=native_rf,logo_majors=logo_majors))
        if native_rf:
            # First native playback can precede the post-UI lineup watcher.
            # Publish only the current authorized opaque channel identities;
            # original NPK creation/repair still finishes before UI launch.
            from native_rf import tuning
            from dvr_lineup import _write_mapping
            _write_mapping(self.data,tuning(entries))
        from linux_reconcile_channels import prepare
        prepare(self.data,entries)
        (folder/'jellyfin-channel-map.tsv').write_bytes(channel_map(entries))
        # Native OnNow/banner queries need station/programme records for every
        # permitted channel.  The visible Guide's transport overlay alone does
        # not supply the original banner lookup path.
        epg=folder/'native-epg-startup.tcl'
        try:
            from prepare_native_epg import prepare as prepare_epg
            overlay=self.data/'storage/premiere-overlay.sqlite3'
            fresh=not overlay.is_file() or overlay.stat().st_size<FRESH_OVERLAY_BYTES
            covered=None
            if not fresh:
                from native_epg_refresher import coverage
                try:covered=coverage(self.data/'linuxfs/runtime/db')
                except (OSError,sqlite3.Error,ValueError):pass
            visible=visible_channels(self.data)
            needed=startup_epg_channels(entries,existing,fresh,coverage=covered,visible=visible)
            report=prepare_epg(source,epg,hours=6,channel_numbers=needed,
                budget=STARTUP_EPG_SECONDS,first=visible)
            if report['channels']:
                print('Prepared native guide metadata:',report['channels'],
                      'channels,',report['programmes'],'programmes',flush=True)
            else:epg.unlink(missing_ok=True)
        except ValueError:
            epg.unlink(missing_ok=True)
            print('Native EPG preload deferred: current programme data unavailable',flush=True)
        prepare_policy(source,folder/'local-guide-policy.bin')
        shutil.copyfile(ROOT/'native/complete_virtual_channel_setup.tcl',folder/'virtual-channel-setup.tcl')
        # Host preparation runs with a private umask. The firmware reader
        # and host transports run as the selected desktop account.
        account=runtime_account()
        own_prepared_tree(folder,account)
        self.start_helpers()
        print('Prepared original guide channels:',len(entries),'new:',sum(tuple(e['number']) not in existing for e in entries),flush=True)
    def start_helpers(self):
        self.start('system-info','system_info_host.py')
        self.start('guide-policy','guide_policy_refresher.py')
        # Catalog transports run unprivileged. Only this fixed helper enters
        # original tivosh, after this run's exact native startup lease is ready.
        from dvr_lineup import previous_session
        self.start('native-ratings','native_rating_worker.py',
                   '--after-session',previous_session(self.data),'--not-before',str(time.time_ns()),graceful_timeout=35)
        health_log=(self.data/'channel-health-process.log').open('wb')
        health=subprocess.Popen([sys.executable,str(ROOT/'tools/linux_channel_health.py')],
            stdout=health_log,stderr=subprocess.STDOUT,start_new_session=True)
        background(health)
        self.children.append((health,health_log))
        # The startup import covers 3 hours; keep the original mini guide,
        # banner and Guide programme pane supplied for as long as it runs.
        epg_log=(self.data/'epg-refresh-process.log').open('wb')
        refresher=subprocess.Popen([sys.executable,str(ROOT/'tools/native_epg_refresher.py')],
            stdout=epg_log,stderr=subprocess.STDOUT,start_new_session=True)
        background(refresher)
        background(refresher)
        self.children.append((refresher,epg_log))
        self.graceful_waits[refresher]=125
        # Native tuner DVR (experimental): stream feeder for the recording inputs.
        if (self.data/'native-tuners').is_file():
            self.start('tuner-feeder','tuner_feeder.py')
        from foreground_priority import low_end
        if low_end():
            priority_log=(self.data/'foreground-priority.log').open('wb')
            self.children.append((subprocess.Popen([sys.executable,str(ROOT/'tools/foreground_priority.py')],
                stdout=priority_log,stderr=subprocess.STDOUT,start_new_session=True),priority_log))
        # TiVo standby suspends Linux; waking Linux wakes the TiVo.
        power_log=(self.data/'standby-power-process.log').open('wb')
        power=subprocess.Popen([sys.executable,str(ROOT/'tools/standby_power.py')],
            stdout=power_log,stderr=subprocess.STDOUT,start_new_session=True)
        self.children.append((power,power_log))
        if os.environ.get('OPENTE3_JELLYFIN_STARTUP_OFFLINE')=='1':
            # The cached-lineup path must not start the API bridge: its first
            # permission request would fail again before the firmware runs.
            # Preserve native cached guide replies without granting access or
            # changing channels. recover_online() rebuilds a verified session.
            self.start('guide','guide_bridge.py','--native-epg')
        else:
            self.start('guide','guide_bridge.py','--jellyfin-mode','api','--no-native-sync')
        self.start('media','jellyfin_media.py','--jellyfin-mode','api','--ffmpeg','/usr/bin/ffmpeg')
        self.start('decoder','nexus_decoder.py','--output',self.data/'native-video.live')
        self.start('audio','linux_audio.py','--stats',self.data/'audio-stats.json')
        # Resume the last healthy, visible live channel after start-up.
        self.start('boot-channel','boot_channel.py')
        # The laptop's Wi-Fi behind the firmware's wpa_supplicant interface.
        self.start('wifi-bridge','wifi_bridge.py')
        self.ensure_supervisor()
    def close(self):
        self.stopping.set()
        for child,log in reversed(self.children):
            if child.poll() is None:
                child.terminate()
                try:child.wait(timeout=self.graceful_waits.get(child,3))
                except subprocess.TimeoutExpired:child.kill();child.wait()
            log.close()
