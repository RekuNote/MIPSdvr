#!/bin/sh
# Locate only the installer filesystem named by GRUB. Never scan/write disks.
log=/tmp/opentivo-bootstrap.log
exec >>"$log" 2>&1
chmod 600 "$log"
printf '\nMIPSdvr live bootstrap started\n'
xsetroot -solid black
xset s off
xset -dpms

read_identity() {
 uuid=
 for arg in $(cat /proc/cmdline); do
  case "$arg" in opentivo.media_uuid=*) uuid=${arg#opentivo.media_uuid=};; esac
 done
 uuid=$(printf '%s' "$uuid" | tr '[:lower:]' '[:upper:]')
 if ! printf '%s\n' "$uuid" | grep -Eq '^[0-9A-F]{4}-[0-9A-F]{4}$'; then
  reason='The boot entry has no valid installer filesystem ID.'
  return 1
 fi
 device=/dev/disk/by-uuid/$uuid
}

check_media() {
 candidate=$1
  # The read-only FAT mount can belong to root; use the same privileges as
  # the native launcher instead of mistaking access restrictions for absence.
  sudo -n test -r "$candidate/launch_native.py" || return 1
  sudo -n test -r "$candidate/version.json" || return 1
  sudo -n test -r "$candidate/application.tar.gz" || return 1
  source=$(sudo -n findmnt -rn -o SOURCE -T "$candidate" 2>/dev/null) || return 1
  [ -e "$device" ] || return 1
  [ "$(readlink -f "$source")" = "$(readlink -f "$device")" ] || return 1
  media=$candidate
  return 0
}

find_media() {
 # Include our own remount: LightDM may start this session more than once.
 for candidate in /run/opentivo-media/opente3 /run/live/medium/opente3 /lib/live/mount/medium/opente3 /cdrom/opente3; do
  check_media "$candidate" && return 0
 done
 # Live-boot/udisks can retain the same USB at another mountpoint after toram.
 # Enumerate mounts of this exact source only, never arbitrary filesystems.
 [ -e "$device" ] || return 1
 points=$(sudo -n findmnt -rn -S "$(readlink -f "$device")" -o TARGET 2>/dev/null)
 while IFS= read -r point; do
  [ -n "$point" ] || continue
  check_media "$point/opente3" && return 0
 done <<EOF
$points
EOF
 return 1
}

open_media() {
 read_identity || return 1
 attempt=0
 while [ "$attempt" -lt 30 ]; do
  find_media && return 0
  if [ -e "$device" ]; then
   # An unrelated mount must never be covered, changed or unmounted here.
   if mountpoint -q /run/opentivo-media; then
    reason="The installer mount is present, but its files or filesystem ID do not match $uuid."
    return 1
   fi
   sudo -n mkdir -p /run/opentivo-media || { reason='The installer mount directory could not be prepared.'; return 1; }
   if timeout 10 sudo -n mount -o ro "$device" /run/opentivo-media; then
    if find_media; then return 0; fi
    reason="Installer USB $uuid was mounted, but the MIPSdvr launcher or payload files are missing."
   else
    reason="Installer USB $uuid could not be mounted read-only. See $log."
   fi
   return 1
  fi
  attempt=$((attempt+1))
  sleep 1
 done
 reason="Installer USB $uuid was not detected within 30 seconds."
 return 1
}

while :; do
 reason=
 if open_media; then
  printf 'Starting native installer from %s (filesystem %s)\n' "$media" "$uuid"
  sudo -n /usr/bin/python3 "$media/launch_native.py" --media "$media"
  status=$?
  printf 'Native installer exited with status %s\n' "$status"
  if [ -f /run/opentivo-live/data/live-runtime.log ]; then
   tail -n 30 /run/opentivo-live/data/live-runtime.log
  fi
  reason="The native installer exited with status $status. Its files were found at $media. See $log for the original error."
 fi
 printf '%s\n' "$reason"
 message=$(mktemp /tmp/opentivo-bootstrap-error.XXXXXX) || exit 1
 printf 'MIPSdvr installer could not start.\n\n%s\n\nKeep the installer USB connected and select Retry.\nLog: %s\n' "$reason" "$log" > "$message"
 xmessage -center -buttons 'Retry:0,Restart:10,Shut down:11' -default Retry -file "$message"
 answer=$?
 rm -f "$message"
 case "$answer" in
  0) ;;
  10) sudo -n reboot; exit $?;;
  11) sudo -n poweroff; exit $?;;
  *) exit 1;;
 esac
done
