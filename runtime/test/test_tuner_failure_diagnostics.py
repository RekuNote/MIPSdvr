"""Private candidate tests; no services, accounts or network connections."""
import importlib.util
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent/'tools'
sys.path.insert(0, str(TOOLS))
from tuner_failure_diagnostics import FailureStats, summarize


def production_error():
    namespace = {'HTTPError': HTTPError}
    exec(compile('def get():\n try:\n  raise HTTPError("https://secret.invalid/?token=TOPSECRET", 404, "TOPSECRET", None, None)\n except HTTPError as error:\n  raise ValueError("TOPSECRET") from error\n', 'jellyfin_catalog.py', 'exec'), namespace)
    try:
        namespace['get']()
    except ValueError as error:
        return error


class Diagnostics(unittest.TestCase):
    def test_real_cause_http_status_and_origin_without_secret(self):
        result = summarize(production_error())
        self.assertEqual(result['exceptions'], [{'type': 'ValueError'}, {'type': 'HTTPError', 'http_status': 404}])
        self.assertIn({'file': 'jellyfin_catalog.py', 'function': 'get', 'line': 5}, result['traceback'])
        self.assertNotIn('TOPSECRET', json.dumps(result))
        self.assertNotIn('https', json.dumps(result))

    def test_rate_limit_records_every_failure(self):
        stats = FailureStats()
        self.assertIsNotNone(stats.record(production_error(), now=10))
        for n in range(100):
            self.assertIsNone(stats.record(production_error(), now=10+n/100))
        self.assertEqual(stats.snapshot()['count'], 101)
        self.assertEqual(stats.snapshot()['suppressed'], 100)
        self.assertIsNotNone(stats.record(production_error(), now=40))
        self.assertEqual(stats.snapshot()['last']['exceptions'][-1]['http_status'], 404)

    def test_deep_cyclic_context_and_frame_bounds(self):
        errors = [ValueError('TOPSECRET') for _ in range(100)]
        for a, b in zip(errors, errors[1:] + errors[:1]):
            a.__cause__ = b
        result = summarize(errors[0])
        self.assertEqual(len(result['exceptions']), 4)
        self.assertLessEqual(len(result['traceback']), 8)

    def test_real_tuner_attach_closes_failed_connection_and_publishes_status(self):
        spec = importlib.util.spec_from_file_location('candidate_tuner', TOOLS/'tuner_feeder.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        tuner = module.Tuner(2, object(), 'unused')
        class Connection:
            closed = False
            def close(self): self.closed = True
        connection = Connection()
        output = io.StringIO()
        with patch.object(module, 'tuned', return_value='a'*32), patch.object(tuner, 'start', side_effect=production_error()), patch('sys.stdout', output):
            tuner.attach(connection)
        self.assertTrue(connection.closed)
        self.assertFalse(tuner.clients)
        self.assertEqual(tuner.snapshot()['failures']['count'], 1)
        self.assertIn('http_status', output.getvalue())
        self.assertNotIn('TOPSECRET', output.getvalue())


if __name__ == '__main__':
    unittest.main()
