"""Apply automatic login and select the appliance session from literal settings."""
import shutil,subprocess
from pathlib import Path
from debian_config import host_settings,read_settings

def choose_session(config,desktop_once=False):
    return 'opente3' if not desktop_once and config.getboolean('startup','autoboot',fallback=False) else 'LXDE'

def wifi_power(folder=Path('/etc/NetworkManager/conf.d'),network=Path('/sys/class/net'),run=subprocess.run):
    """Keep Wi-Fi awake: with power saving a TV box misses the broadcasts that
    other devices use to find it, and streams can stutter."""
    target=folder/'60-mipsdvr-wifi.conf';text='[connection]\nwifi.powersave=2\n'
    if not folder.is_dir() or target.exists() and target.read_text()==text:return False
    target.write_text(text);target.chmod(0o644)
    run(['nmcli','general','reload','conf'],check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    if shutil.which('iw'):
        for device in network.glob('*/wireless'):run(['iw','dev',device.parent.name,'set','power_save','off'],check=False)
    return True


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
    try:wifi_power()
    except OSError:pass
    ssh=settings.getboolean('remote','ssh',fallback=True)
    subprocess.run(['systemctl','enable' if ssh else 'disable','ssh.service'],check=False,stdout=subprocess.DEVNULL)
    if not ssh:subprocess.run(['systemctl','stop','ssh.service'],check=False)
    print('Automatic login configured for',host['user']+'; next session:',session)

if __name__=='__main__':main()
