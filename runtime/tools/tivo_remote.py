"""Send buttons to the original firmware's enabled TCP remote-control service."""
import argparse
import os
import socket
import time
from pathlib import Path

KEYS = {'UP', 'DOWN', 'LEFT', 'RIGHT', 'SELECT', 'TIVO', 'HOME', 'NOWSHOWING', 'GUIDE',
        'LIVETV', 'CLEAR', 'ENTER', 'PLAY', 'PAUSE', 'CHANNELUP', 'CHANNELDOWN',
        'INFO', 'EXIT', 'RED', 'GREEN', 'YELLOW', 'BLUE', 'RECORD', 'FORWARD', 'REVERSE', 'REPLAY', 'ADVANCE', 'THUMBSUP', 'THUMBSDOWN', 'FPSTOP','SLOW','ZOOM','WINDOW'}
KEYS.update({'ACTION_A', 'ACTION_B', 'ACTION_C', 'ACTION_D'})
KEYS.update(f'NUM{number}' for number in range(10))
APP_KEYS={'SUBTITLE','SUBTITLES','CC','TEXT'}
KEYS.update(APP_KEYS)
from volume_control import KEYS as VOLUME_KEYS, ALIASES as VOLUME_ALIASES
KEYS.update(VOLUME_KEYS);KEYS.update(VOLUME_ALIASES)
# The UI calls this button Zoom; the original TCP remote names it WINDOW.
WIRE_KEYS = {'ZOOM':'WINDOW'}


def wire_command(key):
    if key in VOLUME_KEYS or key in VOLUME_ALIASES:raise ValueError('Volume requires the appliance input route')
    if key in APP_KEYS:raise ValueError('Application button requires the viewer input route')
    # The original TIVO key toggles to My Shows when Central is already open.
    # Explicit app exits need the firmware's direct Central destination.
    # ParseBuffer's TELEPORT command dispatches the original global:nowplaying
    # destination. The IR key can be ignored by individual screens/players.
    destinations={'HOME':'TIVO','NOWSHOWING':'NOWPLAYING'}
    return 'TELEPORT '+destinations[key] if key in destinations else 'IRCODE '+WIRE_KEYS.get(key,key)


class RemoteControl:
    """One ordered connection for interactive key repeats."""
    def __init__(self, port=31339, timeout=3):
        self.port = port
        self.timeout = timeout
        self.connection = None

    def _drain_status(self):
        """Drain optional status; a known closed socket must not take a key."""
        self.connection.setblocking(False)
        try:
            while True:
                if not self.connection.recv(4096):
                    self.close()
                    break
        except BlockingIOError:
            pass
        except (ConnectionResetError, ConnectionAbortedError):
            self.close()
        finally:
            if self.connection:
                self.connection.settimeout(self.timeout)

    def press(self, key):
        key = key.upper()
        if key not in KEYS:
            raise ValueError('Unrecognized TiVo remote button')
        if self.port==31340:
            from volume_control import press as volume_press
            if volume_press(key):return
            from youtube_app import route_button
            if route_button(key):return
            if key in APP_KEYS:return  # No equivalent on the original US remote.
            if key=='GUIDE':
                from setup_linux_translation import data_root
                from scene_visibility import event
                folder=data_root()
                if not os.environ.get('OPENTE3_TRANSLATION_DATA') and Path('/var/lib/opente3/viewer-session.json').is_file():
                    folder=Path('/var/lib/opente3')
                try:event(folder,'guide-request')
                except OSError:pass  # Status invalidation must never swallow the native key.
        if self.connection is not None:
            # A peer can close an idle connection after the last post-send
            # drain. Detect a FIN/reset BEFORE sending the next physical press;
            # reconnecting here cannot replay a command that was already sent.
            try:self._drain_status()
            except OSError:self.close()
        if self.connection is None:
            self.connection = socket.create_connection(('127.0.0.1', self.port), timeout=self.timeout)
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            self.connection.sendall((wire_command(key)+'\r\n').encode('ascii'))
            # Drain unsolicited channel status without waiting for a reply.
            # A close/reset here never causes a replay: delivery is ambiguous.
            self._drain_status()
        except OSError:
            self.close()
            raise

    def close(self):
        if self.connection:
            self.connection.close()
            self.connection = None


def send(keys, port=31339):
    values = [key.upper() for key in keys]
    if not values or any(key not in KEYS for key in values):
        raise ValueError('Unrecognized TiVo remote button')
    if port==31340:
        remote=RemoteControl(port)
        try:
            for key in values:remote.press(key);time.sleep(.15)
        finally:remote.close()
        return
    with socket.create_connection(('127.0.0.1', port), timeout=5) as connection:
        for key in values:
            connection.sendall((wire_command(key)+'\r\n').encode('ascii'))
            time.sleep(0.15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('keys', nargs='+')
    parser.add_argument('--port', type=int, default=31339)
    args = parser.parse_args()
    send(args.keys, args.port)
    print('Sent to original firmware:', ', '.join(key.upper() for key in args.keys))


if __name__ == '__main__':
    main()
