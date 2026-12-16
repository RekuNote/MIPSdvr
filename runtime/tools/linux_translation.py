"""Run original TiVo ELF code through a Linux process-level MIPS translator.

This is instruction translation, not a source-level C++ port or replacement
UI. Firmware resources are mounted read-only. Each attempt has separate
writable runtime directories and bounded execution, with an honest report.
"""
import argparse,hashlib,json,os,platform,re,resource,select,shlex,shutil,socket,subprocess,sys,threading,time
from pathlib import Path
from setup_linux_translation import data_root
from native_tuners import active as native_tuners_active
from linux_host import viewer_path
from inspect_native_runtime import inspect

ROOT=Path(__file__).resolve().parents[1]
FIRMWARE=ROOT/'research/extracted/root'
MUTABLE={'etc','var','run','tmp','db','mnt','dev','proc','sys','volatile'}

def prepare_native_genres(session,data):
    """Stage authored metadata for serial startup, including an offline boot."""
    target=session/'etc/opente3-native-genres.tcl'
    enabled=(data/'native-tuners').is_file()
    if enabled:
        from native_genres import bootstrap_script
        target.write_text(bootstrap_script(),encoding='ascii')
    else:target.unlink(missing_ok=True)
    return enabled


def prepare_channel_categories(session,data):
    """Stage UK channel filtering without changing NPK/UCL or tuning IDs."""
    from appearance import resolve
    if resolve()['layout']!='home_live':return False
    source=Path(data)/'jellyfin/import-channels.json'
    if not source.is_file():return False  # Fresh first-run setup has no lineup yet.
    if source.stat().st_size>4*1024*1024:raise ValueError('Category lineup exceeds its bound')
    from channel_categories import prepare
    prepare(session,json.loads(source.read_text()))
    return True

def prepare_native_live_buffer(session,data):
    """Use the original live cache whenever the native DVR is authorized."""
    marker=session/'run/opente3-native-live-experiment'
    enabled=(native_tuners_active(data) and
             (session/'run/opente3-jellyfin-live-tv-authorized').is_file() and
             not (data/'native-live-ip-fallback').is_file())
    if enabled:marker.touch()
    else:marker.unlink(missing_ok=True)
    return enabled


def channel_number_arguments(session,data,firmware):
    """Use original Settings pixels and one coherent validated view per run."""
    arguments=[]
    try:
        from channel_number_resources import prepare as prepare_numbers_menu,prepare_setup as prepare_setup_numbers_menu
        for prepare in (prepare_numbers_menu,prepare_setup_numbers_menu):
            path,guest=prepare(session,firmware)
            arguments+=['--ro-bind',str(path),guest]
    except (OSError,ValueError) as error:
        print(f'OPENTE3_CHANNEL_NUMBER_MENU_SKIPPED {type(error).__name__}',flush=True)
    try:
        from channel_number_menu import read_lineup
        from channel_number_activation import consume_validation_request,session_configuration
        entries=read_lineup(data)
        configuration=consume_validation_request(session,data,entries)
        if configuration is None:configuration=session_configuration(session,data,entries)
        for key,value in configuration['environment'].items():arguments+=['--setenv',key,value]
        for path,guest in configuration['binds']:arguments+=['--ro-bind',str(path),guest]
    except (OSError,ValueError,KeyError,TypeError) as error:
        # An invalid one-use intent was consumed already. Never silently
        # approve it or stage an ordinary Custom table after that failure.
        print(f'OPENTE3_CHANNEL_NUMBERS_DISABLED {type(error).__name__}',flush=True)
    return arguments

def find_torrent_arguments(data):
    import configparser
    try:
        from find_torrents import arguments
        return arguments(data)
    except (OSError,ValueError,KeyError,TypeError,ImportError,configparser.Error) as error:
        print(f'OPENTE3_FIND_TORRENTS_DISABLED {type(error).__name__}',flush=True)
        return []


def appearance_arguments(session,firmware,overlays=()):
    """Decorate original resources independently of US/UK navigation."""
    from appearance import environment
    from appearance_resources import prepare
    arguments=[]
    for key,value in environment().items():arguments+=['--setenv',key,value]
    for path,guest in prepare(session,firmware,overlays):arguments+=['--ro-bind',str(path),guest]
    return arguments

