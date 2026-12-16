"""Install the MIPSdvr appliance session without changing the active desktop."""
import os,pwd,shutil,subprocess
from pathlib import Path
from debian_config import host_settings

def put(path,text,mode=0o644):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text);path.chmod(mode)

def stage_boot_art():
    data=Path('/var/lib/opente3');source=data/'linuxfs/firmware/platform/splashscreens/enUS/AlmostThere.png'
    if not source.is_file():
        # Installed asset preparation may run inside a live USB chroot.
        # Do not inherit the live RAM seed, temporary config or setup role.
        env={key:value for key,value in os.environ.items()
             if not key.startswith(('OPENTE3_','OPENTIVO_'))}
        env.update(OPENTE3_TRANSLATION_DATA=str(data),OPENTE3_RUNTIME_USER=host_settings()['user'])
        subprocess.run(['/usr/bin/python3','/opt/opente3/project/tools/prepare_linux_translation_fs.py'],env=env,check=True,stdout=subprocess.DEVNULL)
    target=data/'boot/AlmostThere.png';target.parent.mkdir(exist_ok=True);target.parent.chmod(0o755)
    from boot_art import load as load_boot_art
    load_boot_art(source).save(target,format='PNG',compress_level=1);target.chmod(0o644)
    from desktop_branding import install as install_desktop
    account=pwd.getpwnam(host_settings()['user'])
    install_desktop(Path(account.pw_dir),account.pw_uid,account.pw_gid,data/'linuxfs/firmware')

def install():
    host=host_settings();account=pwd.getpwnam(host['user']);home=Path(account.pw_dir)
    put('/usr/share/xsessions/opente3.desktop','[Desktop Entry]\nName=OpenTiVo\nComment=Original TiVo interface\nExec=/usr/local/bin/opente3-kiosk-session\nTryExec=/usr/local/bin/opente3-kiosk-session\nType=Application\nDesktopNames=MIPSdvr\n')
    put('/etc/opente3/openbox-kiosk.xml','''<?xml version="1.0" encoding="UTF-8"?>
<openbox_config xmlns="http://openbox.org/3.4/rc">
 <focus><focusNew>yes</focusNew><followMouse>no</followMouse></focus>
 <desktops><number>1</number><firstdesk>1</firstdesk></desktops>
 <keyboard/><mouse/>
 <applications><application class="*"><decor>no</decor><focus>yes</focus><layer>normal</layer></application></applications>
</openbox_config>
''')
    put('/usr/local/bin/opente3-kiosk-session','''#!/bin/sh
export OPENTE3_TRANSLATION_DATA=/var/lib/opente3
export XDG_CURRENT_DESKTOP=MIPSdvr
exec >>/var/lib/opente3/kiosk-session.log 2>&1
xsetroot -solid black
xset s off
xset s noblank
xset -dpms
while :; do
    /usr/local/bin/opente3 --kiosk
    sleep 1
done
''',0o755)
    put('/usr/local/bin/opente3-display-policy','#!/bin/sh\nxset s off\nxset s noblank\nxset -dpms\nexec /usr/bin/python3 /opt/opente3/project/tools/display_policy.py --watch\n',0o755)
    put('/etc/systemd/logind.conf.d/60-opente3-hdmi.conf','[Login]\nHandleLidSwitchDocked=ignore\n')
    if Path('/run/systemd/system').is_dir():
        subprocess.run(['systemctl','reload','systemd-logind.service'],check=False,timeout=10)
    autostart=home/'.config/autostart';autostart.mkdir(parents=True,exist_ok=True)
    for name in ('light-locker.desktop','xscreensaver.desktop','xfce4-screensaver.desktop'):
        path=autostart/name;put(path,'[Desktop Entry]\nType=Application\nName=Screen locking disabled for OpenTiVo\nHidden=true\nX-GNOME-Autostart-enabled=false\n');os.chown(path,account.pw_uid,account.pw_gid)
    path=autostart/'opente3-display-policy.desktop';put(path,'[Desktop Entry]\nType=Application\nName=OpenTiVo display policy\nExec=/usr/local/bin/opente3-display-policy\nTerminal=false\n');os.chown(path,account.pw_uid,account.pw_gid)
    path=autostart/'opente3-audio-policy.desktop';put(path,'[Desktop Entry]\nType=Application\nName=OpenTiVo HDMI audio policy\nExec=/usr/bin/python3 /opt/opente3/project/tools/audio_output_policy.py --start\nTerminal=false\n');os.chown(path,account.pw_uid,account.pw_gid)
    os.chown(autostart,account.pw_uid,account.pw_gid)
    put('/etc/systemd/system/opente3-apply-settings.service','[Unit]\nDescription=Apply MIPSdvr appliance login settings\n[Service]\nType=oneshot\nExecStart=/usr/bin/python3 /opt/opente3/project/tools/debian_boot_config.py\n')
    put('/etc/systemd/system/opente3-settings.path','[Unit]\nDescription=Watch MIPSdvr startup settings\n[Path]\nPathChanged='+host['config']+'\nUnit=opente3-apply-settings.service\n[Install]\nWantedBy=multi-user.target\n')
    if Path('/var/lib/opente3/linuxfs/firmware/platform/splashscreens/enUS/AlmostThere.png').is_file():stage_boot_art()
    else:
        from desktop_branding import install as install_desktop
        install_desktop(home,account.pw_uid,account.pw_gid,Path('/var/lib/opente3/linuxfs/firmware'))
    print('Installed dedicated MIPSdvr session, original boot art and screen-lock policy.')

if __name__=='__main__':install()
