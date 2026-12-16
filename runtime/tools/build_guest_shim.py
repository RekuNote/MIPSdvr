"""Build the MIPSdvr compatibility library for the Premiere's MIPS o32 ABI."""
import argparse
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]

# Match build_linux_user_adapter.sh: the installed adapter includes the native
# menu/application, presentation and network hooks as well as the core ABI.
LINUX_USER_SOURCES = (
    'hpk_clock.c', 'linux_user_dirent.c', 'linux_user_disk.c', 'system_info_host.c',
    'rf_policy.c', 'channel_numbers.c', 'channel_categories.c', 'tmk_shm.c',
    'hpk_guest_devices.c', 'fault_trace.c', 'tmk_locale.c', 'library_lists.c',
    'series_bookmark.c', 'bookmark_preview.c', 'channel_cache_safety.c',
    'channel_quality.c', 'torrents_browse_list.c', 'live_signal_recovery.c',
    'paused_seek.c', 'fullscreen_trick_bar.c', 'miniplayer_aperture.c',
    'jellyfin_media.c', 'settings_rpc_trace.c', 'legacy_libc.c',
    'live_channel_presentation.c', 'guide_tune_trace.c', 'vod_launch_trace.c',
    'settings_autoboot.c', 'banner_service.c', 'settings_channels.c',
    'central_menu.c', 'central_layout.c', 'find_torrents.c', 'central_host.c',
    'torrents_search_options.c', 'host_info.c', 'network_summary.c',
    'thumbnail_layout.c', 'native_repaint.c', 'discovery_refresh.c',
    'discovery_cards.c', 'myshows_options.c', 'download_route.c',
    'device_name.c', 'channel_logos.c', 'network_wifi.c', 'phone_home.c',
    'vudu_lifecycle.c', 'vudu_thread_policy.c', 'youtube_app.c', 'appact_mrv.c',
)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("zig", type=Path, help="path to the Zig executable (tested with 0.14.1)")
    cli.add_argument("output", type=Path)
    cli.add_argument("--trace-clock", action="store_true")
    cli.add_argument("--nexus", action="store_true", help="build the software Nexus backend")
    cli.add_argument('--clock-only',action='store_true',help='build only the original HPK CPU clock interface adapter')
    cli.add_argument('--linux-user',action='store_true',help='build Linux user-mode clock and directory ABI adapters')
    cli.add_argument('--frame-present', action='store_true', help='experimental DirectFB adapter; not enabled by the launcher')
    cli.add_argument('--native-present', action='store_true', help='capture at the original DirectFB Render boundary (Nexus only)')
    cli.add_argument('--host-present', action='store_true', help='acknowledged host capture at the original Render boundary')
    cli.add_argument("--trace-body-config", action="store_true",
                     help="diagnostic forwarding hooks for the original bodyConfigSearch callbacks")
    cli.add_argument('--trace-settings', action='store_true',
                     help='timing-only forwarding hooks for synchronous settings RPCs')
    cli.add_argument("--firmware-root", type=Path, default=ROOT / "research/extracted/root",
                     help="extracted firmware supplying the compatibility library dependencies")
    args = cli.parse_args()
    if args.clock_only and (args.nexus or args.frame_present):cli.error('--clock-only cannot be combined with graphics adapters')
    if args.linux_user and (args.nexus or args.frame_present or args.clock_only):cli.error('--linux-user is a separate adapter target')
    zig = args.zig.resolve(strict=True)
    output = args.output.resolve()
    headers = zig.parent / "lib/libc/include"
    command = [
        str(zig), "cc", "-target", "mips-linux-gnu.2.17", "-march=mips32",
        "-O2", "-Wall", "-Wextra", "-fPIC", "-shared", "-nostdlib",
        "-Wl,--hash-style=sysv", "-o", str(output),
    ]
    for directory in ("mips-linux-gnueabihf", "generic-glibc", "mips-linux-any", "any-linux-any"):
        path = headers / directory
        if not path.is_dir():
            cli.error(f"Zig target headers missing at {path}")
        command.extend(("-isystem", str(path)))
    if args.trace_clock:
        command.append("-DOPENTE3_TRACE_CLOCK")
    sources = LINUX_USER_SOURCES if args.linux_user else ('hpk_clock.c',) if args.clock_only else () if args.frame_present else ("nexus_graphics.c", "nexus_media.c", "nexus_transport.c") if args.nexus else (
        "hpk_clock.c", "hpk_guest_devices.c", "tmk_shm.c", "tmk_locale.c", "jellyfin_media.c",
    )
    command.extend(str(ROOT / "native" / name) for name in sources)
    if args.native_present:
        if not args.nexus or args.frame_present:
            cli.error('--native-present requires --nexus')
        command.append(str(ROOT / 'native/nexus_present.c'))
        command.append('-DOPENTE3_HOST_PRESENT')
    if args.host_present:
        if not args.native_present:
            cli.error('--host-present requires --native-present')
    if args.nexus and not args.frame_present:
        # LLVM's compiler runtime is needed internally, but its helpers must
        # never interpose on the 2017 firmware or its dynamic loader.
        command.append('-Wl,--version-script=' + str(ROOT / 'native' / ('nexus_exports.map' if args.native_present else 'nexus_core_exports.map')))
    if args.frame_present:
        command.append(str(ROOT / 'research/brf/frame_present_experiment.c'))
        # Export only the adapter entry point. Compiler runtime helpers must
        # not replace the old firmware's helpers through LD_PRELOAD.
        command.append('-Wl,--version-script=' + str(ROOT / 'research/brf/frame_present_experiment.map'))
    if args.trace_body_config:
        if args.nexus:
            cli.error("--trace-body-config applies to the runtime shim, not --nexus")
        command.append(str(ROOT / "native/body_config_trace.c"))
    if args.trace_settings and not args.linux_user:
        if args.nexus:
            cli.error('--trace-settings applies to the runtime shim, not --nexus')
        command.append(str(ROOT / 'native/settings_rpc_trace.c'))
    build_directory = ROOT
    if args.nexus:
        libraries = args.firmware_root.resolve() / 'lib'
        for name in ('libdl.so.2', 'libpthread.so.0'):
            if not (libraries / name).is_file():
                cli.error(f'missing firmware library {libraries / name}')
        command.extend(('-Wl,--no-as-needed', 'libdl.so.2', 'libpthread.so.0'))
        build_directory = libraries
    else:
        # The shim is inherited by shell scripts as well as tivoapp. Declare
        # its dependencies instead of relying on the main executable to load
        # TMK, HPK interface IDs, and the old libc's realtime clock library.
        libraries = args.firmware_root.resolve() / "lib"
        for name in ("librt.so.1", "libtmk.so"):
            if not (libraries / name).is_file():
                cli.error(f"missing firmware library {libraries / name}")
        command.append("-Wl,--no-as-needed")
        # libtmk has no SONAME. A relative linker input keeps host filesystem
        # paths out of DT_NEEDED; the firmware loader searches /lib normally.
        command.extend(("librt.so.1", "libtmk.so"))
        build_directory = libraries

    env = os.environ.copy()
    env.setdefault("ZIG_GLOBAL_CACHE_DIR", str(output.parent / "zig-cache"))
    subprocess.run(command, check=True, cwd=build_directory, env=env)


if __name__ == "__main__":
    main()