def build_command(session,tool,trace=False,adapter=False,clock=False,linux_adapter=False,arguments=(),private_dispatch=True,storage=False,script=None,mfs_session=False,graphics=False,splash_session=False,ui_session=False,probe_library=None):
    folder=data_root()/'toolchain'/platform.machine()
    translator=folder/'qemu-mips';sandbox=folder/'bwrap'
    if not translator.is_file() or not sandbox.is_file():raise ValueError('Run setup_linux_translation.py first')
    command=[str(sandbox),'--unshare-user','--uid','0','--gid','0','--unshare-pid','--unshare-ipc',
             '--new-session','--die-with-parent','--clearenv','--tmpfs','/']
    for entry in sorted(FIRMWARE.iterdir()):
        if entry.name in MUTABLE:continue
        if entry.is_symlink():command+=['--symlink',os.readlink(entry),'/'+entry.name]
        else:command+=['--ro-bind',str(entry),'/'+entry.name]
    for name in ('etc','var','run','tmp','db','mnt','volatile'):
        path=(data_root()/'linuxfs/runtime/db') if ui_session and name=='db' else session/name
        if name=='etc':shutil.copytree(FIRMWARE/'etc',path,symlinks=True)
        else:path.mkdir(parents=True,exist_ok=True)
        command+=['--bind',str(path),'/'+name]
    for name in ('var/dev','var/log','var/persist','var/tmp','var/run','db/sqlite_temp','db/certs',
                 'volatile/run','volatile/tmkblock','volatile/etc','volatile/tmp','volatile/lib','volatile/shm','volatile/dev'):
        base=(data_root()/'linuxfs/runtime/db'/name.removeprefix('db/')) if ui_session and name.startswith('db/') else session/name
        base.mkdir(parents=True,exist_ok=True)
    command+=['--ro-bind',str(session/'firmware.log'),'/run/firmware.log']
    # Native tuner DVR (experimental): present the original 4-input section.
    if native_tuners_active(data_root()):
        # TvHwCap's original overrides (IDA libhwcap 0xe2e8/0xe738): four
        # inputs, the TiVo Premiere family maximum (Premiere 4 / XL4).
        # Exported by native/linux_ui_session.sh once the early tivosh steps
        # are done (tivosh blocks at start-up when inputs exist that early).
        command+=['--setenv','OPENTE3_NATIVE_TUNERS','1']
    command+=['--proc','/proc','--dev','/dev','--dir','/sys','--dir','/.opente3',
              '--ro-bind',str(translator),'/.opente3/qemu-mips',
              '--setenv','PATH','/tvbin:/bin:/sbin',
              '--setenv','TIVO_ROOT','/','--setenv','TV_LOCALE','enUS',
              '--setenv','locale_cache','/var/locale-cache','--setenv','hpk_implementation','Gen07',
              '--setenv','TCL_LIBRARY','/lib/tcl','--setenv','OPENTE3_LINUX_USER','1',
              '--setenv','TMK_LOGMIN','priinfo',
              '--setenv','RSWS','false','--setenv','MFS_DEVICE','/dev/sda10',
              '--setenv','primary_drive','sda','--setenv','internal_drive','sda',
              '--setenv','TIVO_HWCAP_NUM_CABLE_CARD_SLOTS','1',
              '--chdir','/tmp']
    from firmware_timezone import arguments as timezone_arguments
    command+=timezone_arguments(session)
    if native_tuners_active(data_root()):
        # Placeholder /dev/nimN, answered by native/linux_user_disk.c.
        nim=session/'nim-device';nim.touch();nim.chmod(0o666)
        for index in range(8):command+=['--bind',str(nim),f'/dev/nim{index}']
        # HPK still requests the clear input mux through pod0 before recpump
        # startup. Only the native adapter's precise routing ioctl is modeled.
        pod=session/'pod-route-device';pod.touch();pod.chmod(0o666)
        command+=['--bind',str(pod),'/dev/pod0']
        # No CableCard for clear-QAM recording inputs; with a slot declared,
        # CableCardAssoc disables every tuner (ResetInputState).
        command+=['--setenv','TIVO_HWCAP_NUM_CABLE_CARD_SLOTS','0']
    if os.environ.get('OPENTE3_FIRST_RUN_NATIVE')=='1':
        command+=['--setenv','OPENTE3_FIRST_RUN_NATIVE','1']
    elif os.environ.get('OPENTE3_FIRST_RUN_ARMABLE')=='1':
        command+=['--setenv','OPENTE3_FIRST_RUN_ARMABLE','1']
    if os.environ.get('OPENTIVO_LIVE_INSTALLER')=='1':
        command+=['--setenv','OPENTIVO_LIVE_INSTALLER','1']
    if storage:
        views=data_root()/'linuxfs/disk-views'
        if not os.path.ismount(views):raise ValueError('Private disk transport is not mounted')
        for entry in sorted(views.iterdir()):command+=['--bind',str(entry),'/dev/'+entry.name]
        command+=['--setenv','OPENTE3_VHD_STORAGE','1']
    if clock or linux_adapter:
        library=data_root()/('adapters/libopente3-linux-user.so' if linux_adapter else 'adapters/libopente3-linux-clock.so')
        if not library.is_file():raise ValueError('Linux clock adapter has not been built')
        cpuinfo=session/'cpuinfo'
        cpuinfo.write_text('system type\t: MIPSdvr Linux user translation\nprocessor\t: 0\ncpu model\t: MIPS 24Kf\ncycle counter frequency\t: 1000000\n')
        command+=['--ro-bind',str(cpuinfo),'/proc/cpuinfo','--ro-bind',str(library),'/.opente3/clock.so']
    preload='/.opente3/clock.so'
    if graphics:
        from guest_nexus import video_timings
        nexus=data_root()/'adapters/libopente3-linux-nexus.so'
        if not nexus.is_file():raise ValueError('Build the Linux Nexus adapter first')
        timing=session/'etc/opente3-video-timings'
        timing.write_bytes(video_timings(FIRMWARE/'platform/lib/modules/bcm7405.ko'))
        command+=['--ro-bind',str(nexus),'/.opente3/nexus.so']
        preload+=':/.opente3/nexus.so'
        if ui_session:
            command+=['--setenv','OPENTE3_HOST_GRAPHICS','1']
    program='/bin/sh' if tool=='sh' else '/tvbin/'+tool
    if script:
        command+=['--ro-bind',str(script.resolve(strict=True)),'/.opente3/probe.tcl']
        arguments=['/.opente3/probe.tcl',*arguments]
    if probe_library:
        library=probe_library.resolve(strict=True)
        if library.parent!=(data_root()/'adapters').resolve():raise ValueError('Probe library must belong to MIPSdvr adapters')
        command+=['--ro-bind',str(library),'/etc/'+library.name]
        preload='/etc/'+library.name+':'+preload
        if os.environ.get('OPENTE3_FAST_LIVE_PROBE')=='1':(session/'run/opente3-fast-live-probe').touch()
    if mfs_session:
        startup=session/'session.sh'
        startup.write_text(('''#!/bin/sh
set -eu
'''+('/tvbin/TvGraphicsCompositorDaemon -start\n' if graphics else '')+'''
/tvbin/mfsd &
mfs_pid=$!
ready=0
for attempt in 1 2 3 4 5 6 7 8 9 10; do
    if /bin/grep -Fq 'TOTAL for mfsd' /run/firmware.log; then ready=1; break; fi
    kill -0 "$mfs_pid" || exit 1
    /bin/sleep 1
done
[ "$ready" = 1 ] || { echo 'MFS did not become ready' >&2; exit 1; }
exec /tvbin/tivosh "$@"
'''))
        command+=['--ro-bind',str(startup),'/.opente3/session.sh']
        program='/bin/sh';arguments=['/.opente3/session.sh',*arguments]
    if splash_session:
        startup=session/'splash.sh'
        startup.write_text('''#!/bin/sh
set -eu
/tvbin/TvGraphicsCompositorDaemon -start
/tvbin/osdwriter /platform/splashscreens/enUS/AlmostThere.png &
/bin/sleep 2
/tvbin/TvGraphicsCompositorDaemon -framebuffer /run/original-frame.png
''')
        command+=['--ro-bind',str(startup),'/.opente3/splash.sh']
        program='/bin/sh';arguments=['/.opente3/splash.sh']
    if ui_session:
        command+=['--unshare-net','--cap-add','CAP_NET_ADMIN','--cap-add','CAP_NET_RAW',
                  '--setenv','OPENTE3_PRIVATE_NETWORK','1']
        # The old MIPS iptables uses architecture-specific socket options that
        # qemu-user does not translate. Use the host's real firewall utility,
        # operating exclusively on this task's private network namespace.
        firewall=folder/'xtables-nft-multi'
        dependencies=subprocess.check_output(['ldd',str(firewall)],text=True,env={**os.environ,'LD_LIBRARY_PATH':str(folder)})
        command+=['--dir','/.opente3/host','--ro-bind',str(firewall),'/.opente3/iptables-native',
                  '--ro-bind',str(folder/'xtables'),'/.opente3/xtables']
        for library in sorted(set(re.findall(r'(/[^\s()]+)',dependencies))):
            command+=['--ro-bind',library,'/.opente3/host/'+Path(library).name]
        firewall_script=session/'iptables'
        firewall_script.write_text('''#!/bin/sh
unset LD_PRELOAD LD_LIBRARY_PATH
export XTABLES_LIBDIR=/.opente3/xtables
exec /.opente3/host/ld-linux-x86-64.so.2 --library-path /.opente3/host /.opente3/iptables-native iptables "$@"
''');firewall_script.chmod(0o755)
        command+=['--ro-bind',str(firewall_script),'/sbin/iptables']
        # Real DHCP cannot work inside this private network; tools/host_network.py
        # stands in for /sbin/dhclient and reports the laptop's real network.
        dhclient=session/'dhclient'
        from host_network import dhclient_script
        dhclient.write_text(dhclient_script());dhclient.chmod(0o755)
        command+=['--ro-bind',str(dhclient),'/sbin/dhclient']
        # wpa_supplicant's control socket is answered from NetworkManager by
        # tools/wifi_bridge.py; the firmware only needs the process to exist.
        supplicant=session/'wpa_supplicant'
        supplicant.write_text('#!/bin/sh\n# MIPSdvr: see tools/wifi_bridge.py\nexec sleep 2147483647\n')
        supplicant.chmod(0o755)
        command+=['--ro-bind',str(supplicant),'/sbin/wpa_supplicant']
        for source,target in (('check_sql_schema','check-sql-schema'),('configure_image_base','configure-image-base'),
                              ('select_ui_mode','select-ui-mode'),('complete_offline_setup','complete-setup'),
                              ('wait_channel_service','wait-channel-service')):
            shutil.copyfile(ROOT/f'native/{source}.tcl',session/f'etc/opente3-{target}.tcl')
        shutil.copyfile(ROOT/'native/export_live_channel_defs.tcl',session/'etc/opente3-export-channel-defs.tcl')
        (session/'etc/opente3-image-base-url').write_text('file:///tvbin/haxeapps/tivo_tcdui/images/\n')
        (session/'etc/opente3-enable-tcp-remote').touch()
        for name in (() if os.environ.get('OPENTE3_FIRST_RUN_NATIVE')=='1' else ('import-channels.tcl','jellyfin-channel-map.tsv','local-guide-policy.bin','virtual-channel-setup.tcl','reconcile-channels.tcl')):
            # A cached permission check must retain its real age during an
            # offline boot; copying it must not create a fresh capability lease.
            copy_file=shutil.copy2 if name=='local-guide-policy.bin' else shutil.copyfile
            copy_file(data_root()/'jellyfin'/name,session/('etc/opente3-'+name))
        epg=data_root()/'jellyfin/native-epg-startup.tcl'
        if (session/'etc/opente3-jellyfin-channel-map.tsv').exists():
            # Default selection is staged below, after this session's actual
            # channel-number view has been validated and prepared.
            # The virtual board exposes one primary video resource (1).
            # Initial URI playback precedes the first TuneCommand; later
            # native tunes replace this with the resource they actually use.
            (session/'run/opente3-live-resource').write_text('1\n')
        if epg.is_file():shutil.copyfile(epg,session/'etc/opente3-native-epg-startup.tcl')
        prepare_native_genres(session,data_root())
        if prepare_channel_categories(session,data_root()):
            command+=['--setenv','OPENTE3_CHANNEL_CATEGORY_ADAPTER','1']
        if os.environ.get('OPENTE3_JELLYFIN_LIVE_TV_VERIFIED')=='1':
            shutil.copyfile(ROOT/'native/configure_jellyfin_service.tcl',session/'etc/opente3-local-service.tcl')
            (session/'run/opente3-jellyfin-live-tv-authorized').touch()
        prepare_native_live_buffer(session,data_root())
        atlas=(FIRMWARE/'opt/tivo/atlas.prg.config').read_text()
        options=[token for line in atlas.splitlines() if line.startswith('ARGVEC ') for token in shlex.split(line[len('ARGVEC'):])]
        if not options or options[0]!='SiHost':raise ValueError('Unrecognized original Atlas configuration')
        (session/'etc/opente3-atlas-args').write_text('set -- '+shlex.join(options[1:])+'\n')
        config=FIRMWARE/'tvbin/haxeapps/tivo_tcdui/config.xml';updated=session/'haxe-config.xml'
        original=config.read_bytes();needle=b'<JsonPort>1400</JsonPort>'
        if original.count(needle)!=1:raise ValueError('Unrecognized original Mind endpoint configuration')
        updated.write_bytes(original.replace(needle,b'<JsonPort>1401</JsonPort>'))
        proxy=session/'etc/opente3-to-host'
        forward=data_root()/'toolchain/mips/mind-forward'
        if forward.is_file():
            command+=['--ro-bind',str(forward),'/.opente3/mind-forward']
            proxy.write_text('#!/.opente3/busybox sh\nexec /.opente3/mind-forward 10.0.2.2 11401\n')
        else:proxy.write_text('#!/.opente3/busybox sh\nexec /.opente3/busybox nc 10.0.2.2 11401\n')
        proxy.chmod(0o755)
        local=session/'etc/opente3-to-local'
        local.write_text('#!/.opente3/busybox sh\nexec /.opente3/busybox nc 127.0.0.1 1400\n');local.chmod(0o755)
        command+=['--ro-bind',str(updated),'/tvbin/haxeapps/tivo_tcdui/config.xml']
        if os.environ.get('OPENTE3_FIRST_RUN_NATIVE')=='1' or os.environ.get('OPENTE3_FIRST_RUN_ARMABLE')=='1':
            # Session copy with the Jellyfin prompt (also used by Add Jellyfin
            # Server); the original resource file is unchanged.
            from first_run_resources import prepare as prepare_first_run, RESOURCE
            resource=prepare_first_run(session,FIRMWARE)
            command+=['--ro-bind',str(resource),'/'+str(RESOURCE)]
        # Native Settings "Disable Autoboot" entry, only while autoboot is on.
        # A session copy is bound over the original menu resource; the
        # original file is unchanged (tools/settings_autoboot.py).
        try:
            from settings_autoboot import MENU as SETTINGS_MENU, prepare as prepare_settings_menu
            menu=prepare_settings_menu(session,FIRMWARE)
        except (OSError,ValueError) as error:
            menu=None;print(f'OPENTE3_SETTINGS_AUTOBOOT_SKIPPED {type(error).__name__}',flush=True)
        if menu:command+=['--ro-bind',str(menu),'/'+str(SETTINGS_MENU)]
        # Settings > MIPSdvr submenu (tools/opente3_menu.py): a session copy of
        # the Channels menu screen, original bytes until MIPSdvr is opened.
        try:
            from opente3_menu import prepare as prepare_opente3_menu, MENU as OPENTE3_SCREEN
            command+=['--ro-bind',str(prepare_opente3_menu(session,FIRMWARE)),'/'+str(OPENTE3_SCREEN)]
        except (OSError,ValueError) as error:
            print(f'OPENTE3_MENU_SKIPPED {type(error).__name__}: {error}',flush=True)
        try:
            from library_list_resources import prepare as prepare_library_list, RESOURCE as LIBRARY_LIST
            command+=['--ro-bind',str(prepare_library_list(session,FIRMWARE)),'/'+str(LIBRARY_LIST)]
        except (OSError,ValueError) as error:
            print(f'OPENTE3_LIBRARY_LIST_RESOURCE_SKIPPED {type(error).__name__}',flush=True)
        from host_settings_resources import prepare as prepare_host_settings
        for path,guest in prepare_host_settings(session,FIRMWARE):command+=['--ro-bind',str(path),guest]
        command+=channel_number_arguments(session,data_root(),FIRMWARE)
        if (session/'etc/opente3-jellyfin-channel-map.tsv').is_file():
            from live_selection import publish
            publish(data_root(),session.name,initial=True)
        # Jellyfin channel logos (tools/channel_logos.py, native/channel_logos.c).
        logos=data_root()/'jellyfin/logos'
        logos.mkdir(parents=True,exist_ok=True)
        command+=['--ro-bind',str(logos),'/.opente3/logos']
        # Native My Shows Options and the provider share this one preference.
        from jellyfin_myshows_display import ensure_preference
        command+=['--bind',str(ensure_preference()),'/etc/opente3-myshows-release-year']
        # Host facts are display-only: bind the containing directory so the
        # information helper can atomically refresh timestamps during a run.
        if os.environ.get('OPENTIVO_LIVE_INSTALLER')!='1':
            from system_info_host import prepare as prepare_host_info
            info=prepare_host_info(data_root())
            from scene_visibility import prepare as prepare_host_scene
            prepare_host_scene(data_root(),session.name)
            defaults=data_root()/'native-settings-defaults'
            if not defaults.exists():defaults.write_text('0\n');defaults.chmod(0o600)
            command+=['--bind',str(defaults),'/etc/opentivo-display-defaults']
            command+=['--ro-bind',str(info),'/etc/opentivo-system-info',
                      '--bind',str(info/'central-visible'),'/etc/opentivo-central-visible']
            status=Path('/run/opentivo-update')
            if not status.is_dir():
                # Older installations can start before the updater service is installed.
                status=info/'update-unavailable';status.mkdir(mode=0o700,exist_ok=True)
            command+=['--ro-bind',str(status),'/etc/opentivo-update']
            # The native app lifecycle adapter sees only these two markers;
            # the browser profile, cookies and app data stay outside the guest.
            application=data_root()/'youtube/control';application.mkdir(parents=True,mode=0o700,exist_ok=True)
            events=application/'native-transition'
            if not events.exists():events.write_text('');events.chmod(0o600)
            command+=['--ro-bind',str(application),'/etc/opentivo-youtube',
                      '--bind',str(events),'/etc/opentivo-youtube-events']
            netflix=data_root()/'netflix/control';netflix.mkdir(parents=True,mode=0o700,exist_ok=True)
            events=netflix/'native-transition'
            if not events.exists():events.write_text('');events.chmod(0o600)
            command+=['--ro-bind',str(netflix),'/etc/opentivo-netflix',
                      '--bind',str(events),'/etc/opentivo-netflix-events']
            android=data_root()/'android-presentation/control'
            if not android.is_dir():android=session/'run/android-disabled';android.mkdir(mode=0o700,exist_ok=True)
            events=android/'native-transition'
            if not events.exists():events.touch();events.chmod(0o600)
            command+=['--ro-bind',str(android),'/etc/opentivo-android',
                      '--bind',str(events),'/etc/opentivo-android-events']
            # Apps catalogue revision (native_apps.publish_revision). Always
            # bound, even before Android is first enabled: the folder is the
            # bind source and its file is atomically replaced in place.
            from native_apps import REVISION_GUEST,prepare_revision
            command+=['--ro-bind',str(prepare_revision(data_root())),REVISION_GUEST]
            previews=data_root()/'jellyfin/native-myshows-previews'
            previews.mkdir(parents=True,mode=0o700,exist_ok=True)
            command+=['--ro-bind',str(previews),'/.opente3/myshows-previews']
        # DVR Name chosen in setup, read by native/device_name.c in tivoapp.
        try:
            from jellyfin_mind import device_name
            name=device_name()
            if name:(session/'etc/opentivo-device-name').write_text(name+'\n',encoding='utf-8')
            # System Information's DVR Name (tools/system_info_name.py).
            from system_info_name import prepare as prepare_system_info
            bound=prepare_system_info(session,FIRMWARE,name)
            if bound:command+=['--ro-bind',str(bound[0]),bound[1]]
        except (OSError,ImportError,ValueError) as error:
            print(f'OPENTE3_DEVICE_NAME_SKIPPED {type(error).__name__}',flush=True)
        # Classic TiVo Central wording/item set (tools/central_menu_resources.py);
        # session copies are bound over the original locale resource.
        command+=find_torrent_arguments(data_root())
        try:
            from central_menu_resources import prepare as prepare_central_menu
            for path,guest in prepare_central_menu(session,FIRMWARE):command+=['--ro-bind',str(path),guest]
        except (OSError,ValueError) as error:
            print(f'OPENTE3_CENTRAL_MENU_SKIPPED {type(error).__name__}: {error}',flush=True)
        try:
            from browse_resources import prepare as prepare_browse_resources
            for path,guest in prepare_browse_resources(session,FIRMWARE):command+=['--ro-bind',str(path),guest]
        except (OSError,ValueError) as error:
            print(f'OPENTE3_BROWSE_LAYOUT_SKIPPED {type(error).__name__}',flush=True)
        try:
            from uk_series_resources import prepare as prepare_uk_series
            overlays=[(command[n+1],command[n+2]) for n in range(len(command)-2) if command[n]=='--ro-bind']
            for path,guest in prepare_uk_series(session,FIRMWARE,overlays):command+=['--ro-bind',str(path),guest]
        except (OSError,ValueError) as error:
            print(f'OPENTE3_UK_SERIES_LABELS_SKIPPED {type(error).__name__}',flush=True)
        try:
            from error_support_copy import prepare as prepare_error_support
            overlays=[(command[n+1],command[n+2]) for n in range(len(command)-2) if command[n]=='--ro-bind']
            for path,guest in prepare_error_support(session,FIRMWARE,overlays):command+=['--ro-bind',str(path),guest]
        except (OSError,ValueError) as error:
            print(f'OPENTE3_ERROR_SUPPORT_COPY_SKIPPED {type(error).__name__}',flush=True)
        try:
            from uk_date_resources import prepare as prepare_uk_dates
            overlays=[(command[n+1],command[n+2]) for n in range(len(command)-2) if command[n]=='--ro-bind']
            for path,guest in prepare_uk_dates(session,FIRMWARE,overlays):command+=['--ro-bind',str(path),guest]
        except (OSError,ValueError) as error:
            print(f'OPENTE3_UK_DATES_SKIPPED {type(error).__name__}',flush=True)
        try:
            from episode_display import prepare_resources as prepare_episode_labels
            overlays=[(command[n+1],command[n+2]) for n in range(len(command)-2) if command[n]=='--ro-bind']
            for path,guest in prepare_episode_labels(session,FIRMWARE,overlays):command+=['--ro-bind',str(path),guest]
        except (OSError,ValueError) as error:
            print(f'OPENTE3_EPISODE_LABELS_SKIPPED {type(error).__name__}',flush=True)
        overlays=[(command[n+1],command[n+2]) for n in range(len(command)-2) if command[n]=='--ro-bind']
        command+=appearance_arguments(session,FIRMWARE,overlays)
        for name in ('pod-socket','tvbus-switcher'):
            transport=data_root()/'adapters'/name
            if not transport.is_file():raise ValueError('Build the current Linux session transport adapter: '+name)
            command+=['--ro-bind',str(transport),'/.opente3/'+name]
        command+=['--ro-bind',str(ROOT/'research/brf/boot/bin/busybox'),'/.opente3/busybox']
        fifo=session/'ircatch0';os.mkfifo(fifo)
        panel=session/'frontpanel';panel.touch()
        command+=['--bind',str(fifo),'/dev/ircatch0','--bind',str(panel),'/dev/frontpanel',
                  '--ro-bind',str(ROOT/'native/linux_ui_session.sh'),'/.opente3/ui-session.sh']
        program='/bin/sh';arguments=['/.opente3/ui-session.sh']
    if private_dispatch:
        dispatch=folder/'opente3-dispatch'
        if not dispatch.is_file():raise ValueError('Build the private Linux executable dispatcher first')
        command+=['--cap-add','CAP_SYS_ADMIN','--dir','/.opente3/binfmt',
                  '--ro-bind',str(dispatch),'/.opente3/init','--ro-bind',str(dispatch),'/.opente3/dispatch']
        if clock or linux_adapter:command+=['--setenv','OPENTE3_LINUX_ADAPTER','1']
        command+=['--setenv','OPENTE3_PRELOAD',preload]
        if trace:command+=['--setenv','OPENTE3_TRACE','1']
        command+=['/.opente3/init','--init',program]
    else:
        command+=['/.opente3/qemu-mips','-L','/','-E','LD_LIBRARY_PATH=/lib:/platform/lib','-0',tool]
        if clock or linux_adapter:command+=['-E','LD_PRELOAD='+preload]
        if trace:command+=['-strace']
        command+=[program]
    if adapter:
        raise ValueError('The full-system hardware adapter has not yet been validated in Linux user mode')
    command+=arguments
    return command

