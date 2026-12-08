"""Announce MIPSdvr PC shares to the original firmware (runs in its namespace).

The firmware adds PC media servers to its Known Host database from TiVo
Connect beacons. A "connected" beacon (TCP 2190) stays valid only while its
connection is open, and the firmware then reads the server's TiVoConnect root
from the beacon's source address. So this helper, inside the TiVo's private
network namespace:

- forwards 0.0.0.0:<port> there to the appliance companion (10.0.2.2:<port>),
  whose /TiVoConnect lists one share per registered PC
  (tools/desktop_library_tivoconnect.py);
- holds a connected beacon to 127.0.0.1:2190 while at least one share exists,
  reconnecting whenever the share list changes so the firmware re-reads it;
- keeps the TiVo's LAN address on eth0 (label eth0:r): the firmware's own
  Bonjour sockets use it and it can otherwise disappear from the interface.

Usage: pc_share_beacon.py <namespace pid to outlive> [TiVo LAN address] [port]
"""
import hashlib
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import uuid

HOST = '10.0.2.2'
IDENTITY = '{' + str(uuid.uuid5(uuid.NAMESPACE_URL, 'opentivo:pc-shares')).upper() + '}'


def log(message):
    print('OPENTIVO_PC_SHARES ' + message, flush=True)


def pipe(source, target):
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    finally:
        for sock in (source, target):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def forward(port):
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(('0.0.0.0', port))
    server.listen(16)
    while True:
        client, _ = server.accept()
        try:
            upstream = socket.create_connection((HOST, port), timeout=10)
            upstream.settimeout(None)
        except OSError:
            client.close()
            continue
        client.settimeout(None)
        threading.Thread(target=pipe, args=(client, upstream), daemon=True).start()
        threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()


def shares(port):
    """A fingerprint of the current share list, or None when there is none."""
    url = f'http://{HOST}:{port}/TiVoConnect?Command=QueryContainer&Container=%2F'
    try:
        request = urllib.request.Request(url, headers={'Host': f'127.0.0.1:{port}'})
        with urllib.request.urlopen(request, timeout=10) as response:
            # The firmware forgets a server whose companion restarted, even
            # when its shares are the same again: announce it anew then.
            session = response.headers.get('X-MIPSdvr-Session', '')
            body = response.read(256 * 1024)
    except OSError:
        return None
    if b'<Item>' not in body:
        return None
    return hashlib.sha256(session.encode() + body).hexdigest()


def beacon(port):
    text = ('tivoconnect=1\nmethod=connected\nplatform=pc/OpenTiVo\nmachine=OpenTiVo\n'
            f'identity={IDENTITY}\nservices=TiVoMediaServer:{port}/http\nswversion=0.2.0\n').encode()
    sock = socket.create_connection(('127.0.0.1', 2190), timeout=10)
    sock.sendall(struct.pack('>I', len(text)) + text)
    length = struct.unpack('>I', sock.recv(4))[0]
    sock.recv(min(length, 4096))
    sock.setblocking(False)
    return sock


def alive(sock):
    try:
        return sock.recv(1, socket.MSG_PEEK) != b''
    except BlockingIOError:
        return True
    except OSError:
        return False


def keep_address(address):
    present = subprocess.run(['ip', '-4', '-o', 'addr', 'show', 'dev', 'eth0'], capture_output=True, text=True).stdout
    if f' {address}/' not in present:
        subprocess.run(['ip', 'addr', 'add', f'{address}/32', 'dev', 'eth0', 'label', 'eth0:r'], capture_output=True)
        log(f'restored {address}')


def main():
    watch = int(sys.argv[1])
    address = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] else None
    port = int(sys.argv[3]) if len(sys.argv) > 3 else 11440
    threading.Thread(target=forward, args=(port,), daemon=True).start()
    held, current, checked = None, None, 0
    log('ready')
    while True:
        try:
            os.kill(watch, 0)
        except ProcessLookupError:
            return  # the TiVo session (and its namespace) ended
        except PermissionError:
            pass
        if address:
            keep_address(address)
        if time.time() - checked >= 15 or (held and not alive(held)):
            checked = time.time()
            latest = shares(port)
            if held and (latest != current or not alive(held)):
                held.close()
                held = None
                log('beacon closed')
            if latest and not held:
                try:
                    held = beacon(port)
                    log('beacon held')
                except OSError as error:
                    log(f'beacon failed {type(error).__name__}')
            current = latest
        time.sleep(2)


if __name__ == '__main__':
    main()
