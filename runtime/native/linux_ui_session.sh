#!/bin/sh
# Original firmware service stack on Linux process-level MIPS translation.
set -eu
wait_for() {
    attempt=0
    while [ "$attempt" -lt 180 ]; do
        /bin/grep -Fq "$1" /run/firmware.log && return 0
        /bin/sleep 1
        attempt=$((attempt+1))
    done
    echo "Firmware readiness timeout: $1" >&2
    return 1
}
start_service() {
    /bin/mkdir -p "/var/tmp/$1"
    ( cd "/var/tmp/$1"; exec "/tvbin/$1" ) &
}
export TIVO_REMOTE=TIVO TMP_DIR=/var/tmp TVBUS_ALLOW_LOCAL_FAST_PATH=1
export TV_URL_RESOURCE_BASE=file:///tvres/cablecardatsc2_TiVo
# Private per-session token rejects a pending Guide category from any older
# runtime. All category callbacks (including All/Favourites/HD) replace it.
( umask 077; printf '%s-%s\n' "$$" "$(/.opente3/busybox date +%s)" > /run/opente3-guide-category-session )
/.opente3/busybox rm -f /run/opente3-guide-category-request
exec 8<>/dev/ircatch0
/.opente3/busybox nc -ll -p 1401 -e /etc/opente3-to-host &
/.opente3/busybox nc -ll -p 1402 -e /etc/opente3-to-local &
/sbin/iptables -N block
/tvbin/TvGraphicsCompositorDaemon -start
start_service mfsd
wait_for 'TOTAL for mfsd'
status=0
/tvbin/convert-sqldb /db || status=$?
[ "$status" = 0 ] || [ "$status" = 1 ]
/tvbin/tivosh /etc/opente3-check-sql-schema.tcl
/tvbin/tivosh /etc/opente3-configure-image-base.tcl
if [ "${OPENTE3_FIRST_RUN_NATIVE:-0}" = 1 ]; then
    # First run: the classic UI makes SiHost the main UI, so its first screen
    # entry opens setup. The HD shell waits forever on a fresh database
    # (no headend/channels yet without Jellyfin) and nothing could navigate.
    /tvbin/tivosh /etc/opente3-select-ui-mode.tcl 0 1
else
    /tvbin/tivosh /etc/opente3-select-ui-mode.tcl 1 1
fi
/tvbin/tivosh /etc/opente3-complete-setup.tcl
if [ -f /etc/opente3-local-service.tcl ]; then /tvbin/tivosh /etc/opente3-local-service.tcl; fi
if [ -x /platform/tvbin/podapp ]; then /platform/tvbin/podapp & fi
# Native tuner DVR: the real podapp serves /var/tmp/.podapp (PSIP acquisition
# for program lock; hpk_guest_devices.c patches its TvCertCrypt init).
# Otherwise the offline stand-in reports an empty CableCARD slot.
if [ "${OPENTE3_NATIVE_TUNERS:-0}" != 1 ]; then /.opente3/pod-socket & fi
if [ "${OPENTE3_NATIVE_TUNERS:-0}" = 1 ]; then
    # Recording inputs; live TV stays on the IP player (linux_user FCanUseRemoteTuner).
    # No CableCard: otherwise CableCardAssoc disables every tuner (ResetInputState).
    export TIVO_HWCAP_NUM_INPUTS=4 TIVO_HWCAP_NUM_SCTE_TUNERS=4 VirtualNimLocked=1 TIVO_HWCAP_NUM_CABLE_CARD_SLOTS=0
    # Transport manager (rc.Sequence_260.StartTransportMgr): serves NetworkApp's
    # RequestDigitalTuner; without it native tunes never reach HPK.
    if [ -x /platform/tvbin/transportapp ]; then /platform/tvbin/transportapp & fi
