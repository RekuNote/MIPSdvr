#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
output=${1:?Specify an output file}
exec mips-linux-gnu-gcc -static -mips32 -mabi=32 -mfp32 -O2 -Wall -Wextra -Werror \
    "$root/native/mind_forward.c" -o "$output"
