#!/bin/sh
# Runs in Debian Installer, after the user has chosen the installation disk.
set -eu
media=/cdrom/opente3
[ -f "$media/data-manifest.json" ]
destination=/target/var/cache/opente3-installer
mkdir -p "$destination"
cp -a "$media/." "$destination/"
in-target /bin/bash /var/cache/opente3-installer/install-target.sh
