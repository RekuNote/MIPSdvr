"""Installed service: original firmware setup, then the translation runtime."""
import os,signal,subprocess,threading,sys
from pathlib import Path
from debian_config import host_settings,read_settings,connection_environment,config_path

def main():
    host=host_settings();stopped=threading.Event()
    data=Path(os.environ.get('OPENTE3_TRANSLATION_DATA','/var/lib/opente3'))
    data.mkdir(parents=True,exist_ok=True);stop_file=data/'debian-service-stop.flag'
    # Native TiVo-disk DVR is the default (opt out: data/native-tuners-disabled).
    from native_tuners import enable_default
    if enable_default(data):print('OPENTE3_NATIVE_TUNERS_ENABLED default',flush=True)
    def stop(signum,frame):stopped.set();stop_file.touch()
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    from desktop_session import desktop_session
    if desktop_session():
        print('Linux desktop selected for this boot; saved autoboot is unchanged.',flush=True)
        stopped.wait();return
    try:
        from viewer_lifecycle import refresh_after_update
        print('OPENTIVO_VIEWER_REFRESH '+refresh_after_update(data),flush=True)
    except (OSError,ValueError,KeyError) as error:
        print('OPENTIVO_VIEWER_REFRESH_DEFERRED '+type(error).__name__,flush=True)
    environment={**os.environ,'OPENTE3_TRANSLATION_DATA':str(data),'OPENTE3_RUNTIME_USER':host['user']}
    command=[sys.executable,str(Path(__file__).with_name('run_linux_translation_host.py')),
        '--linux-adapter','--graphics','--storage','--ui-session','--seconds','86400','--stop-file',str(stop_file)]
    while not stopped.is_set():
        connection=connection_environment(read_settings());stop_file.unlink(missing_ok=True)
        if stopped.is_set():break
        add_server=(data/'add-server-request').exists()
        (data/'add-server-request').unlink(missing_ok=True)
        if connection.get('OPENTE3_JELLYFIN_URL') and connection.get('OPENTE3_JELLYFIN_TOKEN') and not add_server:
            (data/'first-run-active').unlink(missing_ok=True)
            # The setup entry screen adapter stays dormant until Settings >
            # MIPSdvr > Add Jellyfin Server arms it (native/first_run.c).
            entry=data/'adapters/libopentivo-first-run.so'
            extra=['--probe-library',str(entry)] if entry.is_file() else []
            subprocess.call([*command,*extra],env={**environment,**connection,'OPENTE3_FIRST_RUN_ARMABLE':'1'})
        else:
            from first_run import FirstRun
            controller=FirstRun(config_path(),data,user=host['user'],add_server=add_server);server=controller.serve()
            try:
                process=subprocess.Popen([*command,'--probe-library',str(data/'adapters/libopentivo-first-run.so')],
                    env={**environment,'OPENTE3_FIRST_RUN_NATIVE':'1'})
                while process.poll() is None:
                    if stopped.is_set() or controller.done.wait(.2):
                        stop_file.touch()
                        try:process.wait(timeout=35)
                        except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=5)
                        break
                if controller.done.is_set() and not stopped.is_set():continue
            finally:
                server.shutdown();server.server_close();controller.active.unlink(missing_ok=True)
        stopped.wait(10)

if __name__=='__main__':main()
