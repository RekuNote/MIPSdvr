#!/bin/sh
# Stage the LIVE-only navigation/progress adapter against the preserved ABI.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
data=${OPENTE3_TRANSLATION_DATA:-/var/lib/opente3}
output="$data/adapters/libopentivo-live-installer-rebuilt.so"
mips-linux-gnu-gcc -D_TIME_BITS=32 -D_FILE_OFFSET_BITS=32 \
 -mips32 -mabi=32 -mfp32 -O2 -Wall -Wextra -fPIC -fno-stack-protector \
 -shared -nostdlib -Wl,--hash-style=sysv -o "$output" \
 "$root/native/first_run.c" "$root/native/live_installer.c" \
 -L"$data/linuxfs/firmware/lib" -Wl,--no-as-needed -l:libtmk.so
printf 'Staged native live installer: %s\n' "$output"