class FirmwareLog:
    """Collect the original logger's Unix datagrams in the private runtime."""
    def __init__(self,session):
        self.session=session;self.stopped=threading.Event()
    def __enter__(self):
        self.path=self.session/'var/dev/log';self.path.parent.mkdir(parents=True,exist_ok=True)
        self.socket=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
        self.socket.bind(str(self.path));self.socket.settimeout(.2)
        self.output=(self.session/'firmware.log').open('wb')
        self.thread=threading.Thread(target=self.receive,daemon=True);self.thread.start()
        return self
    def receive(self):
        while not self.stopped.is_set():
            try:data=self.socket.recv(65536)
            except socket.timeout:continue
            self.output.write(data.rstrip(b'\0\n')+b'\n');self.output.flush()
    def __exit__(self,*exc):
        self.stopped.set();self.thread.join();self.socket.close();self.output.close()
        self.path.unlink()

def start_private_network(session,info_fd):
    """Attach only the sandbox namespace; leave host routes/firewalls alone."""
    payload=b'';deadline=time.monotonic()+5
    while b'child-pid' not in payload:
        remaining=deadline-time.monotonic()
        if remaining<=0 or not select.select([info_fd],[],[],remaining)[0]:raise TimeoutError('No sandbox namespace PID')
        piece=os.read(info_fd,4096)
        if not piece:raise RuntimeError('Sandbox closed its namespace information pipe')
        payload+=piece
    pid=int(re.search(rb'"child-pid"\s*:\s*(\d+)',payload)[1])
    (session/'namespace.json').write_text(json.dumps({'child_pid':pid,'private_network':True}))
    folder=data_root()/'toolchain'/platform.machine();api=session/'slirp.sock'
    ready_read,ready_write=os.pipe();output=(session/'network.log').open('wb')
    process=subprocess.Popen([str(folder/'slirp4netns'),'-c','--ready-fd',str(ready_write),
        '--api-socket',str(api),str(pid),'eth0'],pass_fds=(ready_write,),stdout=output,stderr=subprocess.STDOUT,
        env={**os.environ,'LD_LIBRARY_PATH':str(folder)})
    os.close(ready_write)
    try:
        if not select.select([ready_read],[],[],8)[0] or os.read(ready_read,1)!=b'1':
            raise RuntimeError('Private networking did not become ready; see network.log')
        for host_port,guest_port in ((11400,1402),(31340,31339)):
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as control:
                control.settimeout(3);control.connect(str(api))
                control.sendall(json.dumps({'execute':'add_hostfwd','arguments':{'proto':'tcp','host_addr':'127.0.0.1',
                    'host_port':host_port,'guest_addr':'10.0.2.100','guest_port':guest_port}}).encode()+b'\n')
                reply=json.loads(control.recv(4096))
                if 'error' in reply:raise RuntimeError('Private forwarding failed: '+str(reply['error']))
        # Real laptop network for the firmware's own network code.
        try:
            from host_network import prepare as prepare_host_network
            prepare_host_network(session,pid)
        except (OSError,subprocess.SubprocessError,ValueError) as error:
            print(f'OPENTE3_HOST_NETWORK_SKIPPED {type(error).__name__}: {error}',flush=True)
        (session/'run/opente3-network-ready').touch()
        return process,output
    except BaseException:
        process.terminate();process.wait(timeout=3);output.close();raise
    finally:os.close(ready_read)

