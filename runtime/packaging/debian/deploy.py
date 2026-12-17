"""Install an offline translation bundle inside the selected Debian target."""
import gzip
import hashlib
import json
import os
import pwd
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

APP=Path('/opt/opente3/project')
DATA=Path('/var/lib/opente3')


def expand_image(source, destination, record):
    """Verify the complete owner image while retaining empty ranges as holes."""
    destination=Path(destination);created=False;complete=False
    digest=hashlib.sha256();size=0
    try:
        with destination.open('xb') as output:
            created=True
            with gzip.open(source,'rb') as compressed:
                while block:=compressed.read(4*1024*1024):
                    size+=len(block)
                    if size>record['source_bytes']:raise RuntimeError('Image exceeds its verified size')
                    digest.update(block)
                    if block.count(0)==len(block):output.seek(len(block),1)
                    else:output.write(block)
            output.truncate(size)
        if digest.hexdigest()!=record['sha256'] or size!=record['source_bytes']:
            raise RuntimeError('Image checksum or size differs from the verified source')
        complete=True
    finally:
        if created and not complete:destination.unlink(missing_ok=True)


def write(path,body,mode=0o644):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(body);path.chmod(mode)


def copy_runtime_data(media):
    for name in ('adapters','toolchain','storage'):
        shutil.copytree(media/name,DATA/name,dirs_exist_ok=True)
    reader=DATA/'adapters/opente3-bluray-reader'
    if reader.is_file() and not reader.is_symlink():reader.chmod(0o755)


def update(media,account,config):
    """Refresh an existing install's software, keeping all of its state.

    Kept: the TiVo runtime image and database, the Premiere disk overlay
    (recordings), the source VHD, Jellyfin sign-in and settings.ini, Wi-Fi,
    hostname and SSH keys. Replaced: the application (already extracted by
    install-target.sh), hardware adapters, toolchain and service units.
    """
    for required in (DATA/'runtime.ext4',APP/'downloads/TCD746320-20.7.4d.RC15.vhd',Path('/etc/opente3/host.json')):
        if not required.exists():raise RuntimeError(f'No existing MIPSdvr install to update: {required} is missing')
    for name in ('adapters','toolchain'):
        # Write each file beside its target and rename it into place, so a
        # binary that is still mapped (ETXTBSY) is replaced, not overwritten.
        for source in sorted((media/name).rglob('*')):
            target=DATA/name/source.relative_to(media/name)
            if source.is_dir():target.mkdir(parents=True,exist_ok=True);continue
            target.parent.mkdir(parents=True,exist_ok=True)
            pending=target.with_name(target.name+'.opentivo-update')
            # Keep the installed file's mode: payload copies can lack the
            # execute bit (2026-11-26 an update left pod-socket and
            # tvbus-switcher at 0644 and the firmware never finished booting).
            mode=target.stat().st_mode&0o7777 if target.exists() else (0o755 if not source.suffix else 0o644)
            if name=='adapters' and source.relative_to(media/name).as_posix()=='opente3-bluray-reader':mode=0o755
            shutil.copy2(source,pending);pending.chmod(mode);os.replace(pending,target)
        for path in (DATA/name,*(DATA/name).rglob('*')):os.chown(path,account.pw_uid,account.pw_gid,follow_symlinks=False)
    # Only add storage files that don't exist yet; the overlay holds recordings.
    for source in (media/'storage').rglob('*'):
        target=DATA/'storage'/source.relative_to(media/'storage')
        if source.is_dir():target.mkdir(parents=True,exist_ok=True)
        elif not target.exists():shutil.copy2(source,target);os.chown(target,account.pw_uid,account.pw_gid)
    for path in (DATA/'toolchain').rglob('*'):
        if path.is_file() and not path.name.endswith(('.json','.py','.txt')):path.chmod(0o755)
    shutil.copyfile(media/'firmware-manifest.json',DATA/'firmware-manifest.json')
    root=APP/'research/extracted/root'
    if not root.is_symlink() and not root.exists():
        root.parent.mkdir(parents=True,exist_ok=True);root.symlink_to(DATA/'linuxfs/firmware',target_is_directory=True)
    if not config.exists():
        config.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(APP/'packaging/debian/settings.ini',config);config.chmod(0o600)
        for path in (config.parent,config):os.chown(path,account.pw_uid,account.pw_gid)


