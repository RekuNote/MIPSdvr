"""wpa_supplicant control interface for the firmware, backed by NetworkManager.

native/network_wifi.c makes tivoapp treat eth0 as a Wi-Fi adapter with the
wpa_supplicant backend (TvSystemLinux80211WpaSupplicantControl). tivoapp sends
wpa_supplicant control-socket commands as datagrams to
/var/run/wpa_supplicant/eth0 from its own socket under
/var/run/wpa_supplicant_response/. This helper owns that socket (in the
session directory bound at /var) and answers from the laptop's real Wi-Fi:

  PING / COUNTRY / TERMINATE       PONG / OK
  SCAN, SCAN_RESULTS              nmcli rescan / the real network list
  STATUS, SIGNAL_POLL             the real connection (SSID, BSSID, signal)
  ADD/REMOVE/SET/ENABLE_NETWORK   collected; ENABLE connects with nmcli
  GET_NETWORK 0 <field>           from the collected settings or the current one

So the firmware's own Wi-Fi screens list real networks and a network chosen
with its keyboard is joined for real.
"""
import json
import os
import re
import socket
import subprocess
import threading
import time
from pathlib import Path

from setup_linux_translation import data_root

IFACE = 'eth0'


def nmcli(*args, timeout=30):
    return subprocess.run(['nmcli', *args], capture_output=True, text=True, timeout=timeout)


def device():
    out = nmcli('-t', '-f', 'DEVICE,TYPE', 'device').stdout
    return next((l.split(':')[0] for l in out.splitlines() if l.split(':')[1:2] == ['wifi']), None)


def unescape(field):
    return field.replace('\\:', ':')


def split(line):
    parts, cur, esc = [], '', False
    for ch in line:
        if esc:cur += ch;esc = False
        elif ch == '\\':cur += ch;esc = True
        elif ch == ':':parts.append(unescape(cur));cur = ''
        else:cur += ch
    parts.append(unescape(cur))
    return parts