def main():
    global FIRMWARE
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--tool',default='tivoapp',choices=('tivoapp','tivosh','mfsd','shmemd','sh','TvGraphicsCompositorDaemon'))
    cli.add_argument('--seconds',type=float,default=10)
    cli.add_argument('--trace',action='store_true')
    cli.add_argument('--clock-adapter',action='store_true')
    cli.add_argument('--linux-adapter',action='store_true')
    cli.add_argument('--argument',action='append',default=[],help='argument passed to the original firmware tool')
    cli.add_argument('--direct-dispatch',action='store_true',help='diagnostic: launch only one ELF, without child executable translation')
    cli.add_argument('--storage',action='store_true',help='attach private VHD partition views with separate COW writes')
    cli.add_argument('--mfs-session',action='store_true',help='start original mfsd and tivosh in one private IPC namespace')
    cli.add_argument('--script',type=Path,help='Tcl script executed by the original tivosh')
    cli.add_argument('--probe-library',type=Path,help='task-owned MIPS diagnostic library bound into /etc')
    cli.add_argument('--graphics',action='store_true',help='attach the software Nexus hardware backend')
    cli.add_argument('--splash-session',action='store_true',help='capture the original firmware splash through its compositor')
    cli.add_argument('--ui-session',action='store_true',help='start the original UI service stack in a bounded translation session')
    cli.add_argument('--stop-file',type=Path,help='private launcher stop signal for this UI session')
    cli.add_argument('--check',action='store_true',help='verify the original binary/library closure without executing it')
    args=cli.parse_args()
    if sys.platform!='linux':cli.error('Run this launcher inside Linux or WSL')
    maximum=86400 if args.ui_session else 60
    if not 1<=args.seconds<=maximum:cli.error(f'Probe duration must be between 1 and {maximum} seconds')
    if args.mfs_session and not (args.tool=='tivosh' and args.storage and args.linux_adapter and not args.direct_dispatch):
        cli.error('--mfs-session requires --tool tivosh --storage --linux-adapter and private executable dispatch')
    if args.splash_session and not (args.graphics and args.linux_adapter and not args.mfs_session):
        cli.error('--splash-session requires --graphics --linux-adapter')
    if args.ui_session and not (args.graphics and args.storage and args.linux_adapter and not args.mfs_session and not args.splash_session):
        cli.error('--ui-session requires --graphics --storage --linux-adapter')
    data=data_root();linuxfs=data/'linuxfs'
    if os.path.ismount(linuxfs) and (linuxfs/'firmware/tvbin/tivoapp').is_file():
        FIRMWARE=linuxfs/'firmware';sessions=linuxfs/'sessions'
    elif not args.check:
        cli.error('Mount the private Linux runtime image first using tools/run_linux_translation_host.py')
    else:sessions=data/'sessions'
    sessions.mkdir(parents=True,exist_ok=True)
    session=sessions/(time.strftime('%Y%m%d-%H%M%S')+'-'+str(os.getpid()));session.mkdir()
    inventory=inspect(FIRMWARE,Path('tvbin/tivoapp'),['/lib','/platform/lib'])
    (session/'elf-inventory.json').write_text(json.dumps(inventory,indent=2))
    binary=FIRMWARE/'tvbin/tivoapp'
    with binary.open('rb') as source:before=hashlib.file_digest(source,'sha256').hexdigest()
    result={'engine':'qemu-linux-user','host_arch':platform.machine(),'tool':args.tool,
            'source_sha256':before,'source_unchanged':True,'ui_rendered':False,
            'status':'checked' if args.check else 'not_started'}
    if inventory['missing'] or inventory['invalid_objects'] or not inventory['interpreter_present']:
        result['status']='incomplete_firmware';print('Original runtime dependencies are incomplete')
    elif not args.check:
        command=build_command(session,args.tool,args.trace,clock=args.clock_adapter,linux_adapter=args.linux_adapter,
                              arguments=args.argument,private_dispatch=not args.direct_dispatch,storage=args.storage,
                              script=args.script,mfs_session=args.mfs_session,graphics=args.graphics,splash_session=args.splash_session,ui_session=args.ui_session,probe_library=args.probe_library)
        presenter=None;presentation_log=None;rasterizer=None;raster_log=None
        if args.ui_session:
            raster_tool=data/'toolchain'/platform.machine()/'opente3-graphics'
            if not raster_tool.is_file():raise ValueError('Build the native Nexus raster adapter first')
            raster_socket=session/'run/opente3-host-graphics.sock'
            raster_log=(session/'host-graphics.log').open('wb')
            rasterizer=subprocess.Popen([str(raster_tool),str(session/'run/opente3-nexus-heap'),str(raster_socket)],
                stdout=raster_log,stderr=subprocess.STDOUT)
            for attempt in range(100):
                if raster_socket.exists():break
                if rasterizer.poll() is not None:raise RuntimeError('Native Nexus raster adapter failed')
                time.sleep(.01)
            else:raise TimeoutError('Native Nexus raster adapter socket did not become ready')
            present_session=data/'linux-present-session.json'
            present_session.write_text(json.dumps({'linux_user_heap':str(session/'run/opente3-nexus-heap'),
                                                   'serial_log':str(session/'firmware.log'),
                                                   'hold_boot_frame':True,
                                                   'first_run':os.environ.get('OPENTE3_FIRST_RUN_NATIVE')=='1'}))
            presentation_log=(session/'presentation.log').open('wb')
            presenter=subprocess.Popen([sys.executable,str(ROOT/'tools/present_server.py'),str(data/'completed-frames.live'),
                '--session',str(present_session),'--tcp-port','11413','--events',str(session/'frame-events.jsonl')],stdout=presentation_log,stderr=subprocess.STDOUT)
            viewer={'engine':'qemu-linux-user','linux_user':True,'running':True,'direct_framebuffer':True,'remote_port':31340,
                    'completed_frame_file':viewer_path(data/'completed-frames.live'),
                    'serial_log':viewer_path(session/'firmware.log'),
                    'frame_tcp_port':11413,
                    'stop_file':viewer_path(data/('ui-stop-'+session.name)),
                    'session_file':viewer_path(data/'viewer-session.json'),'session_id':session.name}
            (data/'viewer-session.json').write_text(json.dumps(viewer,indent=2))
        started=time.monotonic()
        with FirmwareLog(session), (session/'process.log').open('wb') as output:
            read_fd,write_fd=os.pipe();network=None;network_output=None
            if args.ui_session:command[1:1]=['--info-fd',str(write_fd)]
            process=subprocess.Popen(command,stdout=output,stderr=subprocess.STDOUT,start_new_session=True,
                                     pass_fds=(write_fd,) if args.ui_session else (),
                                     preexec_fn=lambda:resource.setrlimit(resource.RLIMIT_CORE,(0,0)))
            os.close(write_fd)
            try:
                if args.ui_session:network,network_output=start_private_network(session,read_fd)
                if args.ui_session:
                    deadline=time.monotonic()+args.seconds
                    next_snapshot=0
                    while process.poll() is None:
                        if (args.stop_file or data/('ui-stop-'+session.name)).exists():
                            result['status']='user_stop';break
                        if time.monotonic()>=deadline:raise subprocess.TimeoutExpired(command,args.seconds)
                        if time.monotonic()>=next_snapshot:
                            # Keep bounded diagnostics reachable from Windows
                            # even if WSL refuses an additional exec session.
                            for log_name in ('process','firmware'):
                                source=session/(log_name+'.log')
                                if source.exists():
                                    with source.open('rb') as log:
                                        log.seek(max(0,log.seek(0,2)-262144))
                                        (data/('live-'+log_name+'-tail.log')).write_bytes(log.read())
                            next_snapshot=time.monotonic()+2
                        try:process.wait(timeout=.1)
                        except subprocess.TimeoutExpired:pass
                if result.get('status')!='user_stop':
                    result['exit_code']=process.wait(timeout=args.seconds)
                    result['status']='exited'
            except subprocess.TimeoutExpired:
                process.terminate()
                try:process.wait(timeout=3)
                except subprocess.TimeoutExpired:process.kill();process.wait()
                result['status']='probe_timeout'
            finally:
                os.close(read_fd)
                if process.poll() is None:
                    process.terminate()
                    try:process.wait(timeout=3)
                    except subprocess.TimeoutExpired:process.kill();process.wait()
                if network:
                    network.terminate();network.wait(timeout=3);network_output.close()
                if presenter:
                    presenter.terminate();presenter.wait(timeout=3);presentation_log.close()
                if rasterizer:
                    rasterizer.terminate();rasterizer.wait(timeout=3);raster_log.close()
                if args.ui_session:
                    viewer['running']=False
                    (data/'viewer-session.json').write_text(json.dumps(viewer,indent=2))
        result['elapsed_seconds']=round(time.monotonic()-started,3)
        with (session/'process.log').open('rb') as log:
            log.seek(max(0,log.seek(0,2)-6500));print(log.read().decode(errors='replace'))
        print('Original firmware log:')
        print((session/'firmware.log').read_text(errors='replace')[-6500:])
        firmware_log=(session/'firmware.log').read_text(errors='replace')
        result['firmware_fatal']='Tmk Fatal Error:' in firmware_log or 'Encore: FATAL:' in firmware_log
        result['ready_services']=re.findall(r'TOTAL for ([A-Za-z0-9_]+)',firmware_log)
        with (session/'process.log').open(errors='replace') as log:
            result['mfs_attach_verified']=any(line.strip()=='OPENTE3_MFS_ATTACH_OK' for line in log)
        if args.trace:
            descriptors={};mappings=[]
            with (session/'process.log').open(errors='replace') as log:
                for line in log:
                    opened=re.match(r'^(\d+) open\("([^"]+)".* = (\d+)$',line.strip())
                    if opened:descriptors[(opened[1],opened[3])]=opened[2]
                    mapped=re.match(r'^(\d+) mmap\(NULL,(\d+),.*?,(\d+),0\) = (0x[0-9a-f]+)$',line.strip())
                    if mapped and (mapped[1],mapped[3]) in descriptors:
                        mappings.append({'pid':int(mapped[1]),'path':descriptors[(mapped[1],mapped[3])],
                                         'address':mapped[4],'size':int(mapped[2])})
            (session/'loaded-maps.json').write_text(json.dumps(mappings,indent=2))
        if args.splash_session:
            frame=session/'run/original-frame.png'
            result['frame_captured']=frame.is_file() and frame.stat().st_size>8 and frame.read_bytes()[:8]==b'\x89PNG\r\n\x1a\n'
            heap=session/'run/opente3-nexus-heap'
            if heap.is_file():
                from capture_nexus_surface import surfaces
                import struct
                data=heap.read_bytes();display=struct.unpack_from('>I',data,86028+164+148)[0]
                item=next((surface for surface in surfaces(data) if surface['id']==display),None)
                if item and (item['format'],item['width'],item['height'])==(10,720,480):
                    pixels=data[item['pixels']:item['pixels']+item['pitch']*item['height']]
                    if len(set(pixels))>=16:
                        result['frame_captured']=True;result['frame_kind']='firmware_boot_splash'
                        result['captured_surface']=item
    with binary.open('rb') as source:result['source_unchanged']=hashlib.file_digest(source,'sha256').hexdigest()==before
    (session/'result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2));print('Session:',session)
    if not result['source_unchanged']:raise RuntimeError('Original executable checksum changed')
    if result['status']=='probe_timeout':return 124
    if result['status']=='incomplete_firmware':return 1
    return 1 if result.get('exit_code',0)!=0 or result.get('firmware_fatal') or (args.splash_session and not result.get('frame_captured')) else 0

if __name__=='__main__':raise SystemExit(main())
