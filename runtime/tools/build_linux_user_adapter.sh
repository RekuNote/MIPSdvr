#!/bin/sh
# Build a staged MIPS o32 adapter against the original firmware ABI.
# Promotion remains a separate step after testing the real service stack.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
data=${OPENTE3_TRANSLATION_DATA:-/var/lib/opente3}
output=${1:-"$data/adapters/libopente3-linux-user-rebuilt.so"}
cd "$root"
mips-linux-gnu-gcc -D_TIME_BITS=32 -D_FILE_OFFSET_BITS=32 \
 -mips32 -mabi=32 -mfp32 -O2 -Wall -Wextra -fPIC -fno-stack-protector \
 -shared -nostdlib -Wl,--hash-style=sysv -o "$output" \
 native/hpk_clock.c native/linux_user_dirent.c native/linux_user_disk.c native/system_info_host.c native/rf_policy.c native/channel_numbers.c native/channel_categories.c \
 native/tmk_shm.c native/hpk_guest_devices.c native/fault_trace.c native/tmk_locale.c native/library_lists.c native/series_bookmark.c native/bookmark_preview.c native/channel_cache_safety.c native/channel_quality.c native/torrents_browse_list.c native/live_signal_recovery.c native/paused_seek.c native/fullscreen_trick_bar.c native/miniplayer_aperture.c \
 native/jellyfin_media.c native/settings_rpc_trace.c native/legacy_libc.c native/live_channel_presentation.c native/guide_tune_trace.c native/vod_launch_trace.c native/settings_autoboot.c native/banner_service.c native/settings_channels.c native/central_menu.c native/central_layout.c native/find_torrents.c native/central_host.c native/torrents_search_options.c native/host_info.c native/network_summary.c native/thumbnail_layout.c native/native_repaint.c native/discovery_refresh.c native/discovery_cards.c native/myshows_options.c native/download_route.c native/device_name.c native/channel_logos.c native/network_wifi.c native/phone_home.c native/vudu_lifecycle.c native/vudu_thread_policy.c native/youtube_app.c native/appact_mrv.c \
 -L"$data/linuxfs/firmware/lib" -Wl,--no-as-needed -l:librt.so.1 -l:libtmk.so
printf 'Staged adapter: %s\n' "$output"
