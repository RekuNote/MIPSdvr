"""Mount only MIPSdvr's private regular-file image, then run as its user."""
import fcntl,json,os,shutil,subprocess,sys,time
from pathlib import Path
from setup_linux_translation import ROOT,data_root
from native_tuners import active as native_tuners_active,storage_cap_gib
from linux_host import runtime_account,user_command

# A restored Premiere overlay can contain millions of pages. Cold starts after
# a host reboot can take several minutes while the page index is rebuilt.
STORAGE_STARTUP_TIMEOUT=900

def prepare_android_control(data,host_config=Path('/etc/opente3/host.json')):
    # Bind the same service-owned control directory on the very first boot,
    # before Android is installed/enabled. Later presenter publications then
    # reach this namespace without another runtime restart. This only prepares
    # empty IPC paths; it never starts Android or requires its packages/images.
    if not host_config.is_file():return False
    try:
        from android_access import prepare
        prepare(data)
    except (ImportError,OSError,ValueError,RuntimeError) as error:
        # A broken optional Android setup must not prevent normal DVR startup.
        print('OPENTE3_ANDROID_CONTROL_SKIPPED '+type(error).__name__,flush=True)
        return False
    return True

def wait_storage_mount(storage,disk_mount):
    # A DVR overlay can contain millions of pages. Its mandatory exact page
    # count must finish before FUSE becomes ready, especially with a cold cache.
    deadline=time.monotonic()+STORAGE_STARTUP_TIMEOUT
    print('OPENTE3_STORAGE_WAIT timeout_seconds='+str(STORAGE_STARTUP_TIMEOUT),flush=True)
    while not os.path.ismount(disk_mount):
        if storage.poll() is not None:raise RuntimeError('Private disk transport failed; see storage-process.log')
        if time.monotonic()>deadline:raise TimeoutError('Private disk transport did not mount within '+str(STORAGE_STARTUP_TIMEOUT)+' seconds')
        time.sleep(.05)

