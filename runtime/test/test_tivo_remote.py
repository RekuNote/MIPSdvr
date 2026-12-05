"""Closed remote connections must not consume a later physical press."""
import socket
import threading
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tivo_remote import RemoteControl,send


class SocketFixture:
    def __init__(self, reads=(), send_error=None):
        self.reads = list(reads)
        self.sent = []
        self.closed = False
        self.send_error = send_error

    def setsockopt(self, *args): pass
    def setblocking(self, value): pass
    def settimeout(self, value): pass
    def close(self): self.closed = True
    def __enter__(self):return self
    def __exit__(self,*unused):self.close()

    def sendall(self, value):
        self.sent.append(value)
        if self.send_error:
            raise self.send_error

    def recv(self, size):
        value = self.reads.pop(0) if self.reads else BlockingIOError()
        if isinstance(value, Exception):
            raise value
        return value


class RemoteSocketTest(unittest.TestCase):
    def test_idle_fin_reconnects_before_sending_the_next_key(self):
        previous, current = SocketFixture([b'']), SocketFixture()
        remote = RemoteControl(port=31339)
        remote.connection = previous
        with patch('tivo_remote.socket.create_connection', return_value=current) as connect:
            remote.press('UP')
        self.assertTrue(previous.closed)
        self.assertEqual(previous.sent, [])
        self.assertEqual(current.sent, [b'IRCODE UP\r\n'])
        connect.assert_called_once()

    def test_idle_reset_reconnects_before_sending_the_next_key(self):
        previous, current = SocketFixture([ConnectionResetError()]), SocketFixture()
        remote = RemoteControl(port=31339)
        remote.connection = previous
        with patch('tivo_remote.socket.create_connection', return_value=current):
            remote.press('SELECT')
        self.assertEqual(previous.sent, [])
        self.assertEqual(current.sent, [b'IRCODE SELECT\r\n'])

    def test_live_connection_drains_status_and_sends_once(self):
        connection = SocketFixture([b'CH_STATUS 50\r\n', BlockingIOError(), BlockingIOError()])
        remote = RemoteControl(port=31339)
        remote.connection = connection
        with patch('tivo_remote.socket.create_connection') as connect:
            remote.press('DOWN')
        self.assertEqual(connection.sent, [b'IRCODE DOWN\r\n'])
        self.assertFalse(connection.closed)
        connect.assert_not_called()

    def test_post_send_fin_never_replays_the_command(self):
        connection = SocketFixture([b''])
        remote = RemoteControl(port=31339)
        with patch('tivo_remote.socket.create_connection', return_value=connection) as connect:
            remote.press('PLAY')
        self.assertEqual(connection.sent, [b'IRCODE PLAY\r\n'])
        self.assertTrue(connection.closed)
        connect.assert_called_once()

    def test_post_send_reset_never_replays_the_command(self):
        connection = SocketFixture([ConnectionResetError()])
        remote = RemoteControl(port=31339)
        with patch('tivo_remote.socket.create_connection', return_value=connection) as connect:
            remote.press('PAUSE')
        self.assertEqual(connection.sent, [b'IRCODE PAUSE\r\n'])
        self.assertTrue(connection.closed)
        connect.assert_called_once()

    def test_ambiguous_send_error_never_retries(self):
        connection = SocketFixture(send_error=BrokenPipeError())
        remote = RemoteControl(port=31339)
        with patch('tivo_remote.socket.create_connection', return_value=connection) as connect:
            with self.assertRaises(BrokenPipeError):
                remote.press('RECORD')
        self.assertEqual(connection.sent, [b'IRCODE RECORD\r\n'])
        self.assertTrue(connection.closed)
        connect.assert_called_once()

    def test_invalid_key_does_not_touch_the_connection(self):
        remote = RemoteControl(port=31339)
        with patch('tivo_remote.socket.create_connection') as connect:
            with self.assertRaises(ValueError):
                remote.press('not a remote button')
        connect.assert_not_called()

    def test_zoom_label_sends_the_original_window_code_once(self):
        connection=SocketFixture()
        with patch('tivo_remote.socket.create_connection',return_value=connection):
            RemoteControl(port=31339).press('zoom')
        self.assertEqual(connection.sent,[b'IRCODE WINDOW\r\n'])

    def test_explicit_native_window_code_is_accepted(self):
        connection=SocketFixture()
        with patch('tivo_remote.socket.create_connection',return_value=connection):
            RemoteControl(port=31339).press('WINDOW')
        self.assertEqual(connection.sent,[b'IRCODE WINDOW\r\n'])

    def test_batched_zoom_and_play_keep_order_and_exact_native_wire_names(self):
        connection=SocketFixture()
        with patch('tivo_remote.socket.create_connection',return_value=connection),patch('tivo_remote.time.sleep'):
            send(['ZOOM','PLAY'],port=31339)
        self.assertEqual(connection.sent,[b'IRCODE WINDOW\r\n',b'IRCODE PLAY\r\n'])

    def test_application_keeps_zoom_semantics_before_native_wire_translation(self):
        routed=[]
        app=SimpleNamespace(route_button=lambda key:routed.append(key) or True)
        with patch.dict(sys.modules,{'youtube_app':app}),patch('tivo_remote.socket.create_connection') as connect:
            RemoteControl(port=31340).press('ZOOM')
        self.assertEqual(routed,['ZOOM']);connect.assert_not_called()

    def test_unhandled_application_zoom_falls_through_as_native_window(self):
        connection=SocketFixture();routed=[]
        app=SimpleNamespace(route_button=lambda key:routed.append(key) or False)
        with patch.dict(sys.modules,{'youtube_app':app}),patch('tivo_remote.socket.create_connection',return_value=connection):
            RemoteControl(port=31340).press('ZOOM')
        self.assertEqual(routed,['ZOOM']);self.assertEqual(connection.sent,[b'IRCODE WINDOW\r\n'])

    def test_real_loopback_idle_fin_next_press_arrives_once(self):
        # This is a private test listener, never the firmware remote port.
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(2)
        listener.settimeout(3)
        accepted = threading.Event()
        received = []
        failures = []

        def server():
            try:
                first, _ = listener.accept()
                first.close()
                accepted.set()
                second, _ = listener.accept()
                with second:
                    second.settimeout(3)
                    data = b''
                    while b'\n' not in data:
                        chunk = second.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    received.append(data)
            except Exception as error:
                failures.append(error)
                accepted.set()

        worker = threading.Thread(target=server, daemon=True)
        worker.start()
        remote = RemoteControl(port=listener.getsockname()[1], timeout=3)
        try:
            remote.connection = socket.create_connection(listener.getsockname(), timeout=3)
            self.assertTrue(accepted.wait(3))
            # Wait for that exact connection's FIN, without consuming it.
            remote.connection.settimeout(3)
            self.assertEqual(remote.connection.recv(1, socket.MSG_PEEK), b'')
            remote.press('RIGHT')
            worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(failures, [])
            self.assertEqual(received, [b'IRCODE RIGHT\r\n'])
        finally:
            remote.close()
            listener.close()
            worker.join(3)


if __name__ == '__main__':
    unittest.main()
