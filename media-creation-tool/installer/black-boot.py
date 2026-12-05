from pathlib import Path
import shutil, subprocess

def write(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists() and p.read_text() == text:
        return
    if p.exists() and not p.with_name(p.name + '.before-opentivo').exists():
        p.with_name(p.name + '.before-opentivo').write_bytes(p.read_bytes())
    p.write_text(text)

# `splash` makes Plymouth own the screen from the initramfs until the
# display manager starts. Without it the console (initramfs, fsck and
# service messages) showed through as a screen of logs.
write('/etc/default/grub.d/99-opentivo-black.cfg', '''GRUB_BACKGROUND=""
GRUB_THEME=""
GRUB_DISTRIBUTOR=MIPSdvr
GRUB_TERMINAL_OUTPUT=console
GRUB_TIMEOUT_STYLE=hidden
GRUB_TIMEOUT=0
GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT quiet splash loglevel=0 systemd.show_status=false rd.systemd.show_status=false vt.global_cursor_default=0 logo.nologo"
''')
write('/etc/issue', 'MIPSdvr\n')
write('/etc/issue.net', 'MIPSdvr\n')
write('/etc/motd', 'MIPSdvr\n')
theme = Path('/usr/share/plymouth/themes/opentivo-black')
write(theme / 'opentivo-black.plymouth', '''[Plymouth Theme]
Name=MIPSdvr
Description=MIPSdvr start-up splash
ModuleName=script
[script]
ImageDir=/usr/share/plymouth/themes/opentivo-black
ScriptFile=/usr/share/plymouth/themes/opentivo-black/opentivo-black.script
''')
# Shutdown uses the console, while plymouth-start and the initramfs retain
# the boot-only welcome image. Masks override vendor shutdown dependencies.
for unit in ('plymouth-poweroff.service', 'plymouth-reboot.service',
             'plymouth-halt.service', 'plymouth-kexec.service'):
    target = Path('/etc/systemd/system') / unit
    if target.is_symlink() and target.readlink() == Path('/dev/null'):
        continue
    if target.exists() or target.is_symlink():
        backup = target.with_name(target.name + '.before-opentivo')
        if not backup.exists():
            if target.is_symlink():backup.symlink_to(target.readlink())
            else:shutil.copy2(target, backup)
        target.unlink()
    target.symlink_to('/dev/null')
write('/usr/local/libexec/opentivo-shutdown-console', '''#!/bin/sh
# Called after the display manager stops; do not retain Plymouth's last frame.
/usr/bin/plymouth quit 2>/dev/null || true
/usr/bin/chvt 1 2>/dev/null || true
/usr/bin/dmesg -n 7 2>/dev/null || true
/bin/kill -RTMIN+20 1 2>/dev/null || true
printf '\\033[?25hMIPSdvr is shutting down...\\n' > /dev/tty1
''')
Path('/usr/local/libexec/opentivo-shutdown-console').chmod(0o755)
write('/etc/systemd/system/opentivo-shutdown-console.service', '''[Unit]
Description=Show console logs when MIPSdvr shuts down
DefaultDependencies=no
Before=display-manager.service shutdown.target
Conflicts=shutdown.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/true
ExecStop=/usr/local/libexec/opentivo-shutdown-console
TimeoutStopSec=5
[Install]
WantedBy=multi-user.target
''')
subprocess.run(['systemctl', 'daemon-reload'], check=True)
subprocess.run(['systemctl', 'enable', 'opentivo-shutdown-console.service'], check=True)
# On a live installed system arm ExecStop now. In an installer chroot the
# manager is absent; enabling the unit is enough for the next boot.
if Path('/run/systemd/system').is_dir():
    subprocess.run(['systemctl', 'start', 'opentivo-shutdown-console.service'], check=False)

# Give each Plymouth display its own canvas and fitted image. The default
# script canvas uses the largest monitor and crops that image on smaller HDMI
# displays. Disjoint canvases also prevent sprites for one monitor bleeding
# onto another. Plain black when the image is absent.
splash = Path(__file__).with_name('boot-splash.png')
if splash.is_file():
    theme.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(splash, theme / 'boot-splash.png')
write(theme / 'opentivo-black.script', '''Window.SetBackgroundTopColor(0, 0, 0);
Window.SetBackgroundBottomColor(0, 0, 0);
image = Image("boot-splash.png");
fun refresh_splash () {
  if (!global.image) return;
  offset = 0;
  for (i = 0; Window.GetWidth(i); i++) {
    width = Window.GetWidth(i); height = Window.GetHeight(i);
    Window.SetX(i, offset); Window.SetY(i, 0);
    if (global.screens[i].width != width || global.screens[i].height != height) {
      scale = Math.Min(width / global.image.GetWidth(), height / global.image.GetHeight());
      scaled = global.image.Scale(Math.Int(global.image.GetWidth() * scale), Math.Int(global.image.GetHeight() * scale));
      if (!global.screens[i].sprite) global.screens[i].sprite = Sprite();
      global.screens[i].sprite.SetImage(scaled);
      global.screens[i].width = width; global.screens[i].height = height;
      global.screens[i].image_width = scaled.GetWidth();
      global.screens[i].image_height = scaled.GetHeight();
    }
    global.screens[i].sprite.SetPosition(offset + Math.Int((width - global.screens[i].image_width) / 2),
                                        Math.Int((height - global.screens[i].image_height) / 2), 0);
    offset += width + 64;
  }
  while (global.screens[i].sprite) {
    global.screens[i].sprite.SetOpacity(0);
    global.screens[i] = NULL;
    i++;
  }
}
refresh_splash();
Plymouth.SetRefreshFunction(refresh_splash);
''')
subprocess.run(['plymouth-set-default-theme', 'opentivo-black'], check=True)
subprocess.run(['update-initramfs', '-u'], check=True)
subprocess.run(['update-grub'], check=True)
print('MIPSdvr boot splash configured; effective on the next boot.')
