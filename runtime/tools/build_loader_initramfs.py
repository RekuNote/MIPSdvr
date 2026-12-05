"""Build a kernel initramfs for an offline Premiere dynamic-loader probe."""
import argparse
import gzip
import hashlib
import shlex
import stat
from pathlib import Path

from guest_storage import storage_modules
from guest_nexus import video_timings
from inspect_native_runtime import inspect
from mips_elf import MipsElf


LOADER_INIT = b"""#!/bin/busybox sh
export LD_LIBRARY_PATH=/lib:/platform/lib
echo OPENTE3_LOADER_BEGIN
/lib/ld.so.1 --list /tvbin/tivoapp
status=$?
echo OPENTE3_LOADER_STATUS $status
/bin/busybox poweroff -f
"""


STARTUP_INIT = rb"""#!/bin/busybox sh
export PATH=/bin:/sbin:/platform/tvbin:/tvbin
export TIVO_ROOT=/
export TV_LOCALE=enUS
export locale_cache=/var/locale-cache
export TV_URL_RESOURCE_BASE=file:///tvres/cablecardatsc2_TiVo
export LD_LIBRARY_PATH=/lib:/platform/lib
umask 0
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev
# The VM has no physical LEDs. The front-panel probe opens this file.
[ -e /dev/frontpanel ] || : > /dev/frontpanel
/bin/busybox mkdir -p /dev/shm /volatile/run /volatile/tmkblock /volatile/etc /volatile/tmp /volatile/lib /volatile/shm /volatile/dev
# HPK on the Premiere reads the CP0 clock rate from /proc/cpuinfo.
clock=$(/bin/busybox dmesg | /bin/busybox sed -n 's/.*sched_clock: .*bits at \([0-9][0-9]*\)MHz,.*/\1/p' | /bin/busybox head -n 1)
if [ -z "$clock" ]; then
    echo OPENTE3_CLOCK_UNAVAILABLE
    /bin/busybox poweroff -f
fi
/bin/busybox cat /proc/cpuinfo > /run/opente3-cpuinfo
printf 'cycle counter frequency\t: %s\n' "$((clock * 1000000))" >> /run/opente3-cpuinfo
/bin/busybox mount -o bind /run/opente3-cpuinfo /proc/cpuinfo || /bin/busybox poweroff -f
echo OPENTE3_CLOCK_HZ "$((clock * 1000000))"
printf "%s\n" "$TV_LOCALE" > "$locale_cache"
cd /var/tmp
# Capture registers and stack mappings when the guest process traps.
ulimit -c unlimited
echo /run/opente3.core > /proc/sys/kernel/core_pattern
echo 0x01 > /proc/self/coredump_filter
/bin/busybox mkdir -p /var/dev
/bin/busybox ln -s /dev/log /var/dev/log
/bin/busybox mkdir -p /db/sqlite_temp /db/certs /tmp /var/log /var/persist
export OPENTE3_OFFLINE_MALTA=1
# libhwcap's original environment override (GetNumCableCardSlotsInternal,
# IDA 0xe128) describes one empty Premiere slot. Without it this unknown
# virtual board has zero slots, but its CableCARD controller still waits.
export TIVO_HWCAP_NUM_CABLE_CARD_SLOTS=1
export hpk_implementation=Gen07
export primary_drive=sda
export internal_drive=sda
export TIVO_REMOTE=TIVO
export TMP_DIR=/var/tmp TVBUS_ALLOW_LOCAL_FAST_PATH=1
export MFS_DEVICE=/dev/sda10 TCL_LIBRARY=/lib/tcl
# The debug console must inherit the same non-deadlined disk IO selection
# as mfsd, tivosh startup scripts and MyWorld.
export RSWS=false
if [ @DEBUG_CONSOLE@ = 1 ]; then
    # Inherit the hardware-adapter environment as well as a controlling tty.
    /bin/busybox setsid /bin/busybox sh -c \
        'exec /bin/busybox sh -i </dev/ttyS1 >/dev/ttyS1 2>&1' &
fi
: > /run/firmware.log
/bin/busybox syslogd -O /run/firmware.log || /bin/busybox poweroff -f
/bin/busybox tail -n +1 -f /run/firmware.log &
log_reader=$!
preload=/lib/libopente3_guest.so
if [ -f /lib/libopente3_nexus.so ]; then
    preload=$preload:/lib/libopente3_nexus.so
    # Keep the remote input pollable on a virtual board without an IR driver.
    /bin/busybox mkfifo /dev/ircatch0
    exec 8<>/dev/ircatch0
fi
if [ -x /tvbin/HaxeHost ]; then
    LD_PRELOAD="$preload" /bin/bash -c 'echo OPENTE3_SHELL_SHIM_READY'
    shell_status=$?
    echo OPENTE3_SHELL_SHIM_STATUS "$shell_status"
    if [ "$shell_status" -ne 0 ]; then
        /bin/busybox poweroff -f
    fi
fi
capture_frame() {
    echo OPENTE3_CAPTURE_BEGIN
    if [ -b /dev/sdb ] && [ -s /run/opente3-nexus-heap ]; then
        /bin/busybox dd if=/run/opente3-nexus-heap of=/dev/sdb bs=65536
        /bin/busybox sync
        echo OPENTE3_HEAP_EXPORT_STATUS $?
    fi
    /bin/busybox timeout 25 /bin/busybox env LD_PRELOAD="$preload:/lib/librt.so.1" \
        /tvbin/TvGraphicsCompositorDaemon -framebuffer /run/opente3-frame.png
    echo OPENTE3_CAPTURE_STATUS $?
    [ -s /run/opente3-frame.png ] || return 1
    kill -STOP "$log_reader"
    echo OPENTE3_FRAME_BEGIN
    /bin/busybox od -An -v -tx1 /run/opente3-frame.png
    echo OPENTE3_FRAME_END
    kill -CONT "$log_reader"
}
if [ -x /bin/opente3-to-host ]; then
    /bin/busybox nc -ll -p 1401 -e /bin/opente3-to-host &
    /bin/busybox nc -ll -p 1402 -e /bin/opente3-to-local &
fi
if [ -x /tvbin/TvGraphicsCompositorDaemon ]; then
    echo OPENTE3_COMPOSITOR_BEGIN
    /bin/busybox timeout 8 /bin/busybox env LD_PRELOAD="$preload:/lib/librt.so.1" /tvbin/TvGraphicsCompositorDaemon -start
    echo OPENTE3_COMPOSITOR_LAUNCH_STATUS $?
fi
if [ -x /tvbin/osdwriter ]; then
    echo OPENTE3_SPLASH_BEGIN
    /bin/busybox sleep 1
    /bin/busybox timeout 8 /bin/busybox env LD_PRELOAD="$preload:/lib/librt.so.1" \
        /tvbin/osdwriter /platform/splashscreens/enUS/AlmostThere.png &
    /bin/busybox sleep 2
    capture_frame
    echo OPENTE3_STARTUP_STATUS $?
    /bin/busybox poweroff -f
fi
if [ -x /bin/tivo-apm ]; then
    for module in /opente3-modules/*.ko; do
        /bin/busybox insmod "$module" || {
            echo OPENTE3_MFS_STATUS 1
            /bin/busybox poweroff -f
        }
    done
    for attempt in 1 2 3 4 5; do
        [ -b /dev/sda ] && break
        /bin/busybox sleep 1
    done
    if [ ! -b /dev/sda10 ]; then
        /bin/tivo-apm /dev/sda || {
            echo OPENTE3_MFS_STATUS 2
            /bin/busybox poweroff -f
        }
    fi
    export MFS_DEVICE=/dev/sda10
    export TCL_LIBRARY=/lib/tcl
    if [ -x /sbin/iptables ]; then
        /bin/busybox ifconfig lo 127.0.0.1 up &&
        /sbin/iptables -N block || {
            echo OPENTE3_MFS_STATUS 4
            /bin/busybox poweroff -f
        }
    fi
    if [ @HOST_NETWORK@ = 1 ]; then
        # The local host bridge is on this subnet. No default route or DNS is
        # configured: guest traffic is limited to this virtual link.
        /bin/busybox ifconfig eth0 10.0.2.15 netmask 255.255.255.0 up || /bin/busybox poweroff -f
        echo OPENTE3_HOST_NETWORK_READY
        if [ -x /bin/opente3-frame-pump ]; then
            /bin/opente3-frame-pump </dev/null >/run/frame-pump.log 2>&1 &
        fi
        if [ -x /bin/opente3-frame-map ]; then
            /bin/opente3-frame-map </dev/null >/run/frame-map.log 2>&1 &
        fi
    fi
    # Switch to HPK's original non-deadlined path for generic Linux storage.
    export RSWS=false
    echo OPENTE3_MFSD_BEGIN
    LD_PRELOAD=/lib/libopente3_guest.so /tvbin/mfsd &
    mfs_pid=$!
    for attempt in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
        if /bin/busybox grep -Fq "The MfsDaemon is starting up" /run/firmware.log; then
            break
        fi
        if ! kill -0 "$mfs_pid" 2>/dev/null; then
            break
        fi
        /bin/busybox sleep 1
    done
    if ! /bin/busybox grep -Fq "The MfsDaemon is starting up" /run/firmware.log; then
        echo OPENTE3_MFS_STATUS 3
        /bin/busybox poweroff -f
    fi
    echo OPENTE3_MFSD_READY "$mfs_pid"
    echo OPENTE3_SQL_CONVERT_BEGIN
    /bin/busybox timeout 300 /bin/busybox env LD_PRELOAD=/lib/libopente3_guest.so:/lib/librt.so.1 /tvbin/convert-sqldb /db
    sql_status=$?
    echo OPENTE3_SQL_CONVERT_STATUS "$sql_status"
    # IDA: convert_sqldb also returns 1 when it recreated database sets.
    if [ "$sql_status" -ne 0 ] && [ "$sql_status" -ne 1 ]; then
        /bin/busybox poweroff -f
    fi
    /bin/busybox timeout 45 /bin/busybox env LD_PRELOAD=/lib/libopente3_guest.so \
        /tvbin/tivosh /etc/opente3-check-sql-schema.tcl
    schema_status=$?
    echo OPENTE3_SQL_SCHEMA_STATUS "$schema_status"
    if [ "$schema_status" -ne 0 ]; then
        /bin/busybox poweroff -f
    fi
    if [ -f /etc/opente3-image-base-url ]; then
        /bin/busybox env LD_PRELOAD=/lib/libopente3_guest.so:/lib/librt.so.1 \
            /tvbin/tivosh /etc/opente3-configure-image-base.tcl
        image_status=$?
        echo OPENTE3_IMAGE_BASE_STATUS "$image_status"
        [ "$image_status" -eq 0 ] || /bin/busybox poweroff -f
    fi
    if [ -f /etc/opente3-local-guide-policy.bin ]; then
        /bin/busybox touch /run/opente3-jellyfin-live-tv-authorized
        /bin/busybox env LD_PRELOAD=/lib/libopente3_guest.so:/lib/librt.so.1 \
            /tvbin/tivosh /etc/opente3-local-service.tcl
    fi
    if [ -f /etc/opente3-complete-setup.tcl ]; then
        echo OPENTE3_CONFIGURED_BEGIN
        /bin/busybox timeout 45 /bin/busybox env LD_PRELOAD=/lib/libopente3_guest.so:/lib/librt.so.1 \
            /tvbin/tivosh /etc/opente3-complete-setup.tcl
        status=$?
        echo OPENTE3_CONFIGURED_STATUS $status
        if [ "$status" -ne 0 ]; then
            /bin/busybox poweroff -f
        fi
    fi
    if [ -f /etc/opente3-ui-mode ]; then
        mode=$(/bin/busybox cat /etc/opente3-ui-mode)
        /bin/busybox timeout 45 /bin/busybox env LD_PRELOAD=/lib/libopente3_guest.so:/lib/librt.so.1 \
            /tvbin/tivosh /etc/opente3-select-ui-mode.tcl "$mode" @HDUI_OPT_IN@
        mode_status=$?
        echo OPENTE3_UI_MODE_STATUS "$mode_status"
        if [ "$mode_status" -ne 0 ]; then
            /bin/busybox poweroff -f
        fi
    fi
fi
if [ -x /platform/tvbin/podapp ]; then
    echo OPENTE3_PODAPP_BEGIN
    LD_PRELOAD=/lib/libopente3_guest.so /platform/tvbin/podapp &
fi
if [ -x /bin/pod-socket ]; then
    /bin/pod-socket &
fi
if [ -x /bin/tvbus-switcher ]; then
    export TMP_DIR=/var/tmp TVBUS_ALLOW_LOCAL_FAST_PATH=1
    /bin/tvbus-switcher &
fi
if [ -f /etc/opente3-atlas-args ]; then
    /bin/busybox mkdir -p /var/tmp/shmemd
    (
        cd /var/tmp/shmemd || exit 1
        echo OPENTE3_SHMEMD_BEGIN
        LD_PRELOAD="$preload:/lib/librt.so.1" /tvbin/shmemd
        echo OPENTE3_SHMEMD_EXIT $?
    ) &
    for attempt in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
        /bin/busybox grep -Fq "TOTAL for shmemd" /run/firmware.log && break
        /bin/busybox sleep 1
    done
    if [ -x /tvbin/SystemServices ]; then
        /bin/busybox mkdir -p /var/tmp/SystemServices
        (
            cd /var/tmp/SystemServices || exit 1
            echo OPENTE3_SYSTEMSERVICES_BEGIN
            LD_PRELOAD="$preload" /tvbin/SystemServices
            echo OPENTE3_SYSTEMSERVICES_EXIT $?
        ) &
    fi
    for service in RendezvousDaemon KnownHostComponent; do
        if [ -x /tvbin/$service ]; then
            /bin/busybox mkdir -p /var/tmp/$service
            (
                cd /var/tmp/$service || exit 1
                export BROWSE_LIST='_tivo-mindrpc._tcp;_tivo-hme._tcp;_tivo-music._tcp;_tivo-photos._tcp;_tivo-videos._tcp;_tivo-videostream._tcp;_tivo-xcode._tcp'
                echo OPENTE3_DISCOVERY_BEGIN "$service"
                LD_PRELOAD="$preload:/lib/librt.so.1" /tvbin/$service
                echo OPENTE3_DISCOVERY_EXIT "$service" $?
            ) &
        fi
    done
    /bin/busybox mkdir -p /var/tmp/tcphonehome
    (
        cd /var/tmp/tcphonehome || exit 1
        echo OPENTE3_TCPHONEHOME_BEGIN
        LD_PRELOAD="$preload:/lib/librt.so.1" /tvbin/tcphonehome
        echo OPENTE3_TCPHONEHOME_EXIT $?
    ) &
    (
        until /bin/busybox grep -Fq "TOTAL for myworld" /run/firmware.log; do
            /bin/busybox sleep 1
        done
        if [ @HOST_NETWORK@ = 1 ]; then
            /bin/busybox ifconfig eth0 10.0.2.15 netmask 255.255.255.0 up
        fi
        if [ -f /etc/opente3-jellyfin-channels.tcl ]; then
            LD_PRELOAD="$preload:/lib/librt.so.1" /bin/busybox timeout 30 /tvbin/tivosh /etc/opente3-npk-setup.tcl
            echo OPENTE3_JELLYFIN_CHANNEL_IMPORT_BEGIN
            LD_PRELOAD="$preload:/lib/librt.so.1" /bin/busybox timeout 900 /tvbin/tivosh /etc/opente3-jellyfin-channels.tcl > /run/opente3-channel-import.log 2>&1
            /bin/busybox tail -n 1 /run/opente3-channel-import.log
        fi
        /bin/busybox mkdir -p /var/tmp/StandbyHost /var/tmp/SiHost /var/tmp/LaunchUI
        ( cd /var/tmp/StandbyHost; LD_PRELOAD="$preload:/lib/librt.so.1" /tvbin/StandbyHost ) &
        if [ -x /tvbin/HaxeHost ]; then
            /bin/busybox mkdir -p /var/tmp/HaxeHost /var/tmp/mindd
            (
                cd /var/tmp/mindd || exit 1
                echo OPENTE3_MINDD_BEGIN
                LD_PRELOAD="$preload:/lib/librt.so.1" /tvbin/mindd
                echo OPENTE3_MINDD_EXIT $?
            ) &
            (
                cd /var/tmp/HaxeHost || exit 1
                echo OPENTE3_HAXEHOST_BEGIN
                LD_PRELOAD="$preload:/lib/librt.so.1" /tvbin/HaxeHost
                echo OPENTE3_HAXEHOST_EXIT $?
            ) &
        fi
        (
            cd /var/tmp/SiHost
            . /etc/opente3-atlas-args
            LD_PRELOAD="$preload:/lib/librt.so.1" /tvbin/SiHost "$@"
        ) &
        until /bin/busybox grep -Fq "TOTAL for SiHost" /run/firmware.log; do
            /bin/busybox sleep 1
        done
        if [ -x /tvbin/HaxeHost ]; then
            until /bin/busybox grep -Fq "TOTAL for HaxeHost" /run/firmware.log; do
                /bin/busybox sleep 1
            done
        fi
        if [ -f /etc/opente3-npk-setup.tcl ]; then
            LD_PRELOAD="$preload:/lib/librt.so.1" /bin/busybox timeout 30 /tvbin/tivosh /etc/opente3-npk-setup.tcl
        fi
        cd /var/tmp/LaunchUI
        LD_PRELOAD="$preload:/lib/librt.so.1" /tvbin/uilauncher
    ) &
fi
if [ @CAPTURE_AFTER@ -gt 0 ]; then
    (
        /bin/busybox sleep @CAPTURE_AFTER@
        capture_frame
    ) &
fi
echo OPENTE3_STARTUP_BEGIN
set -- /tvbin/myworld
if [ -f /lib/libopente3_guest.so ]; then
    echo OPENTE3_GUEST_ADAPTER
    set -- /bin/busybox env LD_PRELOAD="$preload" "$@"
fi
if [ -x /bin/strace ]; then
    set -- /bin/strace -f -tt -s 160 -o /dev/console "$@"
fi
/bin/busybox timeout @STARTUP_SECONDS@ "$@"
status=$?
echo OPENTE3_STARTUP_STATUS $status
if [ -s /run/opente3.core ]; then
    echo OPENTE3_CORE_BEGIN
    /bin/busybox dd if=/run/opente3.core bs=4096 count=16 2>/dev/null | /bin/busybox gzip -c | /bin/busybox od -An -v -tx1
    echo OPENTE3_CORE_END
fi
# Give the serial log reader time to forward the final syslog records.
/bin/busybox sleep 1
/bin/busybox poweroff -f
"""