def networks():
    out = nmcli('-t', '-f', 'IN-USE,BSSID,SSID,FREQ,SIGNAL,SECURITY', 'device', 'wifi', 'list').stdout
    result = []
    for line in out.splitlines():
        f = split(line)
        if len(f) < 6 or not f[2]:
            continue
        freq = int(''.join(c for c in f[3] if c.isdigit()) or 0)
        signal = int(f[4] or 0)
        security = f[5]
        flags = ''
        if 'WPA2' in security or 'WPA3' in security:flags += '[WPA2-PSK-CCMP]'
        if 'WPA1' in security or security.startswith('WPA '):flags += '[WPA-PSK-TKIP]'
        if 'WEP' in security:flags += '[WEP]'
        flags += '[ESS]'
        result.append({'active': f[0] == '*', 'bssid': f[1].lower(), 'ssid': f[2], 'freq': freq,
                       'level': signal // 2 - 100, 'flags': flags})
    return result


class Bridge:
    def __init__(self, session):
        self.session = session
        self.config = {}
        self.cache = (0, [])
        self.rejected = False
        self.connect_revision = 0
        self.connect_lock = threading.Lock()

    def scan_list(self):
        if time.monotonic() - self.cache[0] > 5:
            self.cache = (time.monotonic(), networks())
        return self.cache[1]

    def current(self):
        return next((n for n in self.scan_list() if n['active']), None)

    def connect(self):
        ssid = self.config.get('ssid', '').strip('"')
        psk = self.config.get('psk', '').strip('"')
        if not ssid:
            return
        key_mgmt=self.config.get('key_mgmt')
        self.connect_revision+=1
        revision=self.connect_revision
        args = ['device', 'wifi', 'connect', ssid]
        if psk and self.config.get('key_mgmt') != 'NONE':
            args += ['password', psk]
        dev = device()
        if dev:
            args += ['ifname', dev]
        def run():
            with self.connect_lock:
                if revision!=self.connect_revision:return
                try:
                    # The firmware often asks wpa_supplicant to reconnect to
                    # the SSID that is already carrying the host.  Calling
                    # `nmcli device wifi connect` for that case briefly
                    # drops the active profile and can return a transient
                    # failure.  Keep the existing connection authoritative so
                    # the firmware sees COMPLETED throughout startup.
                    existing = self.current()
                    if existing and existing.get('ssid') == ssid:
                        self.rejected = False
                        print('OPENTE3_WIFI_CONNECT ok=1', flush=True)
                        return
                    # A previously failed password entry can leave an NM
                    # profile whose security group has no key-mgmt. Repair
                    # only the selected saved SSID, never the active network
                    # or unrelated profiles, before NM validates the new PSK.
                    if psk and key_mgmt in ('WPA-PSK','WPA2-PSK'):
                        profiles=nmcli('-t','-f','UUID,TYPE','connection','show').stdout
                        for line in profiles.splitlines():
                            fields=split(line)
                            if len(fields)!=2 or fields[1]!='802-11-wireless':continue
                            identifier=fields[0]
                            saved=nmcli('-g','802-11-wireless.ssid','connection','show','uuid',identifier).stdout.rstrip('\n')
                            if saved!=ssid:continue
                            repaired=nmcli('connection','modify','uuid',identifier,
                                'wifi-sec.key-mgmt','wpa-psk','wifi-sec.psk',psk)
                            if repaired.returncode:raise ValueError('Saved Wi-Fi security update failed')
                    if revision!=self.connect_revision:return
                    result = nmcli(*args, timeout=60)
                    # The firmware may ask NetworkManager to reconnect to the
                    # SSID that is already carrying the laptop.  NM can reject
                    # that redundant profile operation (for example while a
                    # saved PSK is being repaired) even though the active
                    # connection remains usable.  Do not report Wi-Fi down in
                    # that case: the original Mind client needs the active
                    # interface to stay marked completed during boot.
                    active=next((n for n in networks() if n.get('active') and n.get('ssid')==ssid),None)
                    self.rejected=result.returncode!=0 and active is None
                    print(f'OPENTE3_WIFI_CONNECT ok={int(result.returncode == 0 or active is not None)}', flush=True)
                except (OSError,ValueError,subprocess.TimeoutExpired):
                    self.rejected=True
                    print('OPENTE3_WIFI_CONNECT ok=0',flush=True)
                finally:self.cache = (0, [])
        threading.Thread(target=run, daemon=True).start()

    def password_matches(self):
        """Typed PSK equals NetworkManager's saved one (compared, never shown)."""
        if self.config.get('key_mgmt') == 'NONE':
            return True
        typed = self.config.get('psk', '').strip('"')
        active = nmcli('-t', '-f', 'NAME,TYPE', 'connection', 'show', '--active').stdout
        name = next((split(l)[0] for l in active.splitlines() if split(l)[1:2] == ['802-11-wireless']), None)
        if not name:
            return True
        saved = nmcli('-s', '-g', '802-11-wireless-security.psk', 'connection', 'show', name).stdout.strip()
        return not saved or saved == typed

    def answer(self, command):
        words = command.split(' ', 3)
        verb = words[0]
        if verb == 'PING':return 'PONG\n'
        if verb in ('COUNTRY', 'TERMINATE', 'DISCONNECT', 'RECONNECT', 'REASSOCIATE', 'WPS_CANCEL',
                    'DISABLE_NETWORK', 'SAVE_CONFIG', 'AP_SCAN', 'SET'):
            return 'OK\n'
        if verb == 'SCAN':
            nmcli('device', 'wifi', 'rescan', timeout=15)
            self.cache = (0, [])
            return 'OK\n'
        if verb == 'SCAN_RESULTS':
            lines = ['bssid / frequency / signal level / flags / ssid']
            lines += [f"{n['bssid']}\t{n['freq']}\t{n['level']}\t{n['flags']}\t{n['ssid']}" for n in self.scan_list()]
            return '\n'.join(lines) + '\n'
        if verb == 'STATUS':
            now = self.current()
            if not now or self.rejected:
                return 'wpa_state=DISCONNECTED\n'
            key = 'WPA2-PSK' if 'WPA2' in now['flags'] else 'WPA-PSK' if 'WPA' in now['flags'] else 'NONE'
            return (f"bssid={now['bssid']}\nfreq={now['freq']}\nssid={now['ssid']}\nid=0\nmode=station\n"
                    f"pairwise_cipher=CCMP\ngroup_cipher=CCMP\nkey_mgmt={key}\nwpa_state=COMPLETED\n")
        if verb == 'SIGNAL_POLL':
            now = self.current()
            if not now:return 'FAIL\n'
            return f"RSSI={now['level']}\nLINKSPEED=144\nNOISE=9999\nFREQUENCY={now['freq']}\n"
        if verb == 'ADD_NETWORK':
            self.config = {}
            return '0\n'
        if verb == 'REMOVE_NETWORK':
            self.config = {}
            return 'OK\n'
        if verb == 'SET_NETWORK' and len(words) >= 4:
            self.config[words[2]] = words[3]
            return 'OK\n'
        if verb == 'ENABLE_NETWORK' or verb == 'SELECT_NETWORK':
            now = self.current()
            ssid = self.config.get('ssid', '').strip('"')
            self.rejected = False
            if ssid != (now or {}).get('ssid'):
                self.connect()
            elif not self.password_matches():
                # Already on this network: never reconnect the laptop just to
                # test a typed password; compare it with the saved one.
                self.rejected = True
                print('OPENTE3_WIFI_PASSWORD rejected', flush=True)
            return 'OK\n'
        if verb == 'GET_NETWORK' and len(words) >= 3:
            field = words[2]
            if field in self.config:return self.config[field] + '\n'
            now = self.current()
            if field == 'ssid' and now:return f"\"{now['ssid']}\"\n"
            if field == 'key_mgmt':return ('WPA-PSK' if now and 'WPA' in now['flags'] else 'NONE') + '\n'
            if field == 'pairwise':return 'CCMP\n'
            return 'FAIL\n'
        if verb == 'GET_NETWORK_PSK':
            return '*\n'
        return 'UNKNOWN COMMAND\n'


def serve(session):
    run = session / 'var/run'
    folder = run / 'wpa_supplicant'
    folder.mkdir(parents=True, exist_ok=True)
    (run / 'wpa_supplicant_response').mkdir(parents=True, exist_ok=True)
    path = folder / IFACE
    try:path.unlink()
    except FileNotFoundError:pass
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(str(path))
    os.chmod(path, 0o777)
    sock.settimeout(.25)
    bridge = Bridge(session)
    print(f'OPENTE3_WIFI_BRIDGE ready session={session.name}', flush=True)
    return sock, bridge


def network_session(data):
    """The prepared runtime, including the interval before its first frame.

    viewer-session.json is published only after the UI renders. Waiting for it
    creates a cycle: Wi-Fi startup needs this socket before the UI can start.
    Each prepared session already has its host-network snapshot at that point.
    """
    root=data/'linuxfs/sessions'
    candidates=sorted((p for p in root.glob('20*') if re.fullmatch(r'\d{8}-\d{6}-\d+',p.name)),
                      key=lambda p:p.name,reverse=True)
    for session in candidates:
        try:
            state=json.loads((session/'etc/opente3-host-network.json').read_text())
        except (OSError,ValueError):
            continue
        return session,state.get('type')=='wifi'
    return None,False


def main():
    data = data_root()
    current = sock = bridge = None
    while True:
        session,wifi = network_session(data)
        # tivoapp recreates /var/run/wpa_supplicant when it starts Wi-Fi,
        # which removes our socket: bind again whenever it is missing.
        missing = current is not None and not (current / 'var/run/wpa_supplicant' / IFACE).exists()
        if session and wifi and (session != current or missing):
            if sock:sock.close()
            try:
                sock, bridge = serve(session)
                current = session
            except OSError:
                sock = bridge = current = None
        if not sock:
            time.sleep(.25)
            continue
        try:
            message, sender = sock.recvfrom(4096)
        except socket.timeout:
            continue
        command = message.decode('utf-8', 'replace').strip()
        try:
            reply = bridge.answer(command)
        except Exception as error:  # never leave the firmware waiting
            print(f'OPENTE3_WIFI_BRIDGE_ERROR {type(error).__name__}', flush=True)
            reply = 'FAIL\n'
        if sender:
            # The firmware's path is relative to its own root (/var = session/var).
            target = str(current) + sender if sender.startswith('/var/') else sender
            try:
                sock.sendto(reply.encode(), target)
            except OSError as error:
                print(f'OPENTE3_WIFI_BRIDGE_REPLY_FAILED {type(error).__name__}', flush=True)
        if command.split(' ')[0] not in ('PING', 'STATUS', 'SIGNAL_POLL'):
            print(f'OPENTE3_WIFI_COMMAND {command.split(" ")[0]}', flush=True)


if __name__ == '__main__':
    main()
