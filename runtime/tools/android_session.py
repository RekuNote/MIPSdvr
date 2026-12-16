"""Owned offscreen Wayland/Android session; never acquires a DRM/KMS seat."""
import fcntl,json,os,signal,subprocess,tempfile,time
from pathlib import Path
import android_runtime as runtime
from android_apps import Registry,data_root
from youtube_app import process_start

def main():
    folder=Path(data_root())/'android';folder.mkdir(parents=True,mode=0o700,exist_ok=True)
    lock=(folder/'session.lock').open('a+b');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    if not Registry().enabled:raise RuntimeError('Android apps are disabled')
    if runtime.container_state()!='STOPPED':raise RuntimeError('An existing Android container was kept')
    if runtime.capabilities().get('session_running'):raise RuntimeError('Another Waydroid session is already running')
    user,run=runtime.identity()
    socket=run/runtime.SOCKET
    runtime.check_compositor_socket(socket,user.pw_uid)
    marker=folder/'session.json';marker.unlink(missing_ok=True)
    stopping=False;compositor=None;android=None;container=None
    def stop(*_):
        nonlocal stopping
        stopping=True
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    try:
        with tempfile.TemporaryDirectory(prefix='opentivo-android-',dir=run) as stage:
            stage=Path(stage);os.chown(stage,user.pw_uid,user.pw_gid)
            config=stage/'weston.ini'
            config.write_text(runtime.compositor_config())
            os.chown(config,user.pw_uid,user.pw_gid)
            config.chmod(0o600)
            with (folder/'compositor.log').open('wb') as log:
                compositor=subprocess.Popen(runtime.compositor_command(config),stdout=log,stderr=log,start_new_session=True)
            deadline=time.monotonic()+15;node=None
            while time.monotonic()<deadline and not stopping:
                if compositor.poll() is not None:raise RuntimeError('Android compositor failed')
                try:node=runtime.pipewire_node(compositor.pid);break
                except RuntimeError:time.sleep(.2)
            if node is None:raise RuntimeError('Android display output did not become ready')
            with (folder/'session.log').open('wb') as log:
                android=subprocess.Popen(runtime.user_command(['waydroid','session','start']),
                    stdout=log,stderr=log,start_new_session=True)
            deadline=time.monotonic()+90
            while time.monotonic()<deadline and not stopping:
                if android.poll() is not None:raise RuntimeError('Android session failed')
                if container is None:container=runtime.container_identity()
                state=runtime.capabilities(timeout=3)
                if state.get('session_running') and state.get('runtime_abis'):
                    try:
                        if runtime.boot_complete(timeout=3):break
                    except (OSError,RuntimeError,subprocess.TimeoutExpired):pass
                time.sleep(1)
            else:raise RuntimeError('Android startup timed out')
            # Keep Android's own launcher/status bar out of app presentation.
            runtime.run(['waydroid','prop','set','persist.waydroid.multi_windows','false'])
            runtime.run(['waydroid','prop','set','persist.waydroid.width','1280'])
            runtime.run(['waydroid','prop','set','persist.waydroid.height','720'])
            temporary=folder/'session.new'
            temporary.write_text(json.dumps({'pid':os.getpid(),'start':process_start(os.getpid()),
                'node':node,'size':list(runtime.SIZE),'runtime_abis':state['runtime_abis'],
                'native_bridge':state.get('native_bridge',False),'sdk':state.get('sdk',''),
                'container':container}));temporary.chmod(0o600)
            # Publish readiness only after the initial dormant state is set;
            # otherwise the first app could unfreeze between marker creation
            # and this freeze, then be frozen in the middle of launching.
            if android.poll() is not None:raise RuntimeError('Android session stopped')
            runtime.enter_dormancy(container)
            temporary.replace(marker)
            while not stopping and Registry().enabled:
                if compositor.poll() is not None or android.poll() is not None:raise RuntimeError('Android session stopped')
                time.sleep(.25)
    finally:
        marker.unlink(missing_ok=True)
        if container:
            try:runtime.set_container_frozen(False,container,timeout=3)
            except (OSError,RuntimeError,subprocess.TimeoutExpired):pass
        # Do not call the global session-stop CLI: a competing session could
        # have won Waydroid's D-Bus name while our child was starting. Sending
        # a signal only to our still-live session-manager group lets its own
        # normal signal handler stop the container it actually acquired.
        for process in (android,compositor):
            if process and process.poll() is None:
                try:os.killpg(process.pid,signal.SIGTERM)
                except ProcessLookupError:pass
                try:process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:os.killpg(process.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    process.wait(timeout=5)
        if container:
            try:runtime.stop_container(container)
            except (OSError,RuntimeError,subprocess.TimeoutExpired):pass
        lock.close()

if __name__=='__main__':main()