def main():
    media=Path(sys.argv[1]);manifest=json.loads((media/'data-manifest.json').read_text())
    updating='--update' in sys.argv[2:]
    users=[p for p in pwd.getpwall() if 1000 <= p.pw_uid < 65534 and p.pw_shell not in ('/usr/sbin/nologin','/bin/false')]
    if not users:raise RuntimeError('Create a normal Debian user in the installer before MIPSdvr deployment.')
    account=min(users,key=lambda p:p.pw_uid);home=Path(account.pw_dir)
    subprocess.run(['usermod','-a','-G','sudo,adm',account.pw_name],check=True)
    config=home/'.config/opente3/settings.ini'
    if updating:
        update(media,account,config)
        # The live installer has staged the new application but the installed
        # version is still old. Preserve its cache identity before publishing
        # the new version; an optional metadata snapshot cannot fail setup.
        try:
            sys.path.insert(0,str(APP/'tools'))
            from migrate_library_cache import migrate
            migrate(APP/'tools/app_identity.py')
        except Exception as error:
            print('OPENTIVO_CACHE_MIGRATION_DEFERRED',type(error).__name__,flush=True)
        install_services(media,account,home,config)
        print('MIPSdvr updated for Debian user',account.pw_name);return
    for name,destination in [('runtime.ext4',DATA/'runtime.ext4'),('premiere.vhd',APP/'downloads/TCD746320-20.7.4d.RC15.vhd')]:
        destination.parent.mkdir(parents=True,exist_ok=True)
        if destination.exists():raise RuntimeError(f'Refusing to overwrite existing runtime data: {destination}')
        record=manifest[name]
        expand_image(media/record['file'],destination,record)
    (APP/'downloads/TCD746320-20.7.4d.RC15.vhd').chmod(0o444)
    copy_runtime_data(media)
    shutil.copyfile(media/'firmware-manifest.json',DATA/'firmware-manifest.json')
    extracted=APP/'research/extracted';extracted.mkdir(parents=True,exist_ok=True)
    (extracted/'root').symlink_to(DATA/'linuxfs/firmware',target_is_directory=True)
    # Relocate only this verified image's COW identity; the VHD hash above
    # proves that the overlay is being paired with the identical source.
    overlay=DATA/'storage/premiere-overlay.sqlite3'
    sys.path.insert(0,str(APP/'tools'))
    from inspect_vhd import VHD
    vhd_path=APP/'downloads/TCD746320-20.7.4d.RC15.vhd';vhd=VHD(vhd_path)
    with sqlite3.connect(overlay) as database:
        identity={'source':str(vhd_path.resolve()),'size':vhd.size,'file_size':vhd_path.stat().st_size}
        database.execute("UPDATE metadata SET value=? WHERE name='source'",(json.dumps(identity),))
    vhd.f.close()
    # The transplanted firmware filesystem retains Linux links and modes.
    # Chown only host-side writable files; the root-owned application stays
    # protected and the source VHD stays read-only.
    for folder,dirs,files in os.walk(DATA):
        os.chown(folder,account.pw_uid,account.pw_gid)
        for name in files:os.chown(Path(folder)/name,account.pw_uid,account.pw_gid)
    for path in (DATA/'toolchain').rglob('*'):
        if path.is_file() and not path.name.endswith(('.json','.py','.txt')):path.chmod(0o755)
    (DATA/'linuxfs').mkdir(exist_ok=True)
    config.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(APP/'packaging/debian/settings.ini',config);config.chmod(0o600)
    for path in (home/'.config',config.parent,config):os.chown(path,account.pw_uid,account.pw_gid)
    config.parent.chmod(0o700)
    write('/etc/opente3/host.json',json.dumps({'user':account.pw_name,'config':str(config)},indent=2))
    install_services(media,account,home,config)
    print('MIPSdvr deployed for Debian user',account.pw_name)