fi
/.opente3/tvbus-switcher &
start_service shmemd
wait_for 'TOTAL for shmemd'
start_service SystemServices
export BROWSE_LIST='_tivo-mindrpc._tcp;_tivo-hme._tcp;_tivo-music._tcp;_tivo-photos._tcp;_tivo-videos._tcp;_tivo-videostream._tcp;_tivo-xcode._tcp'
start_service RendezvousDaemon
start_service KnownHostComponent
# Music & Photos: the firmware's DLNA client (opt/tivo/DlnaClientEdcMain.prg.config,
# AtBoot after service:knownhost). tools/dlna_discovery.py answers its search.
start_service DlnaClientEDCMainDaemon
start_service tcphonehome
start_service myworld
wait_for 'TOTAL for myworld'
# The original network service reconfigures eth0 while it initializes.
# Reapply the already-created private adapter's address, as on the old VM.
/.opente3/busybox ifconfig eth0 10.0.2.100 netmask 255.255.255.0 up
# Original service clients bundled in the supplied Premiere image. Their
# launch actions remain with the firmware. Missing clients never block UI
# startup; remote provider support is independent of these local services.
if [ "${OPENTIVO_LIVE_INSTALLER:-0}" != 1 ]; then
    if [ -x /tvbin/httpd ]; then start_service httpd; fi
    # Original secure-blob status services provide the Netflix ESN/key query
    # protocols. Start them with the already-ready MFS/resources namespace;
    # provider failures must not block the native UI.
    if [ -x /tvbin/TvCryptoDaemon ]; then start_service TvCryptoDaemon; fi
    if [ -x /tvbin/BlobServiceLauncher ]; then start_service BlobServiceLauncher; fi
    if [ -x /tvbin/NetflixHost ] && [ -x /tvbin/netflix/bin/netflix ]; then start_service NetflixHost; fi
    if [ -x /tvbin/VuduHost ] && [ -x /tvbin/vudu/bin/vudu ]; then start_service VuduHost; fi
    if [ -x /tvbin/WebHost ] && [ -f /tvbin/browser-3.6/lib/libopera.so.3.6 ]; then start_service WebHost; fi
    if [ -x /tvbin/HmeHost ]; then start_service HmeHost; fi
fi
start_service StandbyHost
if [ -f /etc/opente3-import-channels.tcl ]; then
    /tvbin/tivosh /etc/opente3-virtual-channel-setup.tcl
    # TOTAL for myworld precedes the original channel service's initialization.
    # Bound only this read-only preflight; never kill an outstanding saved CreateReal.
    if /bin/grep -Fq 'TvNpkChannelCreateRealQuery' /etc/opente3-import-channels.tcl; then
        /.opente3/busybox timeout -s KILL 120 /.opente3/qemu-mips -L / \
            -E LD_LIBRARY_PATH=/lib:/platform/lib -E LD_PRELOAD=/.opente3/clock.so:/.opente3/nexus.so \
            -0 /tvbin/tivosh /tvbin/tivosh /etc/opente3-wait-channel-service.tcl
    fi
    /tvbin/tivosh /etc/opente3-import-channels.tcl
    /tvbin/tivosh /etc/opente3-reconcile-channels.tcl
    if [ -f /etc/opente3-native-epg-startup.tcl ]; then
        /tvbin/tivosh /etc/opente3-native-epg-startup.tcl
    fi
fi
# Default-number boots can reuse existing channels without an import file.
# Categories still need the original native ID index, after any import.
if [ -f /etc/opente3-jellyfin-channel-map.tsv ] && [ -f /etc/opente3-export-channel-defs.tcl ]; then
    /tvbin/tivosh /etc/opente3-export-channel-defs.tcl
fi
# The original filter factory needs its native taxonomy even during an
# offline boot with no current EPG import. Keep this writer serial with EPG.
if [ -f /etc/opente3-native-genres.tcl ]; then
    /tvbin/tivosh /etc/opente3-native-genres.tcl
fi
start_service mindd
if [ "${OPENTIVO_LIVE_INSTALLER:-0}" != 1 ]; then start_service HaxeHost; fi
(
    /bin/mkdir -p /var/tmp/SiHost
    cd /var/tmp/SiHost
    export OPENTE3_SILICON_PRESENT=1
    . /etc/opente3-atlas-args
    exec /tvbin/SiHost "$@"
) &
wait_for 'TOTAL for SiHost'
if [ "${OPENTIVO_LIVE_INSTALLER:-0}" != 1 ]; then wait_for 'TOTAL for HaxeHost'; fi
start_service uilauncher
wait
