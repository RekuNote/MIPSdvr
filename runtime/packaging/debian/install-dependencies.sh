#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
app=${OPENTIVO_DEPENDENCY_APP:-/opt/opente3/project}
checker="$app/tools/runtime_dependencies.py"
# Retire stale installer-media entries even when all dependencies are ready.
python3 "$app/tools/ensure_debian_sources.py"
missing=$(python3 "$checker" missing)
if [ -n "$missing" ]; then
    apt_options=(-o Acquire::Retries=5 -o Acquire::http::Timeout=45 -o Acquire::https::Timeout=45)
    # One unreachable mirror or a slow connection makes "apt-get update" exit
    # 100 ("Some index files failed to download") even when the lists the
    # install needs are fine. Retry with back-off, then let the install decide.
    for attempt in 1 2 3 4; do
        apt-get "${apt_options[@]}" update && break
        echo "MIPSdvr: package index refresh attempt $attempt failed; retrying" >&2
        sleep $((attempt * 10))
    done
    mapfile -t packages <<< "$missing"
    installed=0
    for attempt in 1 2 3; do
        if apt-get -y --no-upgrade "${apt_options[@]}" install "${packages[@]}"; then installed=1; break; fi
        echo "MIPSdvr: package install attempt $attempt failed; refreshing and retrying" >&2
        sleep $((attempt * 15))
        apt-get "${apt_options[@]}" update || true
    done
    if [ "$installed" != 1 ]; then
        echo "Could not download required packages (${packages[*]}). Check the internet connection and try again." >&2
        exit 100
    fi
fi
python3 -c 'import av; import PIL; import tkinter'
python3 "$app/tools/flirc_support.py" rules
python3 "$checker" mark
if [ "${OPENTIVO_DEPENDENCIES_NO_SERVICE_START:-0}" != 1 ]; then
    # debian_boot_config.py turns SSH on or off from the owner's setting.
    systemctl enable avahi-daemon.service opente3-ssh-lan.service
    if [ -d /run/systemd/system ]; then
        systemctl start opente3-ssh-lan.service avahi-daemon.service
    fi
fi