def service_definitions(account):
    """Only project-owned systemd units; shared by install and USB update."""
    from desktop_api import unit as desktop_unit
    from local_channels import helper_unit
    from torrents import helper_unit as torrents_unit
    from android_runtime import service_unit as android_unit,presenter_service_unit as android_presenter_unit
    return {
      'opentivo-boot-splash.service':'''[Unit]
Description=Update MIPSdvr Plymouth sizing for connected displays
After=opente3-runtime.service
ConditionPathExists=/usr/share/plymouth/themes/opentivo-black/opentivo-black.plymouth
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 /opt/opente3/project/tools/boot_splash.py
TimeoutStartSec=260
UMask=0022
''',
      'opentivo-desktop.service':desktop_unit(),
      'opentivo-local-channels-setup.service':helper_unit(),
      'opentivo-torrents-setup.service':torrents_unit(),
      'opentivo-android.service':android_unit(),
      'opentivo-android-presenter.service':android_presenter_unit(),
      'opentivo-youtube-prepare.service':'''[Unit]
Description=Prepare MIPSdvr full-screen YouTube application
After=local-fs.target
Before=opente3-runtime.service
ConditionPathExists=/opt/opente3/project/resources/YouTube.TV-3.0.1-x64.deb
[Service]
Type=oneshot
WorkingDirectory=/opt/opente3/project
ExecStart=/usr/bin/python3 /opt/opente3/project/tools/youtube_package.py
TimeoutStartSec=180
UMask=0022
[Install]
WantedBy=multi-user.target
''',
      'opentivo-netflix-prepare.service':'''[Unit]
Description=Prepare MIPSdvr Netflix browser runtime
After=network-online.target
Wants=network-online.target
ConditionPathExists=/opt/opente3/project/resources/netflix-linux-main.zip
ConditionPathExists=/var/lib/opente3/netflix/enable-web-frontend
[Service]
Type=oneshot
WorkingDirectory=/opt/opente3/project
ExecStart=/usr/bin/python3 /opt/opente3/project/tools/netflix_package.py
TimeoutStartSec=300
Nice=15
IOSchedulingClass=idle
UMask=0022
[Install]
WantedBy=multi-user.target
''',
      'opentivo-hardware.service':'''[Unit]
Description=MIPSdvr native USB receivers and storage
After=local-fs.target
Before=opente3-runtime.service
[Service]
Type=simple
WorkingDirectory=/opt/opente3/project
Environment=OPENTE3_TRANSLATION_DATA=/var/lib/opente3
ExecStart=/usr/bin/python3 -u /opt/opente3/project/tools/host_hardware.py
Restart=on-failure
RestartSec=5
Nice=10
UMask=0077
[Install]
WantedBy=multi-user.target
''',
      'opentivo-usb-update.service':'''[Unit]
Description=MIPSdvr verified USB software updates
After=local-fs.target
Before=opente3-runtime.service
[Service]
Type=notify
WorkingDirectory=/opt/opente3/project
ExecStart=/usr/bin/python3 -u /opt/opente3/project/tools/usb_updates.py
Restart=on-failure
RestartSec=5
Nice=15
IOSchedulingClass=idle
UMask=0077
TimeoutStartSec=90
TimeoutStopSec=180
[Install]
WantedBy=multi-user.target
''',
      'opente3-library-cache.service':f'''[Unit]
Description=MIPSdvr background Jellyfin library index
After=network-online.target
Wants=network-online.target
[Service]
User={account.pw_name}
WorkingDirectory=/opt/opente3/project
Environment=OPENTE3_TRANSLATION_DATA=/var/lib/opente3
Environment=PYTHONUNBUFFERED=1
ExecStart=/usr/bin/python3 /opt/opente3/project/tools/jellyfin_library_refresh.py
Restart=on-failure
RestartSec=15
UMask=0077
Nice=10
IOSchedulingClass=idle
[Install]
WantedBy=multi-user.target
''',
      'opente3-runtime.service':'''[Unit]
Description=MIPSdvr original TiVo process translation runtime
Requires=opentivo-usb-update.service
After=network-online.target opente3-boot-config.service opentivo-usb-update.service opentivo-hardware.service opentivo-youtube-prepare.service
Wants=network-online.target
Wants=opentivo-usb-update.service opentivo-hardware.service opentivo-youtube-prepare.service
Wants=opentivo-desktop.service opentivo-local-channels-setup.service opentivo-torrents-setup.service opentivo-netflix-prepare.service
Wants=opentivo-boot-splash.service
StartLimitIntervalSec=0
[Service]
Type=simple
WorkingDirectory=/opt/opente3/project
Environment=OPENTE3_TRANSLATION_DATA=/var/lib/opente3
Environment=PYTHONUNBUFFERED=1
ExecStartPre=/usr/bin/python3 /opt/opente3/project/tools/runtime_dependencies.py prepare-adapters
ExecStartPre=/usr/bin/python3 /opt/opente3/project/tools/runtime_dependencies.py check
ExecStart=/usr/bin/python3 /opt/opente3/project/tools/debian_runtime.py
CPUWeight=400
Restart=always
RestartSec=10
KillMode=mixed
TimeoutStopSec=40
UMask=0077
[Install]
WantedBy=multi-user.target
''',
      'opente3-provision.service':'''[Unit]
Description=Finish MIPSdvr dependencies after network connection
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0
[Service]
Type=oneshot
ExecCondition=/usr/bin/python3 /opt/opente3/project/tools/runtime_dependencies.py needed
ExecStart=/bin/bash /opt/opente3/project/packaging/debian/install-dependencies.sh
Restart=on-failure
RestartSec=30
TimeoutStartSec=0
[Install]
WantedBy=multi-user.target
''',
      'opente3-boot-config.service':'''[Unit]
Description=Apply MIPSdvr automatic login settings
After=local-fs.target
Before=display-manager.service opente3-runtime.service
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 /opt/opente3/project/tools/debian_boot_config.py
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
''',
      'opente3-ssh-lan.service':'''[Unit]
Description=Restrict SSH to local networks
Before=ssh.service
After=network-pre.target
[Service]
Type=oneshot
ExecStart=/usr/sbin/nft -f /etc/opente3/ssh-lan.nft
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
'''}