def main():
    if sys.platform!='linux' or os.geteuid()!=0:
        raise SystemExit('Run this host wrapper with sudo or the installed MIPSdvr service')
    data=data_root();target=data/'linuxfs';already_mounted=os.path.ismount(target)
    from runtime_permissions import prepare as prepare_runtime_permissions
    if prepare_runtime_permissions(data):print('OPENTE3_PUBLIC_TOOLCHAIN_PERMISSIONS_REPAIRED',flush=True)
    timing=data/'adapters/libopente3-live-start.so'
    if os.environ.get('OPENTE3_LIVE_START_DIAGNOSTIC')=='1' and '--ui-session' in sys.argv and timing.is_file() and '--probe-library' not in sys.argv:sys.argv+=['--probe-library',str(timing)]
    lock=(data/'linux-runtime.lock').open('a')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:raise SystemExit('An MIPSdvr translation session is already running; attach its viewer instead')
    if '--ui-session' in sys.argv:prepare_android_control(data)
    subprocess.run([sys.executable,str(ROOT/'tools/prepare_linux_translation_fs.py')],check=True)
    storage=None;storage_log=None;backend=None;disk_mount=target/'disk-views'
    try:
        if '--storage' in sys.argv:
            disk_mount.mkdir(exist_ok=True);store=data/'storage';store.mkdir(exist_ok=True)
            source=ROOT/'downloads/TCD746320-20.7.4d.RC15.vhd'
            storage_log=(data/'storage-process.log').open('wb')
            storage=subprocess.Popen([sys.executable,str(ROOT/'tools/linux_vhd_storage.py'),str(source),
                str(store/'premiere-overlay.sqlite3'),str(disk_mount),'--stats',str(data/'storage-stats.json'),
                '--max-gib',str(storage_cap_gib(store,(data/'native-tuners').is_file()))],
                stdout=storage_log,stderr=subprocess.STDOUT)
            wait_storage_mount(storage,disk_mount)
        before=set((target/'sessions').iterdir())
        if '--ui-session' in sys.argv:
            from appearance import environment as appearance_environment
            os.environ.update(appearance_environment())
            first_run=os.environ.get('OPENTE3_FIRST_RUN_NATIVE')=='1'
            from linux_backend import Backend
            backend=Backend(data)
            if first_run:
                backend.start('audio','linux_audio.py','--stats',data/'audio-stats.json')
                # On a Wi-Fi host, native/network_wifi.c presents eth0 as an
                # 802.11 adapter; its wpa_supplicant socket must be answered or
                # OsCommit80211Params segfaults and the firmware reboot-loops on
                # "Almost there" (Release52: fresh install, no Jellyfin yet).
                backend.start('wifi-bridge','wifi_bridge.py')
                bridge_args=[]
            else:
                from repair_linux_channel_duplicates import repair
                repair(data)
                from linux_jellyfin import environment
                connection=environment(allow_offline=True);os.environ.update(connection)
                os.environ['OPENTE3_JELLYFIN_LIVE_TV_VERIFIED']='0' if connection.get('OPENTE3_JELLYFIN_STARTUP_OFFLINE')=='1' else '1'
                backend.prepare()
                from dvr_lineup import apply as apply_dvr_lineup,OfflineUnavailable,previous_session
                try:apply_dvr_lineup(data,offline_lock=lock)
                except OfflineUnavailable:
                    # Leave pending original journals to original SQLite. The
                    # managed post-boot worker refills tuning rows in-session.
                    print('OPENTE3_DVR_LINEUP_OFFLINE_SKIPPED',flush=True)
                if native_tuners_active(data):
                    # Never let the prior viewer JSON select an old runtime.
                    # Keep root's existing namespace-entry privilege and drain
                    # the worker's bounded original Tcl operation on teardown.
                    backend.start('dvr-lineup','dvr_lineup.py',
                                  '--after-session',previous_session(data),
                                  '--not-before',str(time.time_ns()),graceful_timeout=35)
                bridge_args=['--jellyfin','--reload-provider','--desktop-control-port','11419','--desktop-native-play','--desktop-native-wishlist']
            backend.start('mind','mind_bridge.py','--port','11401','--upstream-port','11400',
                          *bridge_args,'--trace',str(data/'mind-trace.jsonl'))
        status=subprocess.call(user_command(sys.executable,ROOT/'tools/linux_translation.py',*sys.argv[1:]))
        created=set((target/'sessions').iterdir())-before
        for session in sorted(created):
            if (session/'result.json').is_file():
                report=json.loads((session/'result.json').read_text());report['session']=str(session)
                (data/'latest-linux-result.json').write_text(json.dumps(report,indent=2))
                for name in ('process.log','firmware.log','loaded-maps.json'):
                    path=session/name
                    if path.is_file():
                        with path.open('rb') as source:
                            source.seek(max(0,source.seek(0,2)-262144))
                            (data/('latest-'+name)).write_bytes(source.read())
                if (session/'run/original-frame.png').is_file():
                    shutil.copyfile(session/'run/original-frame.png',data/'latest-original-frame.png')
                heap=session/'run/opente3-nexus-heap'
                if heap.is_file():shutil.copyfile(heap,data/'latest-nexus-heap.bin')
                if '--ui-session' in sys.argv and (session/'db').is_dir() and not (target/'runtime/db').exists():
                    shutil.copytree(session/'db',target/'runtime/db',symlinks=True)
                    account=runtime_account()
                    for path in (target/'runtime').rglob('*'):os.chown(path,account.pw_uid,account.pw_gid,follow_symlinks=False)
        return status
    finally:
        if backend:backend.close()
        if storage:
            if os.path.ismount(disk_mount):subprocess.run(['umount',str(disk_mount)],check=True)
            try:storage.wait(timeout=3)
            except subprocess.TimeoutExpired:storage.terminate();storage.wait(timeout=3)
        if storage_log:storage_log.close()
        if not already_mounted:subprocess.run(['umount',str(target)],check=True)

if __name__=='__main__':raise SystemExit(main())
