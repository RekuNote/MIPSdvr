from pathlib import Path
import configparser,json,os,pwd,subprocess,shutil,sys
# --update: an existing install keeps its startup choices (the Settings
# "Disable Autoboot" item) and its already-sized runtime image.
updating='--update' in sys.argv[1:]
# This release includes the validated native DVR path on new and USB-updated
# installations, rather than requiring a separate developer flag command.
Path('/var/lib/opente3/native-tuners').touch()
host=json.loads(Path('/etc/opente3/host.json').read_text());p=Path(host['config'])
if not updating:
    c=configparser.ConfigParser(interpolation=None);c.read(p);c['startup']['autoboot']='true';c['startup']['fullscreen']='true'
    with p.open('w') as f:c.write(f)
    p.chmod(0o600)
if not updating or 'runtime_image_gib' not in host:
    # Grow the private runtime image on first start, leaving at least 64 GiB of
    # headroom on large disks. Small devices retain the normal 12 GiB minimum.
    free=shutil.disk_usage('/var/lib/opente3').free
    host['runtime_image_gib']=min(256,max(12,int(free//1024**3)-64))
    Path('/etc/opente3/host.json').write_text(json.dumps(host,indent=2))
unit='''[Unit]
Description=Jellyfin DVR transport for the original TiVo recording UI
After=opente3-runtime.service
[Service]
WorkingDirectory=/opt/opente3/project
Environment=OPENTE3_TRANSLATION_DATA=/var/lib/opente3
ExecStart=/usr/bin/python3 -u /opt/opente3/project/tools/recording_bus.py
Restart=on-failure
RestartSec=5
[Install]
WantedBy=multi-user.target
'''
Path('/etc/systemd/system/opente3-recording.service').write_text(unit)
# Keep the network setup page available for manual use without an installer USB.
media=Path('/var/cache/opente3-installer');page=Path('/opt/opentivo/network-setup')
page.mkdir(parents=True,exist_ok=True)
for name in ('installer.py','network_probe.py','install_system.py','HelveticaNeue.ttf','tivo-white.png'):
    shutil.copyfile(media/name,page/name);(page/name).chmod(0o644)
# Retire the automatic takeover on upgrades as well as new installations.
if Path('/etc/systemd/system/opentivo-network-watchdog.service').exists():
    # An old unit can remain on disk while systemd has already forgotten it,
    # especially when this runs from the installer environment. Cleanup is
    # best effort and must never turn a completed install into a failure.
    subprocess.run(['systemctl','disable','--now','opentivo-network-watchdog.service'],check=False)
    Path('/etc/systemd/system/opentivo-network-watchdog.service').unlink(missing_ok=True)
    subprocess.run(['systemctl','daemon-reload'],check=False)
# Let the tivo account (netdev) join networks from the manual setup page.
rules=Path('/etc/polkit-1/rules.d');rules.mkdir(parents=True,exist_ok=True)
(rules/'50-opentivo-network.rules').write_text('''polkit.addRule(function(action, subject) {
    if (action.id.indexOf("org.freedesktop.NetworkManager.") == 0 && subject.isInGroup("netdev")) {
        return polkit.Result.YES;
    }
});
''')
subprocess.run(['systemctl','enable','opente3-recording.service','opente3-settings.path'],check=True)
subprocess.run(['/usr/bin/python3','/opt/opente3/project/tools/debian_boot_config.py'],check=True)
subprocess.run(['/usr/bin/python3','/var/cache/opente3-installer/black-boot.py'],check=True)
