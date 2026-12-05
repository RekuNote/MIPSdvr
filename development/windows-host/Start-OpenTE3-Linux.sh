#!/bin/sh
set -eu
task_root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$task_root"
if [ "${1:-}" = "--setup" ]; then
    shift
    python3 tools/setup_linux_translation.py
fi
exec python3 tools/linux_translation.py "$@"