class Initramfs:
    def __init__(self, output):
        self.output = output
        self.inode = 0
        self.directories = set()

    def entry(self, name, mode, contents=b"", device=(0, 0), mtime=0):
        self.inode += 1
        name = str(name).encode("ascii") + b"\0"
        fields = (self.inode, mode, 0, 0, 1, mtime, len(contents), 0, 0,
                  device[0], device[1], len(name), 0)
        header = b"070701" + "".join(f"{value:08x}" for value in fields).encode("ascii")
        self.output.write(header + name + b"\0" * (-(len(header) + len(name)) % 4))
        self.output.write(contents)
        self.output.write(b"\0" * (-len(contents) % 4))

    def directory(self, path):
        if path == Path(".") or path in self.directories:
            return
        self.directory(path.parent)
        self.entry(path.as_posix(), stat.S_IFDIR | 0o755)
        self.directories.add(path)

    def file(self, path, contents, mtime=0):
        self.directory(path.parent)
        self.entry(path.as_posix(), stat.S_IFREG | 0o755, contents, mtime=mtime)

    def copy_firmware_tree(self, root, path):
        source = root / path
        if source.is_symlink():
            self.directory(path.parent)
            self.entry(path.as_posix(), stat.S_IFLNK | 0o777, source.readlink().as_posix().encode("ascii"))
        elif source.is_dir():
            self.directory(path)
            for child in sorted(source.iterdir()):
                self.copy_firmware_tree(root, path / child.name)
        elif source.is_file():
            # The firmware IDL loader compares resource timestamps.
            self.file(path, source.read_bytes(), int(source.stat().st_mtime))
        else:
            raise ValueError(f"cannot pack firmware entry {source}")

    def device(self, path, number):
        self.directory(path.parent)
        self.entry(path.as_posix(), stat.S_IFCHR | 0o600, device=number)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("busybox", type=Path, help="statically linked big-endian MIPS busybox binary")
    cli.add_argument("output", type=Path, help="destination for the generated initramfs")
    cli.add_argument("--startup", action="store_true", help="test the original tivoapp process startup")
    cli.add_argument("--runtime-shim", "--clock-shim", dest="runtime_shim", type=Path,
                     help="MIPS compatibility library built with build_guest_shim.py")
    cli.add_argument("--strace", type=Path, help="optional MIPS strace executable compatible with the firmware libc")
    cli.add_argument("--mfs", nargs=2, type=Path, metavar=("DEBIAN_INITRD", "TIVO_APM"),
                     help="start mfsd after loading the disk driver and publishing the APM")
    cli.add_argument("--compositor", action="store_true", help="also probe the original graphics compositor daemon")
    cli.add_argument("--nexus-shim", type=Path, help="software Nexus backend built with build_guest_shim.py --nexus")
    cli.add_argument("--podapp", action="store_true", help="also probe the original CableCARD process")
    cli.add_argument("--offline-pod-socket", type=Path,
                     help="local diagnostic listener executable for the CableCARD socket check")
    cli.add_argument('--guide-channels',type=Path,
                     help='host-generated native NPK channel import script')
    cli.add_argument('--guide-channel-map',type=Path,
                     help='permission-checked channel-number to local media identity map')
    cli.add_argument("--tvbus-switcher", type=Path, help="local TvBus socket switcher executable")
    cli.add_argument('--guide-policy', type=Path, help='permission-checked local Jellyfin guide capabilities')
    cli.add_argument("--haxe-host", action="store_true", help="start the original HaxeHost and pack the HD tcdui runtime (requires --atlas)")
    cli.add_argument("--ui-mode", type=int, choices=(0, 1, 2),
                     help="set ActiveUIMode through native MFS in the disposable overlay (0=ClassicUI, 1=FlashUI, 2=AtlasHDUI)")
    cli.add_argument("--offline-hdui-opt-in", action="store_true",
                     help="set the ArmConfig BackhaulDataOn flag required by HDUI, only in the offline disposable overlay")
    cli.add_argument("--netfilter-modules", type=Path,
                     help="directory of matching Debian x_tables, ip_tables, iptable_filter and xt_tcpudp modules")
    cli.add_argument("--capture-after", type=int, default=0,
                     help="capture the compositor framebuffer this many guest seconds after starting MyWorld")
    cli.add_argument("--splash", action="store_true", help="capture the stock Premiere boot splash and shut down")
    cli.add_argument("--atlas", action="store_true", help="start the firmware's Atlas UI host and launcher")
    cli.add_argument("--complete-offline-setup", action="store_true",
                     help="initialize Guided Setup flags on the disposable guest disk overlay")
    cli.add_argument("--startup-seconds", type=int, default=15, help="guest time limit for the MyWorld probe")
    cli.add_argument("--debug-console", action="store_true", help="start an interactive development shell on the second guest serial port")
    cli.add_argument('--frame-pump', type=Path, help='static original-framebuffer transport executable')
    cli.add_argument('--frame-map', type=Path, help='static Nexus heap physical page-map publisher')
    cli.add_argument("--image-base-url", help="explicit MIPSdvr image-source URL cached in the firmware-created SQL table")
    cli.add_argument("--host-network", action="store_true", help="pack the PCnet driver and configure the local QEMU host link")
    cli.add_argument("--mind-bridge", action="store_true", help="point the unchanged HD client at the local host's RPC bridge")
    args = cli.parse_args()

    if (args.runtime_shim or args.strace) and not args.startup:
        cli.error("--runtime-shim and --strace require --startup")
    if args.mfs and (not args.startup or not args.runtime_shim):
        cli.error("--mfs requires --startup and --runtime-shim")
    if (args.compositor or args.podapp) and not args.runtime_shim:
        cli.error("--compositor and --podapp require --runtime-shim")
    if args.nexus_shim and not args.compositor:
        cli.error("--nexus-shim requires --compositor")
    if args.startup_seconds < 1:
        cli.error("--startup-seconds must be positive")
    if args.offline_pod_socket and (not args.startup or args.podapp):
        cli.error("--offline-pod-socket requires --startup and excludes --podapp")
    if args.tvbus_switcher and not args.startup:
        cli.error("--tvbus-switcher requires --startup")
    if args.netfilter_modules and not args.mfs:
        cli.error("--netfilter-modules requires --mfs")
    if args.splash and (not args.startup or not args.nexus_shim or args.mfs or args.capture_after):
        cli.error("--splash requires --startup and --nexus-shim, without --mfs or --capture-after")
    if args.atlas and not (args.mfs and args.nexus_shim and args.tvbus_switcher):
        cli.error("--atlas requires --mfs, --nexus-shim and --tvbus-switcher")
    if args.haxe_host and not args.atlas:
        cli.error("--haxe-host requires --atlas")
    if args.ui_mode is not None and not args.atlas:
        cli.error("--ui-mode requires --atlas")
    if args.offline_hdui_opt_in and (not args.haxe_host or args.ui_mode not in (1, 2)):
        cli.error("--offline-hdui-opt-in requires --haxe-host and --ui-mode 1 or 2")
    if args.complete_offline_setup and not args.mfs:
        cli.error("--complete-offline-setup requires --mfs")
    if args.image_base_url and (not args.haxe_host or any(c in args.image_base_url for c in "\r\n\x00")):
        cli.error("--image-base-url requires --haxe-host and a single-line URL")
    if args.host_network and not args.mfs:
        cli.error("--host-network requires --mfs")
    if args.mind_bridge and not (args.host_network and args.haxe_host):
        cli.error("--mind-bridge requires --host-network and --haxe-host")
    if args.capture_after < 0 or (args.capture_after and (
        not args.nexus_shim or args.capture_after + 25 >= args.startup_seconds
    )):
        cli.error("--capture-after requires the Nexus shim and a 25-second capture window before timeout")
    busybox = args.busybox.read_bytes()
    if MipsElf(busybox).interpreter:
        cli.error("the guest BusyBox needs to be statically linked")
    root = args.root.resolve()
    runtime = inspect(root, Path("tvbin/tivoapp"), ["/lib", "/platform/lib"])
    if runtime["missing"] or runtime["invalid_objects"] or not runtime["interpreter_present"]:
        cli.error("unresolved firmware libraries. Run inspect_native_runtime.py for details.")
    for enabled, program in ((args.compositor, "tvbin/TvGraphicsCompositorDaemon"),
                             (args.podapp, "platform/tvbin/podapp"),
                             (args.splash, "tvbin/osdwriter")):
        if enabled:
            additional = inspect(root, Path(program), ["/lib", "/platform/lib"])
            if additional["missing"] or additional["invalid_objects"] or not additional["interpreter_present"]:
                cli.error(f"unresolved firmware libraries for {program}")
            runtime["objects"].update(additional["objects"])

    if args.haxe_host:
        # These are loaded by hxcpp/DirectFB at runtime rather than DT_NEEDED
        # by tivoapp. Include their dependency closures without changing them.
        plugins = list((root / "usr/lib/haxe").glob("*"))
        plugins += list((root / "lib/directfb-1.4-5-pure").rglob("*.so"))
        # The original IP-asset player loads this provider dynamically through
        # TmkPluginManager. It is not a DT_NEEDED dependency of tivoapp.
        plugins += [root / 'lib/plugins/mediacontrol/dynTvFfMpegPluginMediaControlProvider.so']
        plugins += [root / "tvbin/haxeapps/tivo_tcdui/tcdui", root / "bin/bash"]
        for plugin in plugins:
            additional = inspect(root, plugin.relative_to(root), ["/lib", "/platform/lib"],
                                 allow_library=True)
            if additional["missing"] or additional["invalid_objects"]:
                cli.error(f"unresolved firmware libraries for {plugin}")
            runtime["objects"].update(additional["objects"])

    runtime_shim = None
    if args.runtime_shim:
        original = (root / "platform/lib/libhpkll.so").read_bytes()
        expected = "eda1d377793942323a2f0acf2d6c8022009b3e90ea9d6a3e64c028e02728287f"
        if hashlib.sha256(original).hexdigest() != expected:
            cli.error("the CPU interface layout is verified only for the traced Premiere library")
        runtime_shim = args.runtime_shim.read_bytes()
        MipsElf(runtime_shim)

    with gzip.open(args.output, "wb", compresslevel=1) as archive:
        initramfs = Initramfs(archive)
        init = STARTUP_INIT.replace(b"@STARTUP_SECONDS@", str(args.startup_seconds).encode("ascii"))
        init = init.replace(b"@DEBUG_CONSOLE@", b"1" if args.debug_console else b"0")
        init = init.replace(b"@HOST_NETWORK@", b"1" if args.host_network else b"0")
        init = init.replace(b"@CAPTURE_AFTER@", str(args.capture_after).encode("ascii"))
        init = init.replace(b"@HDUI_OPT_IN@", b"1" if args.offline_hdui_opt_in else b"0")
        initramfs.file(Path("init"), init if args.startup else LOADER_INIT)
        if args.startup:
            initramfs.directory(Path("proc"))
            initramfs.directory(Path("sys"))
            initramfs.directory(Path("run"))
            initramfs.directory(Path("var/tmp"))
            initramfs.directory(Path("var/run"))
            initramfs.directory(Path("db"))
            for item in (
                "etc/build-version", "etc/TmkLinuxMempoolInitLock", "etc/HpkTmkOssInitLock",
                "etc/mempools", "platform/etc/mempool.conf", "platform/etc/mempools",
                "product", "tvbin/myworld", "tvres", "tvlib/locale", "tvlib/assets",
                "tvlib/font", "tvlib/data", "tvlib/idl",
            ):
                initramfs.copy_firmware_tree(root, Path(item))
        if args.mfs:
            debian_initrd, partition_tool = args.mfs
            helper = partition_tool.read_bytes()
            if MipsElf(helper).interpreter:
                cli.error("the TiVo partition helper needs to be statically linked")
            initramfs.file(Path("bin/tivo-apm"), helper)
            for order, (name, contents) in enumerate(storage_modules(debian_initrd, args.host_network)):
                initramfs.file(Path("opente3-modules") / f"{order:02d}-{name}", contents)
            for item in (
                "tvbin/mfsd", "tvbin/convert-sqldb", "tvbin/tivosh",
                "lib/tcl", "lib/itcl3.2", "tvlib/tcl",
            ):
                initramfs.copy_firmware_tree(root, Path(item))
            schema_check = Path(__file__).resolve().parents[1] / "native/check_sql_schema.tcl"
            initramfs.file(Path("etc/opente3-check-sql-schema.tcl"), schema_check.read_bytes())
            if args.guide_channels:
                initramfs.file(Path('etc/opente3-jellyfin-channels.tcl'),args.guide_channels.read_bytes())
                initramfs.file(Path('etc/opente3-npk-setup.tcl'),
                               (Path(__file__).resolve().parents[1]/'native/complete_virtual_channel_setup.tcl').read_bytes())
            if args.guide_channel_map:
                initramfs.file(Path('etc/opente3-jellyfin-channel-map.tsv'),args.guide_channel_map.read_bytes())
            if args.image_base_url:
                script = Path(__file__).resolve().parents[1] / "native/configure_image_base.tcl"
                initramfs.file(Path("etc/opente3-configure-image-base.tcl"), script.read_bytes())
                initramfs.file(Path("etc/opente3-image-base-url"), (args.image_base_url + "\n").encode())
            if args.complete_offline_setup:
                setup = Path(__file__).resolve().parents[1] / "native/complete_offline_setup.tcl"
                initramfs.file(Path("etc/opente3-complete-setup.tcl"), setup.read_bytes())
                initramfs.file(Path("etc/opente3-npk-setup.tcl"),
                               (Path(__file__).resolve().parents[1] / 'native/complete_virtual_channel_setup.tcl').read_bytes())
                if args.host_network:
                    initramfs.file(Path("etc/opente3-enable-tcp-remote"), b'1\n')
        if args.netfilter_modules:
            for order, name in enumerate(("x_tables", "ip_tables", "iptable_filter", "xt_tcpudp"), 90):
                module = (args.netfilter_modules / f"{name}.ko").read_bytes()
                if (module[:4] != b"\x7fELF" or module[4:6] != b"\x02\x02" or
                    module[16:20] != b"\x00\x01\x00\x08"):
                    cli.error(f"{name}.ko must be a big-endian MIPS64 kernel module")
                initramfs.file(Path("opente3-modules") / f"{order}-{name}.ko", module)
            # The host of the firewall tool is the stock guest kernel. It
            # cannot use the HPK compatibility library inherited from MyWorld.
            initramfs.file(Path("usr/sbin/iptables"), (root / "sbin/iptables").read_bytes())
            initramfs.file(Path("sbin/iptables"),
                           b'#!/bin/busybox sh\nunset LD_PRELOAD\nexec /usr/sbin/iptables "$@"\n')
            initramfs.file(Path("etc/IpTablesLock"), b"")
        if args.host_network:
            initramfs.copy_firmware_tree(root, Path('sbin/dhclient'))
            initramfs.file(Path('etc/dhclient-script'),
                (Path(__file__).resolve().parents[1] / 'native/dhclient-local-script').read_bytes())
        if args.podapp:
            initramfs.copy_firmware_tree(root, Path("tvlib/misc/fkscert.pub"))
        if args.splash:
            initramfs.copy_firmware_tree(root, Path("platform/splashscreens/enUS/AlmostThere.png"))
        if args.atlas:
            for name in ("shmemd", "tcphonehome", "SiHost", "StandbyHost", "uilauncher"):
                initramfs.copy_firmware_tree(root, Path("tvbin") / name)
            if (root / "etc/mime.types").is_file():
                initramfs.copy_firmware_tree(root, Path("etc/mime.types"))
            atlas = (root / "opt/tivo/atlas.prg.config").read_text(encoding="ascii")
            arguments = [token for line in atlas.splitlines() if line.startswith("ARGVEC ")
                         for token in shlex.split(line[len("ARGVEC"):])]
            if not arguments or arguments[0] != "SiHost":
                cli.error("expected SiHost arguments in the firmware's Atlas launch configuration")
            initramfs.file(Path("etc/opente3-atlas-args"),
                           ("set -- " + shlex.join(arguments[1:]) + "\n").encode("ascii"))
            if args.ui_mode is not None:
                initramfs.file(Path("etc/opente3-ui-mode"), f"{args.ui_mode}\n".encode("ascii"))
                script = Path(__file__).resolve().parents[1] / "native/select_ui_mode.tcl"
                initramfs.file(Path("etc/opente3-select-ui-mode.tcl"), script.read_bytes())
        if args.haxe_host:
            initramfs.copy_firmware_tree(root, Path("tvbin/HaxeHost"))
            initramfs.copy_firmware_tree(root, Path("tvbin/mindd"))
            initramfs.copy_firmware_tree(root, Path("tvbin/SystemServices"))
            for service in ('RendezvousDaemon', 'KnownHostComponent'):
                initramfs.copy_firmware_tree(root, Path('tvbin') / service)
            initramfs.copy_firmware_tree(root, Path("bin/sh"))
            initramfs.copy_firmware_tree(root, Path("etc/directfbrc"))
            for child in (root / "tvbin/haxeapps/tivo_tcdui").iterdir():
                # IDA databases are host analysis artifacts, never firmware.
                if child.suffix not in {".i64", ".id0", ".id1", ".id2", ".nam", ".til"} and child.name != "tcdui":
                    if args.mind_bridge and child.name == 'config.xml':
                        config = child.read_bytes()
                        for old, new in ((b'<JsonPort>1400</JsonPort>', b'<JsonPort>1401</JsonPort>'),):
                            if config.count(old) != 1:
                                cli.error('unrecognized firmware Mind endpoint configuration')
                            config = config.replace(old, new)
                        initramfs.file(child.relative_to(root), config)
                    else:
                        initramfs.copy_firmware_tree(root, child.relative_to(root))
            if args.mind_bridge:
                initramfs.file(Path('bin/opente3-to-host'),
                    b'#!/bin/busybox sh\nexec /bin/busybox nc 10.0.2.2 11401\n')
                initramfs.file(Path('bin/opente3-to-local'),
                    b'#!/bin/busybox sh\nexec /bin/busybox nc 127.0.0.1 1400\n')
        for guest_name, binary in (("pod-socket", args.offline_pod_socket),
                                   ("tvbus-switcher", args.tvbus_switcher),
                                   ('opente3-frame-pump', args.frame_pump),
                                   ('opente3-frame-map', args.frame_map)):
            if binary:
                program = binary.read_bytes()
                if MipsElf(program).interpreter:
                    cli.error(f"{binary} must be a statically linked guest program")
                initramfs.file(Path("bin") / guest_name, program)
        if args.guide_policy:
            initramfs.file(Path('etc/opente3-local-guide-policy.bin'),args.guide_policy.read_bytes())
            initramfs.file(Path('etc/opente3-local-service.tcl'),
                (Path(__file__).resolve().parents[1]/'native/configure_jellyfin_service.tcl').read_bytes())
        initramfs.file(Path("bin/busybox"), busybox)
        # Firmware scripts also use absolute utility paths. These static
        # applets must work even when a firmware LD_PRELOAD is inherited.
        for name in ("mkdir", "rm", "ln", "cat", "cp", "mv", "touch", "sed", "grep",
                     "awk", "cut", "sort", "head", "tail", "sleep", "date", "uname",
                     "basename", "dirname", "readlink", "ls", "sync"):
            initramfs.entry(f"bin/{name}", stat.S_IFLNK | 0o777, b"busybox")
        initramfs.device(Path("dev/console"), (5, 1))
        initramfs.device(Path("dev/null"), (1, 3))
        for library in sorted(runtime["objects"]):
            path = Path(library)
            initramfs.file(path, (root / path).read_bytes())
        if runtime_shim is not None:
            initramfs.file(Path("lib/libopente3_guest.so"), runtime_shim)
        if args.nexus_shim:
            nexus = args.nexus_shim.read_bytes()
            MipsElf(nexus)
            initramfs.file(Path("lib/libopente3_nexus.so"), nexus)
            initramfs.file(Path("etc/opente3-video-timings"),
                           video_timings(root / "platform/lib/modules/bcm7405.ko"))
        if args.strace:
            tracer = args.strace.read_bytes()
            MipsElf(tracer)
            initramfs.file(Path("bin/strace"), tracer)
        initramfs.entry("TRAILER!!!", 0)
    from malta_initrd import pad_boot_image
    pad_boot_image(args.output)
    print(f"Packed {len(runtime['objects'])} firmware ELF objects into {args.output}")


if __name__ == "__main__":
    main()

