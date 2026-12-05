#!/usr/bin/python3
"""Open the MIPSdvr network page after 10 minutes without internet.

Runs on the installed system as the tivo user, on the kiosk display. The page
is the installer's own "Connect to the Internet" screen, installed locally in
/opt/opentivo/network-setup (no USB needed). It opens when:
  - the internet has not connected within 10 minutes of boot, or
  - an established connection has been lost for 10 minutes,
and the page is not already open. After the page is closed, another 10
minutes without internet must pass before it opens again.
"""
import os
import subprocess
import time
import urllib.request

LIMIT = int(os.environ.get('OPENTIVO_NETWORK_LIMIT', '600'))
INTERVAL = int(os.environ.get('OPENTIVO_NETWORK_INTERVAL', '30'))
PAGE = ['/usr/bin/python3', '/opt/opentivo/network-setup/installer.py', '--network-only']
MARKER = 'installer.py --network-only'


def online():
    try:
        state = subprocess.run(['nmcli', '-t', 'networking', 'connectivity', 'check'],
                               capture_output=True, text=True, timeout=25).stdout.strip()
        if state == 'full':
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        with urllib.request.urlopen('http://deb.debian.org/debian/README', timeout=10) as reply:
            return reply.status == 200
    except Exception:
        return False


def page_open():
    return subprocess.run(['pgrep', '-u', str(os.getuid()), '-f', MARKER],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def display_ready():
    return os.path.exists('/tmp/.X11-unix/X0')


def seconds_since_boot():
    with open('/proc/uptime') as uptime:
        return float(uptime.read().split()[0])


def main():
    ever_online = False
    offline_since = None
    page = None
    while True:
        now = time.monotonic()
        if page is not None and page.poll() is not None:
            # Closed by the user (or Done): start a new 10-minute window.
            page = None
            offline_since = now
        if online():
            ever_online, offline_since = True, None
        else:
            if offline_since is None:
                # Before the first connection, the window starts at boot.
                offline_since = now - (0 if ever_online else seconds_since_boot())
            if page is None and now - offline_since >= LIMIT and display_ready() and not page_open():
                reason = 'lost for' if ever_online else 'not connected within'
                print(f'OPENTIVO_NETWORK_PAGE opening: internet {reason} {LIMIT // 60} minutes', flush=True)
                env = {**os.environ, 'DISPLAY': os.environ.get('DISPLAY', ':0')}
                try:
                    page = subprocess.Popen(PAGE, env=env)
                except OSError as error:
                    print(f'OPENTIVO_NETWORK_PAGE failed: {type(error).__name__}', flush=True)
                    offline_since = now
        time.sleep(INTERVAL)


if __name__ == '__main__':
    main()
