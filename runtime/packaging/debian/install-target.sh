#!/bin/bash
# install-target.sh [--update]
#   --update  refresh an existing MIPSdvr install, keeping its data.
set -euo pipefail
media=/var/cache/opente3-installer
install -d -m 755 /opt/opente3 /etc/opente3 /usr/local/libexec
install -d -m 700 /var/lib/opente3
tar -xzf "$media/application.tar.gz" -C /opt/opente3 --no-same-owner
python3 /opt/opente3/project/packaging/debian/deploy.py "$media" "$@"
systemctl enable opente3-provision.service opente3-boot-config.service opente3-runtime.service opente3-library-cache.service
# Packages are normally supplied by pkgsel. The boot service retries network
# installation if the installer had no working mirror at this point.
/bin/bash /opt/opente3/project/packaging/debian/install-dependencies.sh || true