# Releases up to 53 authorized one project SSH key on every installation.
SHARED_KEY_SHA256='6d78e7886a21e9d9b247a37add1b8ca15ad83dfaa4e1bc9c1077b5691a10b0ac'
KEEP_SHARED_KEY=Path('/etc/opentivo/keep-support-key')


def remove_shared_key(home):
    """Remove exactly that key; every other authorized key is the owner's."""
    authorized=Path(home)/'.ssh/authorized_keys'
    if KEEP_SHARED_KEY.exists() or authorized.is_symlink() or not authorized.is_file():return False
    lines=authorized.read_text().splitlines(keepends=True)
    kept=[line for line in lines if not any(hashlib.sha256(word.encode()).hexdigest()==SHARED_KEY_SHA256 for word in line.split())]
    if kept==lines:return False
    owner=authorized.stat();pending=authorized.with_name('authorized_keys.new')
    pending.write_text(''.join(kept));pending.chmod(0o600)
    if hasattr(os,'chown'):os.chown(pending,owner.st_uid,owner.st_gid)
    pending.replace(authorized);return True


def install_services(media,account,home,config):
    """Launchers, units and kiosk session. Safe to repeat on an update."""
    sys.path.insert(0,str(APP/'tools'))
    from flirc_support import install_rule
    install_rule()
    version=Path('/etc/opentivo/version.json');version.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(media/'version.json',version);version.chmod(0o644)
    desktop=home/'Desktop';desktop.mkdir(exist_ok=True)
    launcher='#!/bin/sh\nexport SDL_AUDIODRIVER=pulseaudio\nexec /usr/bin/python3 /opt/opente3/project/tools/view_debian_translation.py "$@"\n'
    write('/usr/local/bin/opente3',launcher,0o755)
    for filename,name,args in [('OpenTE3.desktop','OpenTiVo',''),('OpenTE3 Connection Settings.desktop','OpenTiVo Connection Settings',' --settings')]:
        text=f'[Desktop Entry]\nType=Application\nName={name}\nExec=opente3{args}\nIcon=video-display\nTerminal=false\nCategories=AudioVideo;\n'
        write(Path('/usr/share/applications')/filename,text)
    write('/etc/xdg/autostart/opente3.desktop','[Desktop Entry]\nType=Application\nName=OpenTiVo startup\nExec=opente3 --autostart\nOnlyShowIn=LXDE;\nTerminal=false\n')
    write('/etc/ssh/sshd_config.d/50-opente3.conf','PermitRootLogin no\nPubkeyAuthentication yes\nPasswordAuthentication yes\n')
    remove_shared_key(home)
    services=service_definitions(account)
    for name,text in services.items():write(Path('/etc/systemd/system')/name,text)
    write('/etc/opente3/ssh-lan.nft','''table inet opente3_ssh {
 chain local_ssh {
  type filter hook input priority -5; policy accept;
  iifname "lo" tcp dport 22 accept
  ip saddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16 } tcp dport 22 accept
  ip6 saddr { fc00::/7, fe80::/10 } tcp dport 22 accept
  tcp dport 22 drop
 }
}
''')
    write('/etc/systemd/system/ssh.service.d/opente3-lan.conf','[Unit]\nRequires=opente3-ssh-lan.service\nAfter=opente3-ssh-lan.service\n')
    write(home/'.local/share/opentivo/README.txt',f'''OpenTiVo client

Open OpenTiVo Connection Settings to connect your Jellyfin server using
your account, or supply an access token and user ID. Use the server's LAN
address when it is on another computer. Your password is not stored.

Connection settings are stored privately in {config}.
Settings > OpenTiVo > Reboot to Linux Desktop opens this desktop for one
boot. Normal OpenTiVo autoboot resumes on the following reboot.
F11 toggles fullscreen; Alt+F4 closes
the viewer while the translation service keeps running.

SSH is off on new installations. To use it, set ssh = true under [remote]
in the settings file above and restart. Then connect to
{account.pw_name}@<this device's LAN address> (port 22) with this Linux user's
password. Find the address with hostname -I. Local IPv4, link-local and IPv6 ULA connections are allowed.
No router port forwarding has been configured.

MIPSdvr preserves the original MIPS firmware and uses QEMU user-mode JIT
instruction translation with Linux hardware adapters. No full-system VM
is included. This remains a development build; existing UI/player issues
remain work in progress.

Service log: journalctl -u opente3-runtime -f
Install log: journalctl -u opente3-provision
Project: /opt/opente3/project
Runtime: /var/lib/opente3
''')
    os.chown(desktop,account.pw_uid,account.pw_gid)
    from install_kiosk import install as install_kiosk
    install_kiosk()
    subprocess.run(['systemctl','enable','opente3-settings.path'],check=True)
    subprocess.run(['systemctl','enable','opentivo-usb-update.service','opentivo-hardware.service',
                    'opentivo-youtube-prepare.service','opentivo-netflix-prepare.service','opentivo-desktop.service',
                    'opentivo-local-channels-setup.service','opentivo-torrents-setup.service'],check=True)


if __name__=='__main__':main()
