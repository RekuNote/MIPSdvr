"""Authenticated theme status contains only the resolved safe theme name."""
import hashlib
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import desktop_api


class DesktopTheme(unittest.TestCase):
    def test_unknown_or_unreadable_effective_setting_falls_back_to_blue(self):
        for resolved in ({}, {'theme': 'purple'}, {'theme': None}, None):
            with self.subTest(resolved=resolved), patch('appearance.resolve', return_value=resolved):
                self.assertEqual(desktop_api.Service.ui_theme(None), 'blue')
        with patch('appearance.resolve', side_effect=OSError('private configuration unavailable')):
            self.assertEqual(desktop_api.Service.ui_theme(None), 'blue')

    def test_status_requires_pairing_and_reads_theme_fresh_without_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            service = desktop_api.Service(state=Path(folder)/'state', data=Path(folder)/'data', media=Mock(),
                version=lambda: {'version':'fixture'}, activity=Mock(), pc_libraries=Mock(), display=Mock())
            service.recording_status=Mock(return_value={'available':False,'items':[]})
            server = desktop_api.Server(('127.0.0.1', 0), service.handler())
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            def request(token=False):
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                try:
                    connection.request('GET', '/v1/status', headers={'Authorization':'Bearer fixture'} if token else {})
                    response = connection.getresponse()
                    return response.status, dict(response.getheaders()), json.loads(response.read())
                finally: connection.close()
            try:
                with patch('appearance.resolve') as resolve:
                    self.assertEqual(request()[0], 401); resolve.assert_not_called();service.recording_status.assert_not_called()
                    service.pairing.clients[hashlib.sha256(b'fixture').hexdigest()] = {}
                    for theme in ('wine_red', 'blue'):
                        resolve.return_value = {'theme':theme, 'layout':'home_live', 'private':'must never be returned'}
                        status, headers, value = request(True)
                        self.assertEqual(status, 200); self.assertEqual(value, {'ui_theme':theme,'recordings':{'available':False,'items':[]}})
                        self.assertEqual(headers['Cache-Control'], 'no-store')
                    self.assertEqual(resolve.call_count, 2)
            finally:
                server.shutdown(); server.server_close(); thread.join(); service.pool.shutdown(wait=True)


if __name__ == '__main__': unittest.main()
