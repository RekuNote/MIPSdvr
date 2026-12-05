"""Apply automatic login and select the appliance session from literal settings."""
import subprocess
from pathlib import Path
from debian_config import host_settings,read_settings

def choose_session(config,desktop_once=False):
    return 'opente3' if not desktop_once and config.getboolean('startup','autoboot',fallback=False) else 'LXDE'

def main():
    from desktop_session import consume_request
    host=host_settings();settings=read_settings();session=choose_session(settings,consume_request());kiosk=session=='opente3'
    directory=Path('/etc/lightdm/lightdm.conf.d');directory.mkdir(parents=True,exist_ok=True)
    conf=directory/'60-opente3-autologin.conf'
    text=('[Seat:*]\nautologin-user='+host['user']+'\nautologin-user-timeout=0\nuser-session='+session+'\nautologin-session='+session+'\nallow-guest=false\n')
    if kiosk:text+='xserver-command=X -s 0 -dpms -nocursor\n'
    if not conf.exists() or conf.read_text()!=text:conf.write_text(text)
    grub=Path('/etc/default/grub.d/60-opente3-kiosk.cfg');grub.parent.mkdir(exist_ok=True)
    quiet='GRUB_TIMEOUT_STYLE=hidden\nGRUB_TIMEOUT=0\nGRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT quiet loglevel=0 systemd.show_status=false rd.systemd.show_status=false vt.global_cursor_default=0"\n'
    changed=False
    if settings.getboolean('startup','autoboot',fallback=False):
        from install_kiosk import stage_boot_art
        stage_boot_art()
        if not grub.exists() or grub.read_text()!=quiet:grub.write_text(quiet);changed=True
    elif grub.exists():grub.unlink();changed=True
    if changed and Path('/usr/sbin/update-grub').exists():subprocess.run(['/usr/sbin/update-grub'],check=True,stdout=subprocess.DEVNULL)
    ssh=settings.getboolean('remote','ssh',fallback=True)
    subprocess.run(['systemctl','enable' if ssh else 'disable','ssh.service'],check=False,stdout=subprocess.DEVNULL)
    if not ssh:subprocess.run(['systemctl','stop','ssh.service'],check=False)
    print('Automatic login configured for',host['user']+'; next session:',session)

if __name__=='__main__':main()
