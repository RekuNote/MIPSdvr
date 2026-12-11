"""Factory media never adopts saved channels or previously deleted owner data."""
from contextlib import closing
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'packaging/debian/factory_seed.py'
spec = importlib.util.spec_from_file_location('factory_seed', SOURCE)
factory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(factory)


class FactorySeedTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.overlay = self.root / 'storage/premiere-overlay.sqlite3'
        factory.create_empty_overlay(self.overlay)

    def seed(self, live=False):
        body = bytes(4096)
        raw = gzip.compress(body, mtime=0)
        (self.root / 'runtime.ext4.gz').write_bytes(raw)
        runtime = {'file': 'runtime.ext4.gz', 'sha256': hashlib.sha256(raw).hexdigest(),
                   'source_sha256': hashlib.sha256(body).hexdigest(), 'source_bytes': len(body)}
        value = {'schema': 1, 'kind': 'mipsdvr-factory-seed', 'runtime': runtime,
                 'storage': {'file': 'storage/premiere-overlay.sqlite3', 'pages': 0,
                             'metadata': 0, 'sha256': factory.sha(self.overlay)},
                 'directories': dict(factory.DIRECTORIES)}
        if live:
            (self.root / 'live-runtime.ext4.gz').write_bytes(raw)
            value['live_runtime'] = {**runtime, 'file': 'live-runtime.ext4.gz'}
        self.manifest = self.root / 'factory-clean.json'
        self.manifest.write_text(json.dumps(value))
        return value

    def save(self, value):
        self.manifest.write_text(json.dumps(value))

    def test_fresh_overlay_is_empty_and_existing_empty_file_is_unchanged(self):
        before = self.overlay.read_bytes()
        modified = self.overlay.stat().st_mtime_ns
        self.assertEqual(factory.create_empty_overlay(self.overlay)['pages'], 0)
        self.assertEqual(self.overlay.read_bytes(), before)
        self.assertEqual(self.overlay.stat().st_mtime_ns, modified)

    def test_saved_pages_are_refused_and_never_overwritten(self):
        with closing(sqlite3.connect(self.overlay)) as db:
            db.execute('INSERT INTO pages VALUES (?,?)', (1, bytes(4096)))
            db.commit()
        before = self.overlay.read_bytes()
        with self.assertRaises(ValueError):
            factory.create_empty_overlay(self.overlay)
        self.assertEqual(self.overlay.read_bytes(), before)

    def test_owner_identity_is_refused(self):
        with closing(sqlite3.connect(self.overlay)) as db:
            db.execute("INSERT INTO metadata VALUES ('source','private fixture')")
            db.commit()
        with self.assertRaises(ValueError):
            factory.validate_empty_overlay(self.overlay)

    def test_deleted_owner_bytes_are_refused(self):
        with closing(sqlite3.connect(self.overlay)) as db:
            db.execute('PRAGMA secure_delete=OFF')
            db.execute("INSERT INTO metadata VALUES ('source','private fixture URL')")
            db.commit()
            db.execute('DELETE FROM metadata')
            db.commit()
        with self.assertRaises(ValueError):
            factory.validate_empty_overlay(self.overlay)

    def test_overlay_symlink_is_refused(self):
        link = self.root / 'linked.sqlite3'
        try:
            link.symlink_to(self.overlay)
        except OSError:
            self.skipTest('Symlinks unavailable on this host')
        with self.assertRaises(ValueError):
            factory.validate_empty_overlay(link)

    def test_sqlite_sidecar_is_refused(self):
        Path(str(self.overlay) + '-wal').write_bytes(b'private fixture')
        with self.assertRaises(ValueError):
            factory.validate_empty_overlay(self.overlay)

    def test_attested_regular_and_live_runtime_validate(self):
        self.seed(live=True)
        self.assertEqual(factory.validate_factory_seed(self.root)['runtime_files'], 2)

    def test_missing_inspection_manifest_is_refused(self):
        with self.assertRaises(ValueError):
            factory.validate_factory_seed(self.root)

    def test_nonempty_directory_attestation_is_refused(self):
        value = self.seed()
        value['directories']['runtime'] = 'copied-from-device'
        self.save(value)
        with self.assertRaises(ValueError):
            factory.validate_factory_seed(self.root)

    def test_compressed_seed_mutation_is_refused(self):
        self.seed()
        (self.root / 'runtime.ext4.gz').write_bytes(gzip.compress(b'changed fixture'))
        with self.assertRaises(ValueError):
            factory.validate_factory_seed(self.root)

    def test_falsely_attested_expanded_checksum_is_refused(self):
        value = self.seed()
        value['runtime']['source_sha256'] = '0' * 64
        self.save(value)
        with self.assertRaises(ValueError):
            factory.validate_factory_seed(self.root)

    def test_existing_live_runtime_requires_its_own_attestation(self):
        self.seed()
        (self.root / 'live-runtime.ext4.gz').write_bytes((self.root / 'runtime.ext4.gz').read_bytes())
        with self.assertRaises(ValueError):
            factory.validate_factory_seed(self.root)

    def test_alternate_runtime_paths_are_refused(self):
        value = self.seed()
        value['runtime']['file'] = '../runtime.ext4.gz'
        self.save(value)
        with self.assertRaises(ValueError):
            factory.validate_factory_seed(self.root)


if __name__ == '__main__':
    unittest.main()
